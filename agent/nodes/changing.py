"""Moving or cancelling a visit the patient already has. Moving uses the time picker in booking.py."""

import re
from typing import Literal

from agent import prompts
from agent.config import get_settings
from agent.llm import about_last_message, ask_json
from agent.nodes.booking import (
    CANCEL,
    CONFIRMED,
    EMERGENCY,
    NAMED,
    ONLY_NO,
    ONLY_THANKS,
    SAYS_NO,
    Answer,
    ask_again,
    confirm_cancel,
    monday_of,
    offer_times,
    say,
    start_booking,
)
from agent.nodes.identity import WANTS_A_PERSON
from agent.nodes.intent import understand
from agent.nodes.wrap_up import is_closing, is_only_yes, plain
from agent.state import Appointment, CallState, DiaryPage
from agent.times import named_times, spoken
from agent.nodes.outage import system_failed
from agent.tools import EHRError, cancel_appointment, list_appointments

MOVE = re.compile(
    r"\b(?:mov(?:e|ing)|reschedul\w+|re schedul\w+|postpone|push (?:it )?back|swap"
    r"|(?:another|different|new|earlier|later) (?:day|date|time|slot))\b"
)
CHANGE = re.compile(r"\bchang(?:e|ing)\b")  # enough only once Asha has asked "Move it or cancel it?"
DONT = re.compile(r"\b(?:not|don't|dont|do not|never|no)\b")
KEEP = re.compile(r"\b(?:never ?mind|forget it|(?:keep|leave) (?:it|them|that|my)|stays?|neither)\b")
CONFIRMED_CANCEL = re.compile(r"(?:(?:yes|yeah|yep|please|ok|okay|sure|just|cancel(?: it| that| my visit| the visit)?)\s*)+")


class VisitAnswer(Answer):
    number: int | None  # of the visit they mean


class ChangeAnswer(Answer):
    answer: Literal["move", "cancel", "keep", "unclear"]


def wanted(text: str) -> Literal["move", "cancel"] | None:
    """Whether the patient plainly asked to move or to cancel."""
    text = plain(text)
    move, cancel = bool(MOVE.search(text)), bool(CANCEL.search(text))
    # "Change or cancel" is a button, and names neither.
    if move == cancel or DONT.search(text) or (cancel and CHANGE.search(text)):
        return None
    return "move" if move else "cancel"


def leave(state: CallState) -> dict | None:
    """Handle a patient who wants a person, or no longer wants a change."""
    text = state.messages[-1].text
    if WANTS_A_PERSON.search(text):
        return {"awaiting": None, "handoff_reason": "human_requested"}
    return keep() if KEEP.search(plain(text)) else None


def keep() -> dict:
    return {"awaiting": None, "target_appointment": None, "unclear_count": 0, **say(prompts.VISIT_STAYS)}


# ---------- Finding the visit ----------

def start_change(state: CallState) -> dict:
    update = {"target_appointment": None, "candidate_slots": [], "chosen_slot": None, "unclear_count": 0}
    now = get_settings().now()
    visits = [visit for visit in list_appointments(state.verified_patient_id) if visit.slot.start > now]
    if not visits:
        return {**update, "upcoming": [], "awaiting": "book_instead", **say(prompts.NO_VISITS)}
    update["upcoming"] = visits
    request = state.request_text or ""
    action = wanted(request)
    if len(visits) == 1:
        return {**update, **use_visit(state, visits[0], action)}
    # In "move my visit to Thursday" the day is the new one, so only trust it when cancelling.
    matches = visits_named(request, visits) if action == "cancel" else []
    if len(matches) == 1:
        return {**update, **use_visit(state, matches[0], action)}
    return {**update, "awaiting": "which_visit", **say(which_visit(visits))}


def which_visit(visits: list[Appointment]) -> str:
    return prompts.which_visit([spoken(visit.slot.start) for visit in visits])


def visits_named(text: str, visits: list[Appointment]) -> list[Appointment]:
    """The visits the text could mean, by time, specialty or clinician."""
    matches = named_times(text, [visit.slot.start for visit in visits])
    if matches is not None:
        return [visits[position] for position in matches]
    text = plain(text)
    return [
        visit for visit in visits
        if NAMED[visit.slot.specialty].search(text) or visit.slot.clinician.split()[-1].lower() in text.split()
    ]


def hear_which_visit(state: CallState) -> dict:
    visits = state.upcoming
    text = state.messages[-1].text
    action = wanted(text) or wanted(state.request_text or "")
    for visit in visits:
        if visit.slot.id == state.picked_slot_id:
            return use_visit(state, visit, action)
    if left := leave(state):
        return left
    if len(matches := visits_named(text, visits)) == 1:
        return use_visit(state, matches[0], action)
    if ONLY_NO.fullmatch(plain(text)):
        return keep()
    if not matches:
        times = "\n".join(
            f"{number}. {spoken(visit.slot.start)} with {visit.slot.clinician}, {visit.slot.specialty.replace('_', ' ')}"
            for number, visit in enumerate(visits, 1)
        )
        reply = ask_json(about_last_message(state, f"{prompts.FIND_VISIT}\n{times}"), VisitAnswer)
        if reply.emergency:
            return EMERGENCY
        if reply.number and 1 <= reply.number <= len(visits):
            return use_visit(state, visits[reply.number - 1], action)
    return ask_again(state, which_visit(visits))


def use_visit(state: CallState, visit: Appointment, action: Literal["move", "cancel"] | None) -> dict:
    slot = visit.slot
    update = {
        "target_appointment": visit, "unclear_count": 0,
        "diary": DiaryPage(clinician_id=slot.clinician_id, week_start=monday_of(slot.start)),
    }
    if action == "cancel":
        return {**update, **confirm_cancel(visit)}
    if action == "move":
        return {**update, **move(state, visit)}
    return {**update, "awaiting": "change", **say(prompts.move_or_cancel(spoken(slot.start)))}


# ---------- Changing it ----------

def move(state: CallState, visit: Appointment) -> dict:
    return offer_times(state, visit.slot.specialty, get_settings().now())


def hear_change(state: CallState) -> dict:
    if left := leave(state):
        return left
    text = state.messages[-1].text
    action = wanted(text)
    if action is None and CHANGE.search(plain(text)) and not CANCEL.search(plain(text)) and not DONT.search(plain(text)):
        action = "move"
    if action is None and ONLY_NO.fullmatch(plain(text)):
        return keep()
    if action is None:
        reply = ask_json(about_last_message(state, prompts.FIND_CHANGE), ChangeAnswer)
        if reply.emergency:
            return EMERGENCY
        if reply.answer == "keep":
            return keep()
        if reply.answer == "unclear":
            return ask_again(state, prompts.MOVE_OR_CANCEL)
        action = reply.answer
    return use_visit(state, state.target_appointment, action)


def hear_cancel_confirmation(state: CallState) -> dict:
    if left := leave(state):
        return left
    text = plain(state.messages[-1].text)
    if (CONFIRMED.fullmatch(text) or CONFIRMED_CANCEL.fullmatch(text)) and not ONLY_THANKS.fullmatch(text):
        visit = state.target_appointment
        try:
            cancel_appointment(visit.id)
        except EHRError as error:
            return system_failed(error, f"cancelling the visit on {spoken(visit.slot.start)}")
        shown = state.booked_visit
        return {
            "booked_visit": None if shown and shown.id == visit.id else shown,
            "done": [*state.done, f"cancelled the visit on {spoken(visit.slot.start)}"],
            "awaiting": None, "target_appointment": None, "upcoming": [], "unclear_count": 0,
            **say(prompts.CANCELLED),
        }
    if MOVE.search(text):
        return move(state, state.target_appointment)
    return keep() if SAYS_NO.match(text) else ask_again(state, prompts.YES_OR_NO)


# ---------- No visits ----------

def hear_book_instead(state: CallState) -> dict:
    """The answer to "You have no upcoming visits. Would you like to book one?" """
    text = state.messages[-1].text
    if is_only_yes(text) or CONFIRMED.fullmatch(plain(text)) and not ONLY_THANKS.fullmatch(plain(text)):
        return {"intent": "new_appointment", **start_booking(state.model_copy(update={"request_text": None}))}
    if WANTS_A_PERSON.search(text):
        return {"awaiting": None, "handoff_reason": "human_requested"}
    if is_closing(text) or ONLY_NO.fullmatch(plain(text)):
        return {"awaiting": None}
    return {"awaiting": None, **understand(state)}  # they asked for something else
