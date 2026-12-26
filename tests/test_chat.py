"""The chat page's API, running the real agent against the test mock Epic."""

import uuid

import pytest
from fastapi.testclient import TestClient

from agent import tools
from agent.llm import LLMError
from agent.nodes import booking, changing, faq, intent
from agent.prompts import CANT_READ, CANT_READ_NOTE
from api import calls
from api.main import UI_DIR, app

client = TestClient(app)
MAYA = "Maya Fernandes, 14 March 1988"
BOOKING = ["Book a visit", MAYA, "Primary care"]


class Caller:
    def __init__(self):
        self.id = uuid.uuid4().hex
        self.last = client.post("/chat/reset", json={"call_id": self.id}).json()

    def post(self, text, slot_id=None):
        return client.post("/chat", json={"call_id": self.id, "text": text, "slot_id": slot_id})

    def say(self, *turns, slot_id=None):
        for text in turns:
            response = self.post(text, slot_id)
            assert response.status_code == 200, response.text
            self.last = response.json()
        return self.last["message"]["text"]

    @property
    def note(self):
        return self.last["message"]["note"]

    @property
    def state(self):
        return self.last["state"]

    @property
    def replies(self):
        return [reply["label"] for reply in self.last["quick_replies"]]

    def times(self, status):
        return [block["start"] for block in self.last["diary"]["blocks"] if block["status"] == status]


@pytest.fixture
def caller(epic):
    return Caller()


def test_the_page_follows_a_real_booking(caller):
    assert (caller.state["path"], caller.state["step"], caller.last["diary"]) == ("none", "need", None)
    assert caller.replies == ["Book a visit", "Change or cancel", "Where do I park?", "Talk to a person"]
    caller.say("Book a visit")
    assert (caller.state["path"], caller.state["step"], caller.state["identity"]) == ("new_appointment", "identity", "not_verified")
    caller.say(MAYA)
    assert (caller.state["step"], caller.state["identity"], caller.last["diary"]) == ("specialty", "verified", None)
    caller.say("Primary care")
    assert caller.state["step"] == "choose_time"
    assert caller.replies == ["Tue 5 Jan, 10:00 AM", "Tue 5 Jan, 2:30 PM", "Thu 7 Jan, 9:00 AM", "None of these"]
    assert caller.last["diary"]["clinician"] == "Dr. Lena Ortiz"
    assert caller.last["diary"]["week_start"] == "2027-01-04"
    assert caller.times("open") == ["2027-01-05T10:00", "2027-01-05T14:30", "2027-01-07T09:00"]
    assert caller.times("mine") == ["2027-01-04T15:00"]
    caller.say("Tue 10:00", slot_id=caller.last["quick_replies"][0]["slot_id"])
    assert (caller.state["step"], caller.times("held"), caller.times("open")) == ("confirm", ["2027-01-05T10:00"], [])
    assert caller.say("Yes") == "See you Tue 5 Jan at 10:00 AM."
    assert caller.note == "You're booked. Anything else I can help with?"
    assert (caller.state["step"], caller.times("held")) == ("anything_else", [])
    assert caller.times("mine") == ["2027-01-04T15:00", "2027-01-05T10:00"]
    assert caller.say("No, that's all") == "Thanks for calling. Take care."
    assert (caller.state["step"], caller.state["ended"], caller.replies) == ("ended", True, [])


def test_a_booking_is_there_for_the_next_call(caller):
    caller.say(*BOOKING, "Tue 10:00", "Yes")
    other = Caller()
    other.say(*BOOKING)
    assert other.times("open") == ["2027-01-05T14:30", "2027-01-07T09:00"]


def test_the_agent_log_shows_real_calls(caller):
    def used():
        return [(call["name"], call["result"]) for call in caller.last["tool_calls"]]

    caller.say("Book a visit")
    assert used() == []
    caller.say(MAYA)
    assert used() == [("find_patient", "1 match")]
    caller.say("Primary care")
    assert used() == [("search_slots", "5 open times")]
    caller.say("Tue 10:00")
    assert used() == []
    caller.say("Yes")
    assert used() == [("book_appointment", "Confirmed"), ("list_appointments", "2 upcoming")]
    assert "1988" not in str(caller.last) and "Fernandes" not in str(caller.last)


@pytest.mark.parametrize("before", [[], ["Book a visit"], BOOKING, [*BOOKING, "Tue 10:00"], ["Talk to a person"]])
def test_an_emergency_stops_the_call_at_any_step(caller, before):
    caller.say(*before)
    assert caller.say("Actually, I have chest pain") == "Call your local emergency number now."
    assert caller.state == {**caller.state, "path": "human", "step": "staff", "emergency": True, "ended": True}
    assert caller.replies == []
    assert [call["name"] for call in caller.last["tool_calls"]] == ["emergency_check", "handoff"]
    if caller.last["diary"]:
        assert caller.times("held") == caller.times("open") == []


def test_failed_verification_matches_the_sample_conversation(caller):
    caller.say("Book a visit")
    assert caller.say("Maya") == "I need both your full name and date of birth, please."
    assert caller.state["identity"] == "failed_once"
    assert caller.say("I don't remember") == "Connecting you to the front desk."
    assert caller.note == "I couldn't confirm who you are, so a person will help."
    assert caller.last["diary"] is None


def test_staff_messages_match_the_design(caller):
    caller.say("Talk to a person")
    assert caller.note == "They will see what you've told me and check who you are."
    known = Caller()
    known.say("Book a visit", MAYA, "Talk to a person")
    assert known.note == "They will see what you've told me, so you won't need to repeat it."
    other = Caller()
    assert other.say("Book a visit", MAYA, "Something else") == "Connecting you to the specialist referrals team."


def test_questions_are_answered_on_the_page(caller):
    assert caller.say("Where do I park?") == "Parking is free in the garage next to the main entrance."
    assert caller.last["tool_calls"][0]["result"].startswith("Found in parking.md")
    assert caller.state["path"] == "faq"
    assert caller.note == "Anything else I can help with?"
    assert caller.state["step"] == "anything_else"
    caller.say("yes")
    assert (caller.state["path"], caller.state["step"]) == ("none", "need")


def test_taken_times_never_say_who_has_them(caller):
    caller.say(*BOOKING)
    taken = [block for block in caller.last["diary"]["blocks"] if block["status"] == "taken"]
    assert len(taken) == 25
    assert all(set(b) == {"start", "minutes", "status", "slot_id"} and b["slot_id"] is None for b in taken)


def test_an_outage_goes_to_staff(caller, monkeypatch):
    caller.say("Book a visit")

    def fail():
        raise tools.EHRError("GET /Patient: 503", 503)

    monkeypatch.setattr(tools, "get_client", fail)
    assert caller.say(MAYA) == "Connecting you to the front desk."
    assert caller.note.startswith("Sorry")
    assert (caller.state["path"], caller.state["ended"], caller.last["diary"]) == ("human", True, None)


def test_a_diary_problem_does_not_lose_the_booking(caller, monkeypatch):
    def fail(*args, **options):
        raise tools.EHRError("GET /Practitioner: 503", 503)

    caller.say(*BOOKING, "Tue 10:00")
    monkeypatch.setattr("api.view.clinician_week", fail)
    assert caller.say("Yes") == "See you Tue 5 Jan at 10:00 AM."
    assert caller.last["diary"] is None


# When no model answers

@pytest.fixture
def no_model(monkeypatch):
    def busy(*args):
        raise LLMError("busy")

    for module in (intent, booking, changing):
        monkeypatch.setattr(module, "ask_json", busy)


def test_a_message_no_model_can_read_leaves_the_call_as_it_was(caller, no_model):
    before = caller.replies
    assert caller.say("I need a check-up") == CANT_READ
    assert caller.note == CANT_READ_NOTE
    assert (caller.replies, caller.state["step"], caller.state["ended"]) == (before, "need", False)
    assert [(call["name"], call["result"]) for call in caller.last["tool_calls"]] == [("model", "No answer")]
    assert caller.say("Book a visit") == "What is your full name and date of birth?"


def test_a_person_is_always_offered_and_the_diary_stays(caller, no_model):
    caller.say(*BOOKING)
    times, open_times = caller.replies, caller.times("open")
    assert caller.say("whichever has less traffic") == CANT_READ
    assert caller.replies == [*times, "Talk to a person"]
    assert (caller.state["step"], caller.times("open")) == ("choose_time", open_times)
    assert caller.say("Talk to a person") == "Connecting you to the front desk."


@pytest.mark.parametrize("before", [
    [], ["Book a visit"], ["Book a visit", MAYA], ["Book a visit", MAYA, "Orthopedics"], BOOKING,
    [*BOOKING, "Tue 10:00"], [*BOOKING, "Tue 10:00", "Yes"], [*BOOKING, "Tue 10:00", "Yes", "Change or cancel"],
    ["Change or cancel", MAYA], ["Change or cancel", MAYA, "Move it"], ["Change or cancel", MAYA, "Cancel it"],
    ["Change or cancel", "Lisa Martinez, 28 January 1982"],
])
def test_every_button_works_without_a_model(caller, no_model, before):
    caller.say(*before)
    state = calls.current(caller.id)
    buttons = [*caller.last["quick_replies"], {"label": "Talk to a person", "slot_id": None}]
    for button in buttons:
        calls.calls[caller.id].state = state  # back to this step
        assert caller.say(button["label"], slot_id=button["slot_id"]) != CANT_READ, button["label"]


# The visit just booked

def test_the_visit_is_shown_once_booked_and_at_the_goodbye(caller):
    caller.say(*BOOKING, "Tue 10:00")
    assert caller.last["visit"] is None
    visit = {"start": "2027-01-05T10:00", "minutes": 60, "clinician": "Dr. Lena Ortiz", "specialty": "primary_care"}
    for text, shown in (("Yes", visit), ("Where do I park?", visit), ("Change or cancel", None), ("never mind", visit), ("No, that's all", visit)):
        caller.say(text)
        assert caller.last["visit"] == shown, text


def test_a_moved_visit_shows_its_new_time_and_a_cancelled_one_disappears(caller):
    caller.say("Change or cancel", MAYA, "Move it", "Tue 10:00", "Yes")
    assert caller.last["visit"]["start"] == "2027-01-05T10:00"
    caller.say("Change or cancel", "Cancel it", "Yes")
    assert (caller.state["step"], caller.last["visit"]) == ("anything_else", None)


def test_cancelling_another_visit_keeps_the_new_one_on_show(caller):
    caller.say(*BOOKING, "Tue 10:00", "Yes", "Change or cancel", "Mon 4 Jan, 3:00 PM", "Cancel it", "Yes")
    assert caller.last["visit"]["start"] == "2027-01-05T10:00"


@pytest.mark.parametrize("slot_id", ["abc", "-1", "9" * 30])
def test_bad_slot_ids_are_refused(caller, slot_id):
    assert caller.post("Tue", slot_id).status_code == 422


def test_starting_over_and_separate_calls_share_nothing(caller):
    caller.say(*BOOKING)
    assert Caller().state["identity"] == "not_verified"
    again = client.post("/chat/reset", json={"call_id": caller.id}).json()
    assert (again["state"]["identity"], again["diary"]) == ("not_verified", None)


@pytest.mark.parametrize("turns", [
    [*BOOKING, "Tue 10:00", "Yes", "Change or cancel", "Tue", "Cancel it", "yes", "no"],
    ["Book a visit", MAYA, "Orthopedics", "Knee"],
    ["Change or cancel", MAYA, "Move it", "Tue 10:00", "Yes", "no"],
    ["Change or cancel", MAYA, "Cancel it", "Yes", "Change or cancel", "no"],
    ["Where do I park?", "no"],
    ["Talk to a person"],
])
def test_every_path_and_step_is_on_the_progress_line(caller, turns):
    script = (UI_DIR / "talk.js").read_text(encoding="utf-8")
    for text in turns:
        caller.say(text)
        assert f"  {caller.state['path']}: [" in script
        assert caller.state["step"] == "ended" or f"{caller.state['step']}: \"" in script


def test_the_page_follows_a_cancelled_visit(caller):
    caller.say("Change or cancel", MAYA)
    assert (caller.state["path"], caller.state["step"], caller.replies) == ("change_cancel", "change_visit", ["Move it", "Cancel it"])
    assert caller.times("mine") == ["2027-01-04T15:00"]
    caller.say("Cancel it")
    assert (caller.state["step"], caller.replies) == ("confirm", ["Yes", "No"])
    assert caller.say("Yes") == "Your visit is cancelled."
    assert caller.note == "Anything else I can help with?"
    assert "2027-01-04T15:00" not in [block["start"] for block in caller.last["diary"]["blocks"]]


def test_the_page_follows_a_moved_visit(caller):
    caller.say("Change or cancel", MAYA, "Move it", "Tue 10:00")
    assert (caller.times("mine"), caller.times("held")) == (["2027-01-04T15:00"], ["2027-01-05T10:00"])
    caller.say("Yes")
    assert caller.note == "Your visit is moved. Anything else I can help with?"
    assert (caller.times("mine"), caller.times("held")) == (["2027-01-05T10:00"], [])


def test_the_page_offers_each_visit_as_a_button(caller):
    caller.say(*BOOKING, "Tue 10:00", "Yes", "Change or cancel")
    assert caller.state["step"] == "find_visit"
    assert caller.replies == ["Mon 4 Jan, 3:00 PM", "Tue 5 Jan, 10:00 AM"]
    second = caller.last["quick_replies"][1]
    assert caller.say(second["label"], slot_id=second["slot_id"]) == "You have Tue 5 Jan at 10:00 AM. Move it or cancel it?"


# The home page's choices (A-2). None of them may use the model.

@pytest.mark.parametrize("choice, path, step", [
    ("Book a visit", "new_appointment", "identity"),
    ("Change or cancel", "change_cancel", "identity"),
    ("Ask a question", "none", "need"),
    ("Talk to a person", "human", "staff"),
])
def test_each_home_choice_opens_on_its_step(caller, no_model, choice, path, step):
    caller.say(choice)
    assert (caller.state["path"], caller.state["step"]) == (path, step)


def test_a_question_is_asked_for_then_answered(caller, no_model, monkeypatch):
    monkeypatch.setattr(faq, "search_faq", lambda question: f"Answer to: {question}")
    assert caller.say("Ask a question") == "What would you like to know?"
    choices = caller.replies
    assert choices == [
        "Where do I park?", "When are you open?", "What should I bring?", "Do you take my insurance?", "Talk to a person",
    ]
    for question in choices[:-1]:
        assert caller.say(question) == f"Answer to: {question}"
        assert "Anything else I can help with?" in caller.note
        caller.say("Ask a question")
    assert caller.say("I have crushing chest pain") and caller.state["emergency"]
