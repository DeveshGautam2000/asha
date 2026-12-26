import uuid

import pytest
from fastapi.testclient import TestClient

from api.main import UI_DIR, app

client = TestClient(app)
MAYA = "Maya Fernandes, 14 March 1988"


class Caller:
    def __init__(self):
        self.id = uuid.uuid4().hex
        self.last = client.post("/chat/reset", json={"call_id": self.id}).json()

    def say(self, *turns, slot_id=None):
        for text in turns:
            response = client.post("/chat", json={"call_id": self.id, "text": text, "slot_id": slot_id})
            assert response.status_code == 200, response.text
            self.last = response.json()
        return self.last["message"]["text"]

    @property
    def note(self):
        return self.last["message"]["note"]

    @property
    def state(self):
        return self.last["state"]

    def times(self, status):
        return [block["start"] for block in self.last["diary"]["blocks"] if block["status"] == status]


@pytest.fixture
def caller():
    return Caller()


def test_booking_matches_the_sample_conversation(caller):
    assert caller.last["diary"] is None
    assert caller.say("I need to book a check-up") == "What is your full name and date of birth?"
    assert caller.say(MAYA) == "Is this for primary care or orthopedics?"
    assert caller.last["diary"] is None
    assert caller.say("Primary care") == "Dr. Ortiz has three times open. Which suits you?"
    assert caller.last["diary"]["clinician"] == "Dr. Lena Ortiz"
    assert caller.times("open") == ["2027-01-05T10:00", "2027-01-05T14:30", "2027-01-07T09:00"]
    assert caller.say("Tue 10:00") == "Tue 5 Jan at 10:00 AM. Shall I book it?"
    assert (caller.times("held"), caller.times("open")) == (["2027-01-05T10:00"], [])
    assert caller.say("Yes") == "See you Tue 5 Jan at 10:00 AM."
    assert caller.note == "You're booked. Anything else I can help with?"
    assert caller.times("held") == []
    assert "2027-01-05T10:00" in caller.times("mine")
    assert caller.say("No, that's all") == "Thanks for calling. Take care."
    assert caller.state["ended"] is True


def test_cancelling_matches_the_sample_conversation(caller):
    assert caller.say("Change or cancel", MAYA) == "You have Mon 4 Jan at 3:00 PM. Move it or cancel it?"
    assert caller.times("mine") == ["2027-01-04T15:00"]
    assert caller.say("Cancel it") == "Cancel Mon 4 Jan at 3:00 PM?"
    assert caller.say("Yes") == "Your visit is cancelled."
    assert caller.note == "Anything else I can help with?"
    assert "2027-01-04T15:00" not in [block["start"] for block in caller.last["diary"]["blocks"]]


def test_failed_verification_matches_the_sample_conversation(caller):
    caller.say("Book a visit")
    assert caller.say("Maya") == "I need both your full name and date of birth, please."
    assert caller.say("I don't remember") == "Connecting you to the front desk."
    assert caller.note == "I couldn't confirm who you are, so a person will help."
    assert caller.state["ended"] is True
    assert caller.last["diary"] is None


@pytest.mark.parametrize("before", [
    [],
    ["Book a visit"],
    ["Book a visit", MAYA, "Primary care"],
    ["Book a visit", MAYA, "Primary care", "Tue 10:00"],
])
def test_an_emergency_stops_the_call_at_any_step(caller, before):
    caller.say(*before)
    assert caller.say("Actually, I have chest pain") == "Call your local emergency number now."
    assert caller.state["emergency"] and caller.state["ended"]
    assert caller.last["quick_replies"] == []
    if caller.last["diary"]:
        assert caller.times("held") == caller.times("open") == []


def test_a_slot_id_picks_that_time(caller):
    caller.say("Book a visit", MAYA, "Orthopedics")
    reply = caller.last["quick_replies"][1]
    assert reply == {"label": "Thu 3:30", "slot_id": "2027-01-07T15:30"}
    assert caller.say("anything", slot_id=reply["slot_id"]) == "Thu 7 Jan at 3:30 PM. Shall I book it?"


def test_none_of_these_offers_the_week_after_then_staff(caller):
    caller.say("Book a visit", MAYA, "Primary care")
    assert caller.say("None of these") == "Dr. Ortiz has three times open the week after. Which suits you?"
    assert caller.last["diary"]["week_start"] == "2027-01-11"
    assert caller.say("None of these") == "Connecting you to the front desk."


def test_moving_a_visit(caller):
    caller.say("Change or cancel", MAYA, "Move it")
    assert caller.say("Thu 9:00") == "Thu 7 Jan at 9:00 AM. Shall I move you there?"
    assert caller.times("mine") == ["2027-01-04T15:00"]
    caller.say("Yes")
    assert caller.note == "Your visit is moved. Anything else I can help with?"
    assert caller.times("mine") == ["2027-01-07T09:00"]


def test_saying_no_offers_the_times_again(caller):
    caller.say("Book a visit", MAYA, "Primary care", "Tue 10:00")
    assert caller.say("No") == "Dr. Ortiz has three times open. Which suits you?"
    assert caller.times("held") == []


def test_question_then_booking_verifies_only_once(caller):
    assert caller.say("Where do I park?") == "Parking is free in the garage next to the main entrance."
    caller.say("Book a visit", MAYA, "Primary care", "Tue 10:00", "Yes")
    assert caller.say("Book a visit") == "Is this for primary care or orthopedics?"
    assert caller.say("Primary care") == "Dr. Ortiz has two times open. Which suits you?"


def test_two_unclear_requests_go_to_staff(caller):
    assert caller.say("purple") == "Would you like to book, change a visit, or ask a question?"
    assert caller.say("purple") == "Connecting you to the front desk."


def test_taken_times_never_say_who_has_them(caller):
    caller.say("Book a visit", MAYA, "Primary care")
    taken = [block for block in caller.last["diary"]["blocks"] if block["status"] == "taken"]
    assert len(taken) == 25
    assert all(set(b) == {"start", "minutes", "status", "slot_id"} and b["slot_id"] is None for b in taken)


def test_starting_over_and_separate_calls_do_not_share_anything(caller):
    caller.say("Book a visit", MAYA, "Primary care")
    assert Caller().last["state"]["identity"] == "not_verified"
    again = client.post("/chat/reset", json={"call_id": caller.id}).json()
    assert again["state"]["identity"] == "not_verified"
    assert again["diary"] is None


def test_nothing_happens_after_the_call_ends(caller):
    caller.say("Talk to a person")
    assert caller.say("Book a visit") == "This call has ended."
    assert caller.state["ended"] is True


@pytest.mark.parametrize("text", ["i cant breath", "his face is drooping", "I took too many pills"])
def test_the_page_uses_the_same_emergency_check(caller, text):
    caller.say(text)
    assert caller.state["emergency"] and caller.state["ended"]


def test_an_emergency_is_caught_even_after_the_call_ends(caller):
    caller.say("Talk to a person")
    assert caller.say("I have chest pain") == "Call your local emergency number now."
    assert caller.state["emergency"]


# For the agent log and the progress line

def used(caller):
    return [(call["name"], call["result"]) for call in caller.last["tool_calls"]]


def test_each_reply_lists_only_its_own_tool_calls(caller):
    assert used(caller) == []
    caller.say("Book a visit")
    assert used(caller) == []
    caller.say(MAYA)
    assert used(caller) == [("find_patient", "1 match")]
    caller.say("Primary care")
    assert used(caller) == [("search_slots", "3 open times")]
    caller.say("Tue 10:00")
    assert used(caller) == []
    caller.say("Yes")
    assert used(caller) == [("book_appointment", "Confirmed")]
    caller.say("Change or cancel")
    assert used(caller) == [("list_appointments", "2 upcoming")]


@pytest.mark.parametrize("turns, call", [
    (["Where do I park?"], ("search_faq", "1 answer found")),
    (["Book a visit", "Maya"], ("find_patient", "No match")),
    (["Change or cancel", MAYA, "Cancel it", "Yes"], ("cancel_appointment", "Cancelled, time freed")),
    (["Change or cancel", MAYA, "Move it", "Thu 9:00", "Yes"], ("reschedule", "Confirmed")),
    (["Talk to a person"], ("handoff", "Summary sent to front desk")),
    (["Book a visit", MAYA, "Something else"], ("handoff", "Summary sent to right team")),
    (["I have chest pain"], ("emergency_check", "Matched, sent to staff")),
])
def test_tool_calls_never_include_patient_details(caller, turns, call):
    caller.say(*turns)
    assert used(caller)[-1] == call
    # Everything the agent log and progress line show, besides the diary
    shown = str([caller.last["tool_calls"], caller.state])
    assert "1988" not in shown and "Fernandes" not in shown


def test_every_path_and_step_is_on_the_progress_line(caller):
    script = (UI_DIR / "chat.js").read_text(encoding="utf-8")
    talks = [
        ["Book a visit", MAYA, "Primary care", "Tue 10:00", "Yes", "yes", "No, that's all"],
        ["Change or cancel", MAYA, "Move it", "Thu 9:00", "Yes", "No, that's all"],
        ["Where do I park?", "No"],
        ["Talk to a person"],
    ]
    for turns in talks:
        caller = Caller()
        for text in turns:
            caller.say(text)
            assert f"  {caller.state['path']}: [" in script
            assert caller.state["step"] == "ended" or f"{caller.state['step']}: \"" in script


def test_staff_messages_match_the_design(caller):
    caller.say("Talk to a person")
    assert caller.note == "They will see what you've told me and check who you are."
    other = Caller()
    assert other.say("Book a visit", MAYA, "Something else") == "Connecting you to the right team."


def test_yes_to_anything_else_goes_back_to_the_need_step(caller):
    caller.say("Where do I park?", "yes")
    assert (caller.state["path"], caller.state["step"]) == ("none", "need")
