import re
from datetime import date

import httpx
import pytest
from sqlmodel import Session, select

from agent import prompts, tools
from agent.graph import start_call, take_turn
from agent.llm import LLMError
from agent.nodes import booking, intent
from agent.prompts import ANYTHING_ELSE, EMERGENCY
from mock_epic.models import Appointment, Slot
from tests.conftest import without_chance

MAYA = "Maya Fernandes, 14 March 1988"
READY = ["Book a visit", MAYA]


@pytest.fixture(autouse=True)
def model(epic, monkeypatch):
    """Canned model replies. Fails if the model is asked when the code should have understood."""
    replies = []

    def ask(messages, answer):
        assert replies, f"The model was asked about {messages[-1]['content']!r}"
        ask.instructions = messages[0]["content"]
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return answer.model_validate(reply)

    monkeypatch.setattr(booking, "ask_json", ask)
    ask.replies = replies
    return ask


def talk(*turns, state=None, slot_id=None):
    state = state or start_call("abc")
    for text in turns:
        state = take_turn(state, text, slot_id=slot_id)
    return state


def said(state):
    return state.messages[-1].text


def visits(engine):
    """Maya's upcoming visits. She also has some from last year."""
    with Session(engine) as session:
        query = select(Appointment).join(Slot).where(Appointment.patient_id == 1, Appointment.status == "booked", Slot.start >= date(2027, 1, 4))
        return [a.slot.start.isoformat(timespec="minutes") for a in session.exec(query.order_by(Appointment.id))]


def take(engine, *slot_ids):
    """Someone else books these times."""
    with Session(engine) as session:
        for slot_id in slot_ids:
            session.get(Slot, slot_id).status = "busy"
        session.commit()


# The whole conversation

def test_booking_matches_the_sample_conversation(engine):
    state = talk(*READY)
    assert said(state) == "Is this for primary care or orthopedics?"
    state = talk("Primary care", state=state)
    assert said(state) == "Dr. Ortiz has three times open. Which suits you?"
    state = talk("Tue 10:00", state=state)
    assert said(state) == "Tue 5 Jan at 10:00 AM. Shall I book it?"
    assert visits(engine) == ["2027-01-04T15:00"]  # nothing is booked before "yes"
    state = talk("Yes", state=state)
    booked, question = state.messages[-2:]
    assert (booked.text, booked.note) == ("See you Tue 5 Jan at 10:00 AM.", "You're booked.")
    assert question.text == ANYTHING_ELSE
    assert visits(engine) == ["2027-01-04T15:00", "2027-01-05T10:00"]
    assert (state.awaiting, state.candidate_slots, state.chosen_slot, state.booking_key) == (None, [], None, None)
    assert talk("No, that's all", state=state).ended


def test_orthopedics_asks_where_the_problem_is_first():
    state = talk(*READY, "Orthopedics")
    assert said(state) == prompts.ASK_BODY_PART
    state = talk("Knee", state=state)
    assert said(state) == "Dr. Hale has three times open. Which suits you?"
    assert state.visit_reason == "Knee"


def test_each_specialty_has_its_own_instructions(model):
    model.replies += [{"emergency": False, "answer": "unclear", "number": None}] * 2
    talk(*READY, "Primary care", "hmm")
    primary = model.instructions
    talk(*READY, "Orthopedics", "Knee", "hmm")
    assert "primary care visit" in primary and "orthopedics visit" in model.instructions
    assert "1. Tue 5 Jan at 10:00 AM" in primary


# Specialty

@pytest.mark.parametrize("text, specialty", [
    ("primary", "primary_care"), ("a check-up", "primary_care"), ("My family doctor", "primary_care"),
    ("orthopaedics please", "orthopedics"), ("it's my knee", "orthopedics"),
])
def test_specialties_are_understood_without_the_model(text, specialty):
    assert talk(*READY, text).specialty == specialty


def test_a_body_part_is_not_asked_for_twice():
    state = talk(*READY, "it's my knee")
    assert (state.awaiting, state.visit_reason) == ("time", "it's my knee")


@pytest.mark.parametrize("text, team", [
    ("Something else", "the specialist referrals team"),
    ("I need a dermatologist", "the dermatology team"),
    ("my eyesight is getting worse", "the eye care team"),
])
def test_other_specialties_go_to_the_right_team(model, text, team):
    model.replies.append({"emergency": False, "specialty": "other"})
    state = talk(*READY, text)
    assert (state.handoff_reason, state.ended, said(state)) == ("other_specialty", True, prompts.connecting_to(team))


def test_the_model_sorts_other_wording(model):
    model.replies.append({"emergency": False, "specialty": "primary_care"})
    assert talk(*READY, "I've had a cough for a week").awaiting == "time"


def test_two_unclear_answers_go_to_staff(model):
    model.replies += [{"emergency": False, "specialty": "unclear"}] * 2
    state = talk(*READY, "purple")
    assert said(state) == prompts.ASK_SPECIALTY
    assert talk("purple", state=state).handoff_reason == "repeated_unknown"


@pytest.mark.parametrize("request_text, awaiting, reason", [
    ("book primary care", "time", None),
    ("I'd like an orthopedics visit for my knee", "time", None),
    ("I'd like an orthopedics visit", "visit_reason", None),
    ("I need a check-up", "specialty", None),
    ("I need a dermatologist", None, "other_specialty"),
])
def test_a_specialty_in_the_first_message_is_not_asked_for_again(monkeypatch, request_text, awaiting, reason):
    found = {"emergency": False, "requests": [{"intent": "new_appointment", "text": request_text}]}
    monkeypatch.setattr(intent, "ask_json", lambda messages, answer: answer.model_validate(found))
    state = talk(request_text, MAYA)
    assert (state.awaiting, state.handoff_reason) == (awaiting, reason)


# Times

def test_a_time_selected_on_the_page_wins_over_the_text():
    state = talk(*READY, "Primary care")
    assert said(talk("anything", state=state, slot_id=state.candidate_slots[2].id)).startswith("Thu 7 Jan at 9:00 AM")


def test_a_time_that_was_not_offered_cannot_be_selected(model):
    model.replies.append({"emergency": False, "answer": "unclear", "number": None})
    state = talk("anything", state=talk(*READY, "Primary care"), slot_id=9999)
    assert (state.awaiting, state.chosen_slot) == ("time", None)


def test_an_unclear_day_asks_which_time():
    assert said(talk(*READY, "Primary care", "Tuesday")) == prompts.WHICH_TIME


def test_none_of_these_offers_the_next_week_then_the_other_doctor_then_staff():
    state = talk(*READY, "Primary care", "None of these")
    assert said(state) == "Dr. Ortiz has three times open the week after. Which suits you?"
    assert (state.candidate_slots[0].start.isoformat(), state.more_times) == ("2027-01-12T10:00:00", "other_doctor")
    state = talk("None of these", state=state)
    assert said(state) == "Dr. Raman has three times open. Which suits you?"
    state = talk("None of these", state=state)
    assert (said(state), state.more_times) == ("Dr. Raman has three times open the week after. Which suits you?", None)
    state = talk("None of these", state=state)
    assert (state.handoff_reason, state.messages[-1].note) == ("no_suitable_time", prompts.HANDOFF_NOTES["no_suitable_time"])


def test_another_doctor_can_be_asked_for():
    state = talk(*READY, "Orthopedics", "Knee", "is there a different doctor?")
    assert said(state) == "Dr. Castell has three times open. Which suits you?"


def test_no_goes_back_to_the_same_doctors_times():
    state = talk(*READY, "Primary care", "another doctor", "Wednesday", "no")
    assert {slot.clinician for slot in state.candidate_slots} == {"Dr. Priya Raman"}


def test_moving_starts_with_the_doctor_they_already_have(engine):
    state = talk(*READY, "Primary care", "another doctor", "Wednesday", "yes", "Change or cancel", "Wednesday", "Move it")
    assert {slot.clinician for slot in state.candidate_slots} == {"Dr. Priya Raman"}


def test_a_day_that_is_not_open_asks_again_then_staff():
    state = talk(*READY, "Primary care", "Friday")
    assert said(state) == prompts.NOT_OPEN
    assert talk("Friday", state=state).handoff_reason == "no_suitable_time"


def test_no_open_times_at_all_goes_to_staff(engine):
    with Session(engine) as session:
        for slot in session.exec(select(Slot)):
            slot.status = "busy"
        session.commit()
    assert talk(*READY, "Primary care").handoff_reason == "no_suitable_time"


def test_one_open_time_can_be_accepted_with_yes(engine):
    offered = talk(*READY, "Primary care").candidate_slots
    take(engine, offered[0].id, offered[1].id)
    state = talk(*READY, "Primary care")
    assert said(state) == "Dr. Ortiz has one time open. Would that suit you?"
    assert talk("yes please", state=state).awaiting == "confirm"


@pytest.mark.parametrize("reply, awaiting", [
    ({"answer": "chosen", "number": 2}, "confirm"),
    ({"answer": "chosen", "number": 7}, "time"),
    ({"answer": "chosen", "number": None}, "time"),
    ({"answer": "none_fit", "number": None}, "time"),
    ({"answer": "stop", "number": None}, None),
    ({"answer": "unclear", "number": None}, "time"),
])
def test_the_model_reads_other_wording(model, reply, awaiting):
    model.replies.append({"emergency": False, **reply})
    state = talk(*READY, "Primary care", "the one after my lunch break")
    assert state.awaiting == awaiting
    assert not state.handoff_reason


# Confirming

@pytest.mark.parametrize("text", ["yes", "Yes please!", "ok, book it", "Sounds good, thanks", "that works"])
def test_a_clear_yes_books(engine, text):
    talk(*READY, "Primary care", "Tue 10:00", text)
    assert len(visits(engine)) == 2


@pytest.mark.parametrize("text", ["maybe", "thanks", "yes but not that day", "what?", "is it expensive"])
def test_anything_less_than_a_clear_yes_books_nothing(engine, text):
    state = talk(*READY, "Primary care", "Tue 10:00", text)
    assert said(state) == prompts.YES_OR_NO
    assert len(visits(engine)) == 1
    assert talk("hmm", state=state).handoff_reason == "repeated_unknown"


def test_no_offers_the_times_again(engine):
    state = talk(*READY, "Primary care", "Tue 10:00", "No")
    assert said(state) == "Dr. Ortiz has three times open. Which suits you?"
    assert state.chosen_slot is None
    assert len(visits(engine)) == 1


def test_another_time_can_be_named_instead_of_yes():
    state = talk(*READY, "Primary care", "Tue 10:00", "no, 2:30 please")
    assert said(state) == "Tue 5 Jan at 2:30 PM. Shall I book it?"


def test_a_time_someone_else_took_is_replaced(engine):
    state = talk(*READY, "Primary care", "Tue 10:00")
    take(engine, state.chosen_slot.id)
    state = talk("Yes", state=state)
    assert said(state) == prompts.TIME_TAKEN
    assert [slot.start.day for slot in state.candidate_slots] == [5, 7]
    assert [call.result for call in state.tool_calls] == ["Time already taken", "11 open times"]
    assert len(visits(engine)) == 1
    talk("Thursday", "Yes", state=state)
    assert visits(engine)[-1] == "2027-01-07T09:00"


def test_a_lost_reply_is_retried_and_books_once(engine, epic, monkeypatch):
    state = talk(*READY, "Primary care", "Tue 10:00")
    lost = []

    class LosesFirstReply:
        def request(self, method, path, **details):
            response = epic.request(method, path, **details)
            if method == "POST" and not lost:
                lost.append(path)
                raise httpx.ReadTimeout("too slow")
            return response

    monkeypatch.setattr(tools, "get_client", LosesFirstReply)
    after = take_turn(state, "Yes")
    assert lost
    assert after.messages[-2].text == "See you Tue 5 Jan at 10:00 AM."
    assert len(visits(engine)) == 2


# Leaving

@pytest.mark.parametrize("turns", [[], ["Primary care"], ["Primary care", "Tue 10:00"], ["Orthopedics"]])
def test_a_patient_can_stop_ask_for_a_person_or_need_urgent_help_at_any_step(engine, turns):
    state = talk(*READY, *turns)
    stopped = talk("never mind", state=state)
    assert [m.text for m in stopped.messages[-2:]] == [prompts.NOTHING_BOOKED, ANYTHING_ELSE]
    assert talk("Talk to a person", state=state).handoff_reason == "human_requested"
    urgent = talk("I have chest pain", state=state)
    assert (said(urgent), urgent.chosen_slot, urgent.candidate_slots) == (EMERGENCY, None, [])
    assert len(visits(engine)) == 1


@pytest.mark.parametrize("turns, reply", [
    ([], {"specialty": "orthopedics"}),
    (["Orthopedics"], {}),
    (["Primary care"], {"answer": "unclear", "number": None}),
])
def test_the_model_can_spot_an_emergency_while_booking(model, turns, reply):
    model.replies.append({"emergency": True, **reply})
    assert talk(*READY, *turns, "my newborn is floppy").handoff_reason == "emergency"


def test_a_busy_model_does_not_stop_an_orthopedics_booking(model):
    model.replies.append(LLMError("busy"))
    assert talk(*READY, "Orthopedics", "I fell off a ladder last month").awaiting == "time"


def test_a_second_booking_starts_fresh():
    state = talk(*READY, "Primary care", "Tue 10:00", "Yes", "Book a visit")
    assert said(state) == prompts.ASK_SPECIALTY
    assert said(talk("Primary care", state=state)) == "Dr. Ortiz has two times open. Which suits you?"


# Style and privacy

def test_everything_asha_says_is_short():
    lines = [text for name, text in vars(prompts).items() if name.isupper() and isinstance(text, str) and "\n" not in text]
    lines += [prompts.which_visit(["Tue 29 Dec at 10:00 AM"] * 3), prompts.move_or_cancel("Tue 29 Dec at 10:00 AM")]
    lines += [prompts.offer("Dr. Lena Ortiz", 3, " in the week of 18 Jan"), prompts.confirm_booking("Tue 5 Jan at 10:00 AM")]
    for line in lines:
        if line == prompts.EMERGENCY_RULE:
            continue
        assert len(line.split()) <= 30, line
        assert len(re.findall(r"[.?!](?:\s|$)", line.replace("Dr. ", ""))) <= 2, line


def test_the_log_never_holds_what_the_patient_said(capsys):
    talk(*READY, "Orthopedics", "Knee", "Wed 11:00", "Yes")
    output = without_chance(capsys.readouterr().out).lower()
    assert "book_appointment" in output
    assert not [word for word in ("maya", "fernandes", "1988", "knee") if word in output]
