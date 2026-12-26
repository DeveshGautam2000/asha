from datetime import date

import httpx
import pytest
from sqlmodel import Session, select

from agent import prompts, tools
from agent.graph import start_call, take_turn
from agent.nodes import changing, intent
from agent.prompts import ANYTHING_ELSE, EMERGENCY
from mock_epic.models import Appointment, Slot

MAYA = "Maya Fernandes, 14 March 1988"
READY = ["Change or cancel", MAYA]
MONDAY, TUESDAY, WEDNESDAY = "2027-01-04T15:00", "2027-01-05T10:00", "2027-01-06T11:00"
WHICH = "You have Mon 4 Jan at 3:00 PM and Tue 5 Jan at 10:00 AM. Which one?"


@pytest.fixture(autouse=True)
def model(epic, monkeypatch):
    """Canned model replies for this branch. Fails if the model is asked when the code should have understood."""
    replies = []

    def ask(messages, answer):
        assert replies, f"The model was asked about {messages[-1]['content']!r}"
        return answer.model_validate(replies.pop(0))

    monkeypatch.setattr(changing, "ask_json", ask)
    return replies


@pytest.fixture
def asks_for(monkeypatch):
    """Make the model hear a change request in the patient's first message."""
    def ask(messages, answer):
        text = messages[-1]["content"]
        return answer.model_validate({"emergency": False, "requests": [{"intent": "change_cancel", "text": text}]})

    monkeypatch.setattr(intent, "ask_json", ask)


def talk(*turns, state=None, slot_id=None):
    state = state or start_call("abc")
    for text in turns:
        state = take_turn(state, text, slot_id=slot_id)
    return state


def said(state):
    return state.messages[-1].text


def visits(engine):
    with Session(engine) as session:
        query = select(Appointment).join(Slot).where(Appointment.patient_id == 1, Appointment.status == "booked", Slot.start >= date(2027, 1, 4))
        return sorted(a.slot.start.isoformat(timespec="minutes") for a in session.exec(query))


def is_free(engine, start):
    with Session(engine) as session:
        return "free" in [slot.status for slot in session.exec(select(Slot)) if slot.start.isoformat(timespec="minutes") == start]


def add_visit(epic, *starts):
    """Give Maya more visits."""
    for start in starts:
        for specialty in ("primary_care", "orthopedics"):
            for slot in epic.get("/Slot", params={"specialty": specialty, "start": start, "end": start[:10]}).json():
                if slot["start"].startswith(start) and slot["practitioner"]["id"] in (1, 2):
                    assert epic.post("/Appointment", json={"patient_id": 1, "slot_id": slot["id"]}).status_code == 201


# Cancelling

def test_cancelling_matches_the_sample_conversation(engine):
    state = talk(*READY)
    assert said(state) == "You have Mon 4 Jan at 3:00 PM. Move it or cancel it?"
    state = talk("Cancel it", state=state)
    assert said(state) == "Cancel Mon 4 Jan at 3:00 PM?"
    assert visits(engine) == [MONDAY]  # nothing happens before "yes"
    state = talk("Yes", state=state)
    assert [m.text for m in state.messages[-2:]] == ["Your visit is cancelled.", ANYTHING_ELSE]
    assert visits(engine) == []
    assert is_free(engine, MONDAY)
    assert (state.awaiting, state.target_appointment) == (None, None)
    assert [call.name for call in state.tool_calls] == ["cancel_appointment"]


@pytest.mark.parametrize("text", ["yes please", "Yes, cancel it", "cancel it", "ok"])
def test_a_clear_yes_cancels(engine, text):
    talk(*READY, "Cancel it", text)
    assert visits(engine) == []


@pytest.mark.parametrize("text", ["No", "don't cancel it", "never mind", "keep it"])
def test_no_leaves_the_visit_alone(engine, text):
    state = talk(*READY, "Cancel it", text)
    assert [m.text for m in state.messages[-2:]] == [prompts.VISIT_STAYS, ANYTHING_ELSE]
    assert visits(engine) == [MONDAY]


@pytest.mark.parametrize("text", ["maybe", "thanks", "please don't cancel", "what happens if I do"])
def test_anything_unclear_does_not_cancel(engine, text):
    state = talk(*READY, "Cancel it", text)
    assert said(state) == prompts.YES_OR_NO
    assert visits(engine) == [MONDAY]
    assert talk("hmm", state=state).handoff_reason == "repeated_unknown"


def test_moving_instead_of_cancelling():
    assert talk(*READY, "Cancel it", "no, move it instead").awaiting == "time"


# Moving

def test_moving_a_visit(engine):
    state = talk(*READY, "Move it")
    assert said(state) == "Dr. Ortiz has three times open. Which suits you?"
    state = talk("Thu 9:00", state=state)
    assert said(state) == "Thu 7 Jan at 9:00 AM. Shall I move you there?"
    assert visits(engine) == [MONDAY]
    state = talk("Yes", state=state)
    moved, question = state.messages[-2:]
    assert (moved.text, moved.note, question.text) == ("See you Thu 7 Jan at 9:00 AM.", "Your visit is moved.", ANYTHING_ELSE)
    assert visits(engine) == ["2027-01-07T09:00"]
    assert is_free(engine, MONDAY)
    assert state.target_appointment is None


def test_a_time_taken_meanwhile_keeps_the_old_visit(engine):
    state = talk(*READY, "Move it", "Thu 9:00")
    with Session(engine) as session:
        session.get(Slot, state.chosen_slot.id).status = "busy"
        session.commit()
    state = talk("Yes", state=state)
    assert said(state) == prompts.TIME_TAKEN
    assert visits(engine) == [MONDAY]
    talk("Tue 10:00", "Yes", state=state)
    assert visits(engine) == [TUESDAY]


@pytest.mark.parametrize("turns", [["Move it"], ["Move it", "Thu 9:00"]])
def test_leaving_while_moving(engine, turns):
    state = talk(*READY, *turns)
    assert talk("never mind", state=state).messages[-2].text == prompts.VISIT_STAYS
    assert said(talk("actually just cancel it", state=state)) == "Cancel Mon 4 Jan at 3:00 PM?"
    assert talk("Talk to a person", state=state).handoff_reason == "human_requested"
    assert said(talk("I have chest pain", state=state)) == EMERGENCY
    assert visits(engine) == [MONDAY]


def test_a_new_booking_after_a_change_does_not_move_the_old_visit(engine):
    talk(*READY, "Move it", "never mind", "Book a visit", "Primary care", "Tue 10:00", "Yes")
    assert visits(engine) == [MONDAY, TUESDAY]


@pytest.mark.parametrize("turns, method", [(["Cancel it"], "DELETE"), (["Move it", "Tue 10:00"], "PATCH")])
def test_a_lost_reply_is_retried_safely(engine, epic, monkeypatch, turns, method):
    state = talk(*READY, *turns)
    lost = []

    class LosesFirstReply:
        def request(self, verb, path, **details):
            response = epic.request(verb, path, **details)
            if verb == method and not lost:
                lost.append(path)
                raise httpx.ReadTimeout("too slow")
            return response

    monkeypatch.setattr(tools, "get_client", LosesFirstReply)
    assert take_turn(state, "Yes").asked_anything_else
    assert lost
    assert visits(engine) == ([] if method == "DELETE" else [TUESDAY])


# Several visits

def test_asks_which_visit(engine, epic):
    add_visit(epic, TUESDAY)
    state = talk(*READY)
    assert said(state) == WHICH
    state = talk("Tuesday", state=state)
    assert said(state) == "You have Tue 5 Jan at 10:00 AM. Move it or cancel it?"
    talk("Cancel it", "Yes", state=state)
    assert visits(engine) == [MONDAY]


@pytest.mark.parametrize("text, start", [
    ("the first one", MONDAY), ("Mon 4 Jan, 3:00", MONDAY), ("the 6th", WEDNESDAY), ("orthopedics", WEDNESDAY),
    ("the one with Dr. Hale", WEDNESDAY), ("the last one", WEDNESDAY),
])
def test_ways_to_name_a_visit(epic, text, start):
    add_visit(epic, WEDNESDAY)
    assert talk(*READY, text).target_appointment.slot.start.isoformat(timespec="minutes") == start


def test_a_visit_selected_on_the_page(epic):
    add_visit(epic, TUESDAY)
    state = talk(*READY)
    picked = state.upcoming[1]
    assert talk("anything", state=state, slot_id=picked.slot.id).target_appointment == picked


def test_which_visit_and_what_to_do_in_one_message(epic):
    add_visit(epic, TUESDAY)
    assert said(talk(*READY, "cancel the Tuesday one")) == "Cancel Tue 5 Jan at 10:00 AM?"


def test_unclear_visits_ask_again_then_staff(epic, model):
    add_visit(epic, TUESDAY)
    model += [{"emergency": False, "number": None}, {"emergency": False, "number": 9}]
    state = talk(*READY, "purple")
    assert said(state) == WHICH
    assert talk("purple", state=state).handoff_reason == "repeated_unknown"


def test_the_model_can_tell_which_visit(epic, model):
    add_visit(epic, TUESDAY)
    model.append({"emergency": False, "number": 2})
    assert talk(*READY, "the check-up I just made").target_appointment.slot.start.day == 5


def test_many_visits_are_counted_not_listed(epic):
    add_visit(epic, TUESDAY, WEDNESDAY, "2027-01-07T09:00")
    state = talk(*READY)
    assert said(state) == "You have 4 upcoming visits. Which one?"
    assert len(state.upcoming) == 4


# What the first message already says

@pytest.mark.parametrize("text, reply", [
    ("I need to cancel my visit", "Cancel Mon 4 Jan at 3:00 PM?"),
    ("please reschedule my appointment", "Dr. Ortiz has three times open. Which suits you?"),
    ("change my appointment", "You have Mon 4 Jan at 3:00 PM. Move it or cancel it?"),
    ("when is my appointment", "You have Mon 4 Jan at 3:00 PM. Move it or cancel it?"),
])
def test_does_not_ask_what_was_already_said(asks_for, text, reply):
    assert said(talk(text, MAYA)) == reply


def test_only_trusts_the_day_when_cancelling(asks_for, epic):
    add_visit(epic, TUESDAY)
    assert said(talk("cancel my Tuesday visit", MAYA)) == "Cancel Tue 5 Jan at 10:00 AM?"
    state = talk("move my visit to Tuesday", MAYA)
    assert said(state) == WHICH
    assert talk("Monday", state=state).awaiting == "time"  # it remembers "move"


# Free text

@pytest.mark.parametrize("answer, awaiting", [("move", "time"), ("cancel", "confirm_cancel"), ("keep", None), ("unclear", "change")])
def test_the_model_reads_other_wording(model, answer, awaiting):
    model.append({"emergency": False, "answer": answer})
    assert talk(*READY, "something came up at work").awaiting == awaiting


def test_the_model_can_spot_an_emergency(model):
    model.append({"emergency": True, "answer": "unclear"})
    assert talk(*READY, "my newborn is floppy").handoff_reason == "emergency"


def test_change_it_means_move_it():
    assert talk(*READY, "change it").awaiting == "time"


# No visits

def test_no_visits_offers_a_booking(engine):
    state = talk(*READY, "Cancel it", "Yes", "Change or cancel")
    assert said(state) == "You have no upcoming visits. Would you like to book one?"
    yes = talk("Yes", state=state)
    assert (said(yes), yes.intent) == (prompts.ASK_SPECIALTY, "new_appointment")
    no = talk("No", state=state)
    assert (said(no), no.asked_anything_else, no.ended) == (ANYTHING_ELSE, True, False)
    assert talk("Where do I park?", state=state).intent == "faq"


def test_nothing_about_visits_is_said_before_the_identity_check():
    state = talk("Change or cancel")
    assert said(state) == prompts.ASK_IDENTITY
    assert (state.upcoming, state.tool_calls) == ([], [])
