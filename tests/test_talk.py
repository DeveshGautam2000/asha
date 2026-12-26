"""The Talk screen's API, running the real agent against the test mock Epic."""

import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from agent import tools
from agent.llm import LLMError
from agent.nodes import booking, changing, faq, intent
from api import calls
from api.main import UI_DIR, app
from api.screens import CANT_READ, LOST, NOT_CAUGHT
from mock_epic.models import Appointment, Slot
from mock_epic.seed import seed
from tests.conftest import without_chance

client = TestClient(app)
TODAY = date(2027, 1, 4)
MAYA = "Maya Fernandes, 14 March 1988"
LISA = "Lisa Martinez, 28 January 1982"  # has no visits
TUESDAY = "Tuesday 5 January at 10:00 AM"
CLINIC = ["Book a visit", MAYA]
TIMES = [*CLINIC, "Primary care"]
CONFIRM = [*TIMES, TUESDAY]
BOOKED = [*CONFIRM, "Yes, book it"]


class Caller:
    """Uses the screen as a patient would: by its buttons where it can, or by typing."""

    def __init__(self, **body):
        self.last = self.post(**body)

    def post(self, path="/api/talk", **body):
        response = client.post(path, json=body)
        assert response.status_code == 200, response.text
        return response.json()

    def __getattr__(self, name):  # caller.step, caller.line, and so on
        return self.last[name]

    @property
    def buttons(self):
        times = {f"{day['label']} at {slot['label']}": slot["id"] for day in self.days for slot in day["slots"]}
        return {**times, **{choice["label"]: choice["id"] for choice in self.choices}}

    def send(self, path="/api/talk", **body):
        self.last = self.post(path, call_id=self.call_id, turn=self.turn, **body)
        return self.step

    def do(self, *turns):
        for text in turns:
            self.send(**({"choice": self.buttons[text]} if text in self.buttons else {"text": text}))
        return self.step

    def type(self, *turns):
        for text in turns:
            self.send(text=text)
        return self.step

    def back(self):
        return self.send("/api/talk/back")

    @property
    def state(self):
        return calls.find(self.call_id).state


@pytest.fixture
def caller(epic):
    return Caller()


@pytest.fixture
def no_model(monkeypatch):
    def busy(*args):
        raise LLMError("busy")

    for module in (intent, booking, changing):
        monkeypatch.setattr(module, "ask_json", busy)


def visits(engine, patient=1):
    with Session(engine) as session:
        query = select(Appointment).join(Slot).where(
            Appointment.patient_id == patient, Appointment.status == "booked", Slot.start >= TODAY,
        )
        return sorted(visit.slot.start.isoformat(timespec="minutes") for visit in session.exec(query))


def take(engine, *slot_ids):
    """Someone else books these times."""
    with Session(engine) as session:
        for slot_id in slot_ids:
            session.get(Slot, slot_id).status = "busy"
        session.commit()


# Four short steps (AC1, AC4)

def test_a_booking_follows_the_design(caller, engine, no_model):
    assert (caller.step, caller.line, caller.step_number) == ("need", "Hello, I'm Asha. What do you need today?", None)
    assert list(caller.buttons) == ["Book a visit", "Change or cancel a visit", "Ask a question"]
    assert (caller.can_go_back, caller.can_type) == (False, True)

    assert caller.do("Book a visit") == "id"
    assert (caller.step_number, caller.line, caller.can_type) == (1, "First, who is the visit for?", False)
    assert caller.do(MAYA) == "clinic"
    assert (caller.step_number, caller.line) == (2, "Which clinic do you need?")
    assert caller.do("Primary care") == "time"
    assert (caller.step_number, caller.line) == (3, "Which time suits you?")
    assert caller.help == "Dr. Lena Ortiz has these times open. Each visit is one hour."
    assert [(day["label"], [slot["label"] for slot in day["slots"]]) for day in caller.days] == [
        ("Tuesday 5 January", ["10:00 AM", "2:30 PM"]), ("Thursday 7 January", ["9:00 AM"]),
    ]
    assert [choice["label"] for choice in caller.choices] == ["See later times", "None of these work"]
    assert caller.do(TUESDAY) == "confirm"
    assert (caller.step_number, caller.line) == (4, f"{TUESDAY}. Shall I book it?")
    assert caller.help == "Dr. Lena Ortiz, primary care. Nothing is booked until you say yes."

    assert visits(engine) == ["2027-01-04T15:00"]
    assert caller.do("Yes, book it") == "done"
    assert visits(engine) == ["2027-01-04T15:00", "2027-01-05T10:00"]
    assert (caller.step_number, caller.line, caller.help) == (None, f"See you {TUESDAY}", "With Dr. Lena Ortiz.")
    assert (caller.done, caller.can_go_back) == ("You're booked", False)
    assert caller.do("I need something else") == "need"
    assert (caller.line, caller.ended) == ("What else do you need?", False)


def test_orthopedics_also_asks_where_the_problem_is(caller, no_model):
    assert caller.do(*CLINIC, "Orthopedics") == "clinic"
    assert (caller.step_number, caller.line) == (2, "Where is the problem?")
    assert caller.do("Knee") == "time"
    assert caller.help.startswith("Dr. Samuel Hale")


def test_the_page_names_the_steps_as_the_server_counts_them():
    script = (UI_DIR / "talk.js").read_text(encoding="utf-8")
    assert '["", "who you are", "which clinic", "pick a time", "check and book"]' in script


# Who the visit is for (AC2)

@pytest.mark.parametrize("entry, error", [
    ("Maya, 14 March 1988", "Please enter your first and last name."),
    ("Maya Fernandes, soon", "Please enter your date of birth, for example 14 March 1988."),
    ("Maya, soon", "Please enter your full name and your date of birth."),
    ("Maya Fernandes, 15 March 1988", "I couldn't find a match. Please check your name and date of birth."),
])
def test_an_unusable_entry_is_explained_once_then_staff_help(caller, no_model, entry, error):
    caller.do("Book a visit")
    assert caller.do(entry) == "id"
    assert (caller.error, caller.line) == (error, "First, who is the visit for?")
    assert caller.do(entry) == "staff"
    assert "I couldn't confirm who you are" in caller.help
    assert (caller.ended, caller.can_go_back) == (True, False)


def test_a_second_entry_can_be_right(caller):
    assert caller.do("Book a visit", "Maya", MAYA) == "clinic"
    assert caller.error is None


@pytest.mark.parametrize("retry", [["Book a visit"], ["Change or cancel a visit"]])
def test_going_back_gives_no_extra_tries_at_an_identity(caller, retry):
    caller.do("Book a visit", "Maya Fernandes, 15 March 1988")
    assert caller.back() == "need"
    caller.do(*retry)
    assert caller.do("Maya Fernandes, 16 March 1988") == "staff"


# Open times (AC3, AC7)

def test_later_times_then_the_other_doctor_then_staff(caller, no_model):
    caller.do(*TIMES, "See later times")
    assert [day["label"] for day in caller.days] == ["Tuesday 12 January", "Thursday 14 January"]
    assert caller.has_later and "See another doctor's times" in caller.buttons
    caller.do("See another doctor's times")
    assert caller.help.startswith("Dr. Priya Raman has these times open.")
    assert [day["label"] for day in caller.days] == ["Tuesday 5 January", "Wednesday 6 January"]
    caller.do("See later times")
    assert (caller.has_later, [choice["label"] for choice in caller.choices]) == (False, ["None of these work"])
    assert caller.do("None of these work") == "staff"
    assert caller.state.handoff_reason == "no_suitable_time"


def test_taken_times_are_never_sent(caller, engine):
    take(engine, next(slot.id for slot in search(engine, "2027-01-05T14:30")))
    caller.do(*TIMES)
    assert list(caller.buttons)[:2] == [TUESDAY, "Thursday 7 January at 9:00 AM"]


def search(engine, start):
    with Session(engine) as session:
        return [slot for slot in session.exec(select(Slot)) if slot.start.isoformat(timespec="minutes") == start and slot.practitioner_id == 1]


def test_a_time_just_taken_is_explained_and_the_others_shown(caller, engine):
    caller.do(*CONFIRM)
    take(engine, caller.state.chosen_slot.id)
    assert caller.do("Yes, book it") == "time"
    assert caller.error == "Sorry, someone just took that time."
    assert list(caller.buttons)[:2] == ["Tuesday 5 January at 2:30 PM", "Thursday 7 January at 9:00 AM"]
    assert visits(engine) == ["2027-01-04T15:00"]


def test_when_a_doctors_last_time_goes_the_other_doctor_is_offered(caller, engine):
    caller.do(*CONFIRM)
    with Session(engine) as session:
        ids = [slot.id for slot in session.exec(select(Slot)) if slot.practitioner_id == 1 and slot.status == "free"]
    take(engine, *ids)
    assert caller.do("Yes, book it") == "time"
    assert (caller.error, caller.help.split(" has")[0]) == ("Sorry, someone just took that time.", "Dr. Priya Raman")


# Back (AC5)

def test_back_goes_through_every_step_and_keeps_earlier_answers(caller, engine, no_model):
    caller.do(*CONFIRM)
    steps = []
    while caller.can_go_back:
        steps.append(caller.back())
    assert steps == ["time", "clinic", "id", "need"]
    assert caller.do("Book a visit", MAYA, "Orthopedics", "Knee") == "time"
    assert caller.back() == "clinic" and caller.line == "Where is the problem?"
    assert caller.back() == "clinic" and caller.line == "Which clinic do you need?"
    assert caller.do("Primary care", TUESDAY, "Yes, book it") == "done"  # still knows who they are
    assert visits(engine) == ["2027-01-04T15:00", "2027-01-05T10:00"]


def test_back_from_later_times_shows_the_first_ones(caller):
    caller.do(*TIMES)
    first = caller.days
    caller.do("See later times")
    assert caller.back() == "time"
    assert caller.days == first


def test_back_forgets_what_was_wrong_with_the_last_answer(caller):
    caller.do(*TIMES, "Friday")
    assert caller.error
    caller.do("See later times")
    assert (caller.back(), caller.error) == ("time", None)
    caller.do("Friday")
    assert caller.error == "Sorry, that time isn't open."


def test_asking_the_same_thing_again_is_not_a_step(caller):
    caller.do("Book a visit", "Maya")
    assert caller.back() == "need"


def test_back_cannot_undo_a_booking_or_leave_a_finished_call(caller, engine):
    caller.do(*BOOKED)
    assert (caller.can_go_back, caller.back()) == (False, "done")
    assert len(visits(engine)) == 2
    caller.do("I need something else", "Talk to a person")
    assert (caller.can_go_back, caller.back()) == (False, "staff")


def test_everything_said_is_kept_when_going_back(caller):
    caller.do(*TIMES)
    before = [message.text for message in caller.state.messages]
    caller.back()
    after = [message.text for message in caller.state.messages]
    assert after[: len(before)] == before and after[len(before)] == "Back"


GO_BACK = "This isn't an emergency, go back"

# Buttons and typing (AC6)

STEPS = [
    [], ["Ask a question"], ["Ask a question", "Where do I park?"], ["Book a visit"], CLINIC, [*CLINIC, "Orthopedics"],
    TIMES, [*TIMES, "See later times"], CONFIRM, BOOKED, [*BOOKED, "I need something else"],
    [*BOOKED, "I need something else", "Change or cancel a visit"], ["Change or cancel a visit", MAYA],
    ["Change or cancel a visit", MAYA, "Move it"], ["Change or cancel a visit", MAYA, "Move it", TUESDAY],
    ["Change or cancel a visit", MAYA, "Cancel it"], ["Change or cancel a visit", MAYA, "Cancel it", "Yes, cancel it"],
    ["Change or cancel a visit", LISA],
]


@pytest.fixture
def fresh_clinic(epic, client_for, monkeypatch):
    """Return a function that gives the agent a clinic nobody has changed."""
    def make():
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        seed(engine, TODAY)
        connection = client_for(engine)
        monkeypatch.setattr("agent.tools.get_client", lambda: connection)

    return make


@pytest.mark.parametrize("before", STEPS)
def test_every_button_can_also_be_typed_without_the_model(fresh_clinic, no_model, monkeypatch, before):
    monkeypatch.setattr(faq, "search_faq", lambda question: f"Answer to: {question}")

    def reach():
        fresh_clinic()
        caller = Caller()
        caller.do(*before)
        return caller

    start = reach()
    for label, choice in {**start.buttons, "Talk to a person": "person"}.items():
        pressed = reach()
        pressed.send(choice=choice)
        typed = reach()
        typed.type(label)
        assert pressed.error is None, label
        assert pressed.turn > start.turn, label
        assert {**pressed.last, "call_id": None} == {**typed.last, "call_id": None}, label


def test_patients_can_type_the_whole_booking(caller, engine):
    caller.type("Book a visit", MAYA, "primary care please", "Tuesday at 10", "yes")
    assert (caller.step, len(visits(engine))) == ("done", 2)


@pytest.mark.parametrize("before, text, error", [
    (TIMES, "Friday", "Sorry, that time isn't open."),
    (TIMES, "Tuesday", "More than one time fits. Please pick one."),
    (CONFIRM, "purple", NOT_CAUGHT),
])
def test_an_answer_that_does_not_fit_is_explained(caller, before, text, error):
    caller.do(*before)
    step = caller.step
    assert (caller.type(text), caller.error) == (step, error)


def test_an_unclear_need_is_asked_again(caller, monkeypatch):
    monkeypatch.setattr(intent, "ask_json", lambda messages, answer: answer(emergency=False, requests=[]))
    assert (caller.type("purple"), caller.error, caller.can_go_back) == ("need", NOT_CAUGHT, False)
    caller.do("Ask a question")
    assert caller.error is None


# Questions, changes and staff keep working

def test_a_question_is_answered(caller, no_model):
    assert caller.do("Ask a question") == "ask"
    assert list(caller.buttons) == ["Where do I park?", "When are you open?", "What should I bring?", "Do you take my insurance?"]
    assert caller.do("Where do I park?") == "answer"
    assert caller.line == "Parking is free in the garage next to the main entrance."
    assert caller.help == "Did that answer your question?"
    assert caller.do("Yes, thanks") == "need"
    assert caller.do("Ask a question", "Where do I park?", "No, talk to a person") == "staff"


def test_an_answer_is_not_lost_when_a_booking_follows(caller, monkeypatch):
    requests = [{"intent": "faq", "text": "where do I park"}, {"intent": "new_appointment", "text": "book a visit"}]
    monkeypatch.setattr(intent, "ask_json", lambda messages, answer: answer.model_validate({"emergency": False, "requests": requests}))
    assert caller.type("where do I park, and I need a check-up") == "id"
    assert caller.help.startswith("Parking is free")


def test_a_booking_comes_before_the_answer_to_a_waiting_question(caller, monkeypatch):
    requests = [{"intent": "new_appointment", "text": "book a visit"}, {"intent": "faq", "text": "where do I park"}]
    monkeypatch.setattr(intent, "ask_json", lambda messages, answer: answer.model_validate({"emergency": False, "requests": requests}))
    caller.type("I need a check-up, and where do I park")
    assert caller.do(MAYA, "Primary care", TUESDAY, "Yes, book it") == "done"
    assert caller.help.startswith("With Dr. Lena Ortiz. Parking is free")


def test_moving_a_visit(caller, engine, no_model):
    assert caller.do("Change or cancel a visit", MAYA) == "manage"
    assert (caller.line, caller.help) == ("Is this the visit you want to change?", "Monday 4 January at 3:00 PM with Dr. Lena Ortiz.")
    assert caller.do("Move it", TUESDAY) == "confirm"
    assert caller.line == f"{TUESDAY}. Move your visit here?"
    assert "Nothing is moved until you say yes." in caller.help
    assert (caller.do("Yes, move it"), caller.done) == ("done", "Your visit is moved")
    assert visits(engine) == ["2027-01-05T10:00"]


def test_cancelling_a_visit(caller, engine, no_model):
    assert caller.do("Change or cancel a visit", MAYA, "Cancel it") == "cancel"
    assert caller.line == "Cancel your visit on Monday 4 January at 3:00 PM?"
    assert visits(engine) == ["2027-01-04T15:00"]
    assert (caller.do("Yes, cancel it"), caller.done, visits(engine)) == ("gone", "Cancelled", [])
    assert caller.do("That's all, thanks") == "need"
    assert (caller.line, caller.ended, caller.choices) == ("Thanks for calling. Take care.", True, [])


def test_keeping_a_visit(caller, engine):
    assert caller.do("Change or cancel a visit", MAYA, "Keep it as it is") == "need"
    assert caller.help == "Okay, your visit stays as it is."
    assert visits(engine) == ["2027-01-04T15:00"]


def test_choosing_between_visits(caller):
    caller.do(*BOOKED, "I need something else", "Change or cancel a visit")
    assert (caller.step, caller.line) == ("manage", "Which visit do you want to change?")
    assert list(caller.buttons) == ["Monday 4 January at 3:00 PM", TUESDAY]
    caller.do(TUESDAY)
    assert caller.help == f"{TUESDAY} with Dr. Lena Ortiz."


def test_no_visits_offers_a_booking_without_asking_who_again(caller, no_model):
    assert caller.do("Change or cancel a visit", LISA) == "manage"
    assert caller.line == "You have no upcoming visits"
    assert caller.do("Book a visit") == "clinic"


def test_staff_messages(caller):
    caller.send(choice="person")
    assert caller.line == "I'm connecting you to the front desk"
    assert caller.help == "Please stay here. They will see what you've told me and check who you are."
    other = Caller()
    other.do(*CLINIC, "Something else")
    assert other.line == "I'm connecting you to the specialist referrals team"


@pytest.mark.parametrize("before", [[], ["Book a visit"], TIMES, CONFIRM, BOOKED, ["Ask a question"]])
def test_an_emergency_stops_the_call_at_any_step(caller, no_model, before):
    caller.do(*before)
    assert caller.type("Actually, I have chest pain") == "sos"
    assert caller.line == "Call your local emergency number now"
    assert (caller.ended, caller.can_type, list(caller.buttons), caller.days) == (True, False, [GO_BACK], [])


# When something goes wrong

def test_an_outage_goes_to_staff(caller, monkeypatch):
    caller.do("Book a visit")

    def fail():
        raise tools.EHRError("GET /Patient: 503", 503)

    monkeypatch.setattr(tools, "get_client", fail)
    assert caller.do(MAYA) == "staff"
    assert "our booking system isn't answering" in caller.help


@pytest.mark.parametrize("before, text", [([], "I need a check-up"), (TIMES, "whichever has less traffic")])
def test_a_message_no_model_can_read_leaves_the_step_as_it_was(caller, no_model, before, text):
    caller.do(*before)
    shown = caller.last
    caller.type(text)
    assert caller.last == {**shown, "error": CANT_READ}


def test_an_answer_sent_twice_counts_once(caller, engine):
    caller.do(*CONFIRM)
    yes = {"call_id": caller.call_id, "turn": caller.turn, "choice": "yes"}
    first, second = caller.post(**yes), caller.post(**yes)
    assert first == second and first["step"] == "done"
    assert len(visits(engine)) == 2


def test_a_choice_that_is_not_on_offer_changes_nothing(caller):
    shown = caller.last
    for choice in ("yes", "slot-1", "nonsense"):
        caller.send(choice=choice)
        assert caller.last == shown


def test_a_forgotten_call_starts_again(epic):
    for path, body in (("/api/talk", {"text": "yes"}), ("/api/talk/back", {})):
        reply = client.post(path, json={"call_id": "c_gone", **body}).json()
        assert (reply["step"], reply["error"]) == ("need", LOST)
        assert reply["call_id"] != "c_gone"


def test_calls_share_nothing(caller):
    caller.do(*TIMES)
    assert (Caller().step, caller.step) == ("need", "time")


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "a" * 1001}, {"choice": ""}, {"call_id": ""}])
def test_unusable_requests_are_refused(body):
    assert client.post("/api/talk", json=body).status_code == 422


def test_only_the_panel_says_who_the_patient_is(caller):
    for text in BOOKED:
        caller.do(text)
        assert "1988" not in without_chance(str(caller.last))
        assert "Fernandes" not in str({**caller.last, "visit": None})


# Help at any time (A-5)

PAIN = "Actually, I have chest pain"
ALERT = f'Possible emergency, told to call the local emergency number: "{PAIN}"'


@pytest.mark.parametrize("before", STEPS)
def test_going_back_from_an_emergency_returns_to_the_same_step(caller, no_model, monkeypatch, before):
    monkeypatch.setattr(faq, "search_faq", lambda question: f"Answer to: {question}")
    caller.do(*before)
    kept = ("step", "line", "days", "choices", "visit", "can_go_back", "can_type", "ended")
    shown = {key: caller.last[key] for key in kept}
    caller.type(PAIN)
    assert caller.can_go_back is False  # only by saying it isn't an emergency
    caller.do(GO_BACK)
    assert {key: caller.last[key] for key in kept} == shown
    assert caller.error is None


def test_the_front_desk_keeps_the_alert_after_going_back(caller, engine, no_model):
    caller.do(*TIMES, PAIN)
    [alert] = caller.state.alerts
    assert alert.team == "the front desk" and ALERT in alert.summary and "record 1" in alert.summary
    caller.do(GO_BACK)
    caller.back()
    caller.back()  # to before the emergency
    caller.do(MAYA, "Primary care", TUESDAY, "Yes, book it")
    assert caller.state.alerts == [alert]
    assert visits(engine) == ["2027-01-04T15:00", "2027-01-05T10:00"]
    caller.send(choice="person")
    assert f'Earlier in this call: possible emergency: "{PAIN}", the front desk was alerted.' in caller.state.handoff_summary


def test_a_second_emergency_stops_the_call_again(caller):
    caller.do(*CLINIC, PAIN, GO_BACK)
    assert caller.type("I can't breathe") == "sos"
    assert [alert.said for alert in caller.state.alerts] == [PAIN, "I can't breathe"]


@pytest.mark.parametrize("before", STEPS)
def test_a_person_can_be_asked_for_at_every_step_and_from_the_red_screen(caller, no_model, monkeypatch, before):
    monkeypatch.setattr(faq, "search_faq", lambda question: f"Answer to: {question}")
    caller.do(*before)
    caller.type(PAIN)
    assert caller.send(choice="person") == "staff"
    assert caller.state.handoff_reason == "human_requested"
    assert len(caller.state.alerts) == 1 and PAIN in caller.state.handoff_summary


def test_an_emergency_after_a_handoff_can_go_back_to_it(caller):
    caller.do("Talk to a person")
    assert caller.type(PAIN) == "sos"
    assert caller.do(GO_BACK) == "staff"
    assert len(caller.state.alerts) == 1


def test_only_going_back_or_a_person_leave_the_red_screen(caller):
    caller.do(*TIMES, PAIN)
    shown = caller.last
    for choice in ("later", "yes", "change-who", "book"):
        caller.send(choice=choice)
        assert caller.last == shown
    caller.back()
    assert caller.last == shown


def test_saying_it_is_not_an_emergency_twice_counts_once(caller):
    caller.do(*TIMES, PAIN)
    turn = caller.turn
    caller.do(GO_BACK)
    again = caller.post(call_id=caller.call_id, turn=turn, choice="not-emergency")
    assert again == caller.last


def test_going_back_from_an_emergency_gives_no_extra_identity_tries(caller):
    caller.do("Book a visit", "Maya Fernandes, 1 May 1990", PAIN, GO_BACK)
    assert caller.do("Maya Fernandes, 2 May 1990") == "staff"


def test_the_alert_is_never_logged(caller, capsys):
    caller.do(*TIMES, PAIN, GO_BACK)
    logged = capsys.readouterr().out
    assert '"handoff_reason": "emergency"' in logged
    assert "chest" not in logged and "Fernandes" not in logged


# Your visit so far (A-4)

def panel(caller):
    visit = caller.last["visit"]
    return visit["who"], visit["clinic"], visit["doctor"], visit["when"], visit["can_change"]


def test_the_panel_fills_in_as_the_patient_answers(caller, no_model):
    maya, ortiz = "Maya Fernandes", "Dr. Lena Ortiz"
    expected = [
        ("Book a visit", (None, None, None, None, [])),
        (MAYA, (maya, None, None, None, ["who"])),
        ("Primary care", (maya, "Primary care", ortiz, None, ["who", "clinic"])),
        (TUESDAY, (maya, "Primary care", ortiz, TUESDAY, ["who", "clinic", "when"])),
        ("Yes, book it", (maya, "Primary care", ortiz, TUESDAY, [])),
        ("I need something else", (maya, None, None, None, [])),
    ]
    assert panel(caller) == (None, None, None, None, [])
    for text, shown in expected:
        caller.do(text)
        assert panel(caller) == shown, text


def test_the_panel_shows_the_visit_being_changed(caller, no_model):
    monday = "Monday 4 January at 3:00 PM"
    caller.do("Change or cancel a visit", MAYA)
    assert panel(caller) == ("Maya Fernandes", "Primary care", "Dr. Lena Ortiz", monday, [])
    caller.do("Move it")
    assert panel(caller)[3:] == (None, ["who"])  # the clinic can't change when moving
    caller.do(TUESDAY)
    assert panel(caller)[3:] == (TUESDAY, ["who", "when"])


@pytest.mark.parametrize("ending", ["I have chest pain", "Talk to a person"])
def test_the_panel_stays_when_staff_take_over(caller, ending):
    caller.do(*TIMES)
    caller.type(ending)
    assert panel(caller) == ("Maya Fernandes", "Primary care", "Dr. Lena Ortiz", None, [])


def test_changing_the_time(caller, engine, no_model):
    caller.do(*CONFIRM)
    assert caller.send(choice="change-when") == "time"
    assert (caller.visit["when"], caller.visit["clinic"]) == (None, "Primary care")
    caller.do("Thursday 7 January at 9:00 AM", "Yes, book it")
    assert visits(engine) == ["2027-01-04T15:00", "2027-01-07T09:00"]


def test_changing_the_clinic_clears_the_time(caller, engine, no_model):
    caller.do(*CONFIRM)
    assert caller.send(choice="change-clinic") == "clinic"
    assert panel(caller) == ("Maya Fernandes", None, None, None, ["who"])
    assert caller.state.chosen_slot is None
    assert caller.back() == "confirm"  # changed their mind
    assert caller.visit["when"] == TUESDAY
    caller.send(choice="change-clinic")
    caller.do("Orthopedics", "Knee")
    assert caller.visit["doctor"] == "Dr. Samuel Hale"
    assert visits(engine) == ["2027-01-04T15:00"]


def test_changing_who_checks_the_new_person(caller, engine, no_model):
    caller.do(*CONFIRM)
    assert caller.send(choice="change-who") == "id"
    assert panel(caller) == (None, None, None, None, [])
    assert caller.state.verified_patient_id is None
    assert caller.do(LISA) == "clinic"
    assert caller.visit["who"] == "Lisa Martinez"
    caller.do("Primary care", TUESDAY, "Yes, book it")
    lisa = caller.state.verified_patient_id
    assert (visits(engine), visits(engine, lisa)) == (["2027-01-04T15:00"], ["2027-01-05T10:00"])


def test_nobody_can_go_back_into_someone_elses_visit(caller):
    caller.do(*CONFIRM)
    caller.send(choice="change-who")
    caller.do(LISA)
    seen = []
    while caller.can_go_back:
        caller.back()
        seen.append(caller.visit["who"])
    assert "Maya Fernandes" not in seen


def test_staff_see_nothing_of_the_last_persons_visit_in_the_panel(caller):
    caller.do(*CONFIRM)
    caller.send(choice="change-who")
    assert caller.send(choice="person") == "staff"
    assert panel(caller) == (None, None, None, None, [])


def test_the_name_in_the_panel_never_reaches_the_model_or_the_logs(caller, monkeypatch, capsys):
    sent = []

    def ask(messages, answer):
        sent.append(messages)
        raise booking.LLMError("off")

    monkeypatch.setattr(booking, "ask_json", ask)
    caller.do(*CLINIC)
    capsys.readouterr()
    caller.type("something with my skin")
    assert caller.visit["who"] == "Maya Fernandes"
    assert sent and "Fernandes" not in str(sent)
    logged = capsys.readouterr().out
    assert '"turn' in logged and "Fernandes" not in logged


def test_changing_who_gives_no_extra_tries(caller):
    caller.do("Book a visit", "Maya Fernandes, 1 May 1990", MAYA)
    caller.send(choice="change-who")
    assert caller.do("Lisa Martinez, 1 May 1990") == "staff"


def test_changing_who_keeps_earlier_work_with_its_owner(caller):
    caller.do(*BOOKED, "I need something else", "Book a visit")
    caller.send(choice="change-who")
    caller.do(LISA)
    caller.send(choice="person")
    assert "booked Tue 5 Jan at 10:00 AM with Dr. Lena Ortiz (for record 1)" in caller.state.handoff_summary


@pytest.mark.parametrize("before, choice", [
    ([], "change-who"), (CLINIC, "change-clinic"), (TIMES, "change-when"), (BOOKED, "change-when"),
    (CONFIRM, "change-doctor"), (["Talk to a person"], "change-who"),
])
def test_what_cannot_be_changed_stays_as_it_is(caller, before, choice):
    caller.do(*before)
    shown = caller.last
    caller.send(choice=choice)
    assert caller.last == shown


def test_what_was_said_never_shows_the_identity_answers(caller, no_model):
    caller.do("Book a visit", "Maya, 14 March 1988", MAYA, "Primary care", TUESDAY)
    caller.send(choice="change-who")
    caller.back()
    assert [line["text"] for line in caller.said if line["who"] == "You"] == [
        "Book a visit", "Name and date of birth given", "Name and date of birth given", "Primary care", TUESDAY,
        "Change who the visit is for", "Back",
    ]
    assert caller.said[0] == {"who": "Asha", "text": "Hi, I'm Asha, the clinic's automated assistant. How can I help today?"}
    assert "Maya" not in str(caller.said) and "1988" not in str(caller.said)


@pytest.mark.parametrize("text", ["Talk to a person", "I have chest pain"])
def test_other_words_at_the_identity_step_are_shown(caller, text):
    caller.do("Book a visit")
    caller.type(text)
    assert {"who": "You", "text": text} in caller.said


# The home page's choices (A-2)

@pytest.mark.parametrize("need, step", [
    ("book", "id"), ("change", "id"), ("question", "ask"), ("person", "staff"), ("nonsense", "need"),
])
def test_each_home_choice_opens_on_its_step(epic, no_model, need, step):
    caller = Caller(choice=need)
    assert caller.step == step
    assert caller.can_go_back == (step in ("id", "ask"))


def test_the_old_chat_address_is_gone():
    assert client.post("/chat", json={"call_id": "abc", "text": "hi"}).status_code in (404, 405)
    assert not re.search(r"/chat\b", (UI_DIR / "talk.js").read_text(encoding="utf-8"))


# Change or cancel (A-6)

CHANGE = "Change or cancel a visit"


def cancel_in_another_tab(*pick):
    Caller().do(CHANGE, MAYA, *pick, "Cancel it", "Yes, cancel it")


def test_a_visit_can_move_to_the_other_doctor(caller, engine, no_model):
    caller.do(CHANGE, MAYA, "Move it", "See later times", "See another doctor's times", "Tuesday 5 January at 9:30 AM")
    assert (caller.line, caller.help) == (
        "Tuesday 5 January at 9:30 AM. Move your visit here?",
        "Dr. Priya Raman, primary care. Nothing is moved until you say yes.",
    )
    assert visits(engine) == ["2027-01-04T15:00"]
    caller.do("Yes, move it")
    assert (caller.done, caller.help, visits(engine)) == ("Your visit is moved", "With Dr. Priya Raman.", ["2027-01-05T09:30"])


def test_moving_a_visit_that_was_cancelled_meanwhile(caller, engine, no_model):
    caller.do(CHANGE, MAYA, "Move it", TUESDAY)
    cancel_in_another_tab()
    assert caller.do("Yes, move it") == "manage"
    assert (caller.line, caller.help) == (
        "You have no upcoming visits", "The visit you picked was already cancelled. Would you like to book one?",
    )
    assert (caller.ended, visits(engine)) == (False, [])
    assert caller.do("Book a visit", "Primary care", TUESDAY, "Yes, book it") == "done"
    assert visits(engine) == ["2027-01-05T10:00"]


def test_the_visits_left_are_offered_when_one_was_cancelled_meanwhile(caller, engine, no_model):
    caller.do(*BOOKED, "I need something else", CHANGE, TUESDAY, "Move it", "Thursday 7 January at 9:00 AM")
    cancel_in_another_tab(TUESDAY)
    assert caller.do("Yes, move it") == "manage"
    assert caller.help == "The visit you picked was already cancelled. Monday 4 January at 3:00 PM with Dr. Lena Ortiz."
    assert list(caller.buttons) == ["Move it", "Cancel it", "Keep it as it is"]
    assert visits(engine) == ["2027-01-04T15:00"]


def test_cancelling_a_visit_that_was_cancelled_meanwhile(caller, engine, no_model):
    caller.do(CHANGE, MAYA, "Cancel it")
    cancel_in_another_tab()
    assert (caller.do("Yes, cancel it"), visits(engine)) == ("gone", [])


@pytest.mark.parametrize("turns", [
    ["Keep it as it is"], ["Cancel it", "No, keep it"], ["Move it", TUESDAY, "Choose another time"], ["Move it", "None of these work"],
])
def test_nothing_changes_without_a_yes(caller, engine, no_model, turns):
    caller.do(CHANGE, MAYA, *turns)
    assert visits(engine) == ["2027-01-04T15:00"]
