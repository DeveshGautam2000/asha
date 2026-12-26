"""Booking a new visit: specialty, then a time, then a clear yes.

Moving a visit (changing.py) uses the same steps from the time onwards, with `target_appointment` set.
"""

import re
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from agent import prompts
from agent.config import get_settings
from agent.llm import LLMError, about_last_message, ask_json
from agent.nodes.identity import WANTS_A_PERSON
from agent.nodes.outage import system_failed
from agent.nodes.wrap_up import is_only_yes, plain
from agent.state import Appointment, CallState, Message, Request, Slot, Specialty
from agent.teams import OTHER_SPECIALTY
from agent.times import named_times, spoken
from agent.tools import (
    BookingQuery,
    EHRError,
    MoveQuery,
    SlotQuery,
    TimeTaken,
    book_appointment,
    list_appointments,
    reschedule,
    search_slots,
)

MAX_OFFERED = 3
DAYS_TO_SEARCH = 28
MAX_REASON = 80  # characters kept with the visit

# Specialties the patient names outright.
NAMED = {
    "primary_care": re.compile(r"\b(?:primary care|family doctor|family medicine|gp|general practi\w+)\b"),
    "orthopedics": re.compile(r"\b(?:orth?op\w+|ortho)\b"),
}
BODY_PART = (
    r"(?:knees?|back|spine|hips?|shoulders?|elbows?|wrists?|ankles?|foot|feet|hands?|fingers?|thumbs?|toes?|neck|arms?"
    r"|legs?|bones?|joints?)"
)
# Looser words, trusted only as an answer to "Is this for primary care or orthopedics?"
ANSWERS = {
    "primary_care": re.compile(r"\b(?:primary|check ?ups?|general|family)\b"),
    "orthopedics": re.compile(rf"\b{BODY_PART}\b"),
}
SOMETHING_ELSE = re.compile(r"(?:something|somewhere) else|neither|other|another specialty")
ONLY_BODY_PART = re.compile(rf"(?:(?:its|it's|it is|my|the|left|right|both|lower|upper|or|and|{BODY_PART})\s*)+")
NEGATED = re.compile(r"\b(?:not|dont|don't|isnt|isn't|no)\b")

STOP = re.compile(
    r"\b(?:never ?mind|forget it|(?:don't|dont|do not) (?:want to )?book|stop (?:the )?booking|cancel (?:that|this|it))\b"
)
CANCEL = re.compile(r"\bcancel\w*\b")
NONE_FIT = re.compile(
    r"\b(?:none|neither|any other|other times?|another (?:day|time|week)|different (?:day|time|week)|next week"
    r"|later (?:days?|times?|weeks?)"
    r"|(?:the )?week after)\b"
)
NOTHING_FITS = "none of these work"  # the button for giving up on times
OTHER_DOCTOR = re.compile(r"\b(?:another|other|different) doctor(?:'?s)?\b")
ONLY_NO = re.compile(r"(?:no|nope|nah)(?: thanks| thank you| sorry)?")
SAYS_NO = re.compile(r"(?:no|nope|nah|wait|not that|don't|dont)\b")
CONFIRMED = re.compile(
    r"(?:(?:yes|yeah|yep|yup|sure|ok|okay|please|confirm(?:ed)?|absolutely|definitely|of course|go ahead|do it"
    r"|book it|book that|that's (?:fine|right|correct|good|great|perfect)|that works|works for me|sounds good"
    r"|perfect|great|lovely|thanks|thank you)\s*)+"
)
ONLY_THANKS = re.compile(r"(?:(?:thanks|thank you|please)\s*)+")


# ---------- What the model answers ----------

class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    emergency: bool


class SpecialtyAnswer(Answer):
    specialty: Literal["primary_care", "orthopedics", "other", "unclear"]


class TimeAnswer(Answer):
    answer: Literal["chosen", "none_fit", "stop", "unclear"]
    number: int | None  # of the chosen time


# ---------- Shared pieces ----------

EMERGENCY = {"awaiting": None, "handoff_reason": "emergency"}


def say(text: str, note: str | None = None) -> dict:
    return {"messages": [Message(role="asha", text=text, note=note)]}


def monday_of(when: datetime) -> date:
    return when.date() - timedelta(days=when.weekday())


def leave_booking(state: CallState) -> dict | None:
    """Handle a patient who wants a person, or no longer wants to book."""
    text = state.messages[-1].text
    if WANTS_A_PERSON.search(text):
        return {"awaiting": None, "handoff_reason": "human_requested"}
    visit = state.target_appointment
    if visit and CANCEL.search(plain(text)) and not NEGATED.search(plain(text)):
        return confirm_cancel(visit)  # while moving a visit, "cancel it" means the visit
    return stop_booking(state) if STOP.search(plain(text)) else None


def stop_booking(state: CallState) -> dict:
    return {
        "awaiting": None, "candidate_slots": [], "chosen_slot": None, "unclear_count": 0, "target_appointment": None,
        **say(prompts.VISIT_STAYS if state.target_appointment else prompts.NOTHING_BOOKED),
    }


def confirm_cancel(visit: Appointment) -> dict:
    return {
        "awaiting": "confirm_cancel", "target_appointment": visit, "candidate_slots": [], "chosen_slot": None,
        "unclear_count": 0, **say(prompts.confirm_cancelling(spoken(visit.slot.start))),
    }


def ask_again(state: CallState, question: str, reason: str = "repeated_unknown") -> dict:
    """Ask once more, then pass the call to staff."""
    if state.unclear_count:
        return {"awaiting": None, "handoff_reason": reason}
    return {"unclear_count": 1, **say(question)}


# ---------- Specialty ----------

def start_booking(state: CallState) -> dict:
    update = {
        "specialty": None, "visit_reason": None, "target_appointment": None, "candidate_slots": [], "chosen_slot": None, "unclear_count": 0,
    }
    request = plain(state.request_text or "")
    named = [specialty for specialty, pattern in NAMED.items() if pattern.search(request)]
    if OTHER_SPECIALTY.search(request) and not named:
        return {**update, "handoff_reason": "other_specialty"}
    if len(named) == 1 and not NEGATED.search(request):
        return {**update, **use_specialty(state, named[0], request)}
    return {**update, "awaiting": "specialty", **say(prompts.ASK_SPECIALTY)}


def use_specialty(state: CallState, specialty: Specialty, said: str) -> dict:
    """Primary care goes straight to times. Orthopedics first asks where the problem is, unless it was just said."""
    if specialty == "orthopedics":
        if not re.search(rf"\b{BODY_PART}\b", said):
            return {
                "specialty": specialty, "awaiting": "visit_reason", "unclear_count": 0, **say(prompts.ASK_BODY_PART),
            }
        return {"visit_reason": said, **offer_times(state, specialty, get_settings().now())}
    return offer_times(state, specialty, get_settings().now())


def hear_specialty(state: CallState) -> dict:
    if left := leave_booking(state):
        return left
    text = plain(state.messages[-1].text)
    if SOMETHING_ELSE.fullmatch(text):
        return {"awaiting": None, "handoff_reason": "other_specialty"}
    found = [s for s in NAMED if NAMED[s].search(text) or ANSWERS[s].search(text)]
    if len(found) == 1 and not NEGATED.search(text) and not OTHER_SPECIALTY.search(text):
        return use_specialty(state, found[0], text)
    reply = ask_json(about_last_message(state, prompts.FIND_SPECIALTY), SpecialtyAnswer)
    if reply.emergency:
        return EMERGENCY
    if reply.specialty == "other":
        return {"awaiting": None, "handoff_reason": "other_specialty"}
    if reply.specialty == "unclear":
        return ask_again(state, prompts.ASK_SPECIALTY)
    return use_specialty(state, reply.specialty, text)


def hear_visit_reason(state: CallState) -> dict:
    """Any answer will do. It is kept for staff, never logged."""
    if left := leave_booking(state):
        return left
    text = state.messages[-1].text
    if not ONLY_BODY_PART.fullmatch(plain(text)) and not SOMETHING_ELSE.fullmatch(plain(text)):
        try:
            if ask_json(about_last_message(state, prompts.CHECK_ORTHOPEDIC_REASON), Answer).emergency:
                return EMERGENCY
        except LLMError:
            pass  # The fixed patterns have already checked it, so a busy model needn't stop the booking.
    return {"visit_reason": text, **offer_times(state, state.specialty, get_settings().now())}


# ---------- Times ----------

def offer_times(
    state: CallState, specialty: Specialty, start: datetime, doctor: int | None = None, seen: list[int] | None = None,
    after: bool = False, gone: bool = False,
) -> dict:
    """Offer up to three times with one doctor, all in the first week that has any from `start`.

    `doctor` is the one to look at first, and `seen` those whose times didn't suit. Once a doctor has no more times,
    the next one's are offered. `after` is for a patient who turned down the last offer; `gone` for one whose time was
    just taken.
    """
    seen = seen or []
    update = {"specialty": specialty, "candidate_slots": [], "chosen_slot": None, "more_times": None, "unclear_count": 0}
    now = get_settings().now()
    try:
        found = search_slots(SlotQuery(specialty=specialty, start=now, end=now.date() + timedelta(days=DAYS_TO_SEARCH)))
    except EHRError as error:
        return {**update, **system_failed(error)}  # keeps the specialty, for staff
    by_doctor: dict[int, list[Slot]] = {}
    for slot in found:
        by_doctor.setdefault(slot.clinician_id, []).append(slot)

    slots = [slot for slot in by_doctor.get(doctor, []) if slot.start >= start]
    others = [other for other in sorted(by_doctor) if other != doctor and other not in seen]
    same_doctor = bool(slots)
    if not slots:
        if not others:
            return {**update, "awaiting": None, "handoff_reason": "no_suitable_time"}
        if doctor is not None:
            seen = [*seen, doctor]
        doctor, *others = others
        slots, start = by_doctor[doctor], now

    monday = monday_of(slots[0].start)
    offered = [slot for slot in slots if slot.start.date() < monday + timedelta(days=7)][:MAX_OFFERED]
    when = ""
    if after and same_doctor and state.candidate_slots:
        weeks_on = (monday - monday_of(state.candidate_slots[0].start)).days // 7
        when = {0: " later that week", 1: " the week after"}.get(weeks_on, f" in the week of {monday.day} {monday:%b}")
    if gone:
        text = prompts.TIME_TAKEN if len(offered) > 1 else prompts.TIME_TAKEN_ONE_LEFT
    else:
        text = prompts.offer(offered[0].clinician, len(offered), when)
    return {
        **update, "awaiting": "time", "candidate_slots": offered, "search_from": start, "seen_clinicians": seen,
        "more_times": "later" if len(slots) > len(offered) else "other_doctor" if others else None, **say(text),
    }


def offer_again(state: CallState, gone: bool = False) -> dict:
    """Go back to the times the patient chose from."""
    return offer_times(
        state, state.specialty, state.search_from, state.chosen_slot.clinician_id, state.seen_clinicians, gone=gone
    )


def choose(state: CallState, slot: Slot) -> dict:
    # A new key for each choice. If "yes" has to be sent twice, both times carry the same one.
    return {
        "awaiting": "confirm", "chosen_slot": slot, "booking_key": uuid4().hex, "unclear_count": 0,
        **say((prompts.confirm_moving if state.target_appointment else prompts.confirm_booking)(spoken(slot.start))),
    }


def hear_time(state: CallState) -> dict:
    slots = state.candidate_slots
    for slot in slots:
        if slot.id == state.picked_slot_id:
            return choose(state, slot)
    if left := leave_booking(state):
        return left
    text = state.messages[-1].text
    if plain(text) == NOTHING_FITS:
        return {"awaiting": None, "handoff_reason": "no_suitable_time"}
    if OTHER_DOCTOR.search(plain(text)):
        return offer_other_doctor(state)
    matches = named_times(text, [slot.start for slot in slots])
    if matches is not None:
        if len(matches) == 1:
            return choose(state, slots[matches[0]])
        if matches:
            return say(prompts.WHICH_TIME)
        return ask_again(state, prompts.NOT_OPEN, "no_suitable_time")
    if len(slots) == 1 and is_only_yes(text):
        return choose(state, slots[0])
    if NONE_FIT.search(plain(text)) or ONLY_NO.fullmatch(plain(text)):
        return offer_later(state)

    times = "\n".join(f"{number}. {spoken(slot.start)}" for number, slot in enumerate(slots, 1))
    instructions = f"{prompts.SPECIALIST[state.specialty]}\n\n{prompts.FIND_TIME}\n{times}"
    reply = ask_json(about_last_message(state, instructions), TimeAnswer)
    if reply.emergency:
        return EMERGENCY
    if reply.answer == "chosen" and reply.number and 1 <= reply.number <= len(slots):
        return choose(state, slots[reply.number - 1])
    if reply.answer == "none_fit":
        return offer_later(state)
    if reply.answer == "stop":
        return stop_booking(state)
    return ask_again(state, prompts.WHICH_TIME)


def offer_later(state: CallState) -> dict:
    last = state.candidate_slots[-1]
    start = last.start + timedelta(minutes=1)
    return offer_times(state, state.specialty, start, last.clinician_id, state.seen_clinicians, after=True)


def offer_other_doctor(state: CallState) -> dict:
    seen = [*state.seen_clinicians, state.candidate_slots[0].clinician_id]
    return offer_times(state, state.specialty, get_settings().now(), seen=seen)


# ---------- Confirming ----------

def hear_confirmation(state: CallState) -> dict:
    if left := leave_booking(state):
        return left
    text = state.messages[-1].text
    if state.target_appointment and plain(text) == "yes move it":
        return book(state)
    if CONFIRMED.fullmatch(plain(text)) and not ONLY_THANKS.fullmatch(plain(text)):
        return book(state)
    matches = named_times(text, [slot.start for slot in state.candidate_slots]) or []
    if len(matches) == 1 and state.candidate_slots[matches[0]] != state.chosen_slot:
        return choose(state, state.candidate_slots[matches[0]])
    if SAYS_NO.match(plain(text)) or NONE_FIT.search(plain(text)):
        return offer_again(state)
    return ask_again(state, prompts.YES_OR_NO)


def saved_visit(state: CallState, appointment_id: int) -> Appointment:
    """What the record system now holds. If it stops answering, the time it has just confirmed."""
    try:
        return next(v for v in list_appointments(state.verified_patient_id, tries=1) if v.id == appointment_id)
    except EHRError:
        return Appointment(id=appointment_id, slot=state.chosen_slot)


def already_cancelled(state: CallState) -> dict:
    """The visit was cancelled meanwhile, perhaps in another tab. Look again at the visits that are left."""
    look_again = Request(intent="change_cancel", text="Change or cancel")
    return {
        "awaiting": None, "candidate_slots": [], "chosen_slot": None, "booking_key": None, "unclear_count": 0,
        "target_appointment": None, "pending_requests": [look_again, *state.pending_requests],
        **say(prompts.VISIT_GONE),
    }


def book(state: CallState) -> dict:
    """Book the chosen time, or move the visit being changed there."""
    slot_id, moving = state.chosen_slot.id, state.target_appointment
    try:
        if moving:
            appointment_id = reschedule(MoveQuery(appointment_id=moving.id, slot_id=slot_id))
        else:
            reason = state.visit_reason[:MAX_REASON] if state.visit_reason and state.specialty == "orthopedics" else None
            query = BookingQuery(
                patient_id=state.verified_patient_id, slot_id=slot_id, reason=reason, call_id=state.call_id,
            )
            appointment_id = book_appointment(query, state.booking_key)
    except TimeTaken:
        return offer_again(state, gone=True)
    except EHRError as error:
        if moving and error.status == 410:
            return already_cancelled(state)
        chosen = state.chosen_slot
        change = f"{'moving a visit to' if moving else 'booking'} {spoken(chosen.start)} with {chosen.clinician}"
        return system_failed(error, change)
    visit = saved_visit(state, appointment_id)
    return {
        "awaiting": None, "candidate_slots": [], "chosen_slot": None, "booking_key": None, "unclear_count": 0,
        "target_appointment": None, "booked_visit": visit,
        "done": [*state.done, f"{'moved a visit to' if moving else 'booked'} {spoken(visit.slot.start)} with {visit.slot.clinician}"],
        **say(prompts.see_you(spoken(visit.slot.start)), prompts.MOVED if moving else prompts.BOOKED),
    }
