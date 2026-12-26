"""The Front desk (A-9)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from agent.llm import LLMError
from agent.nodes import booking, intent
from api import calls, desk, sessions, staff
from api import store as own
from api.main import UI_DIR, app
from tests.conftest import STAFF, without_chance

MAYA = "Maya Fernandes, 14 March 1988"
CHEST_PAIN = "Actually, I have chest pain"


@pytest.fixture(autouse=True)
def start_clean(monkeypatch):
    calls.calls.clear()
    sessions.sessions.clear()

    def busy(*args):
        raise LLMError("busy")

    for module in (intent, booking):
        monkeypatch.setattr(module, "ask_json", busy)
    yield
    calls.calls.clear()


@pytest.fixture
def clock(monkeypatch):
    """Call it to let some seconds pass."""
    time = [desk.now()]
    monkeypatch.setattr(desk, "now", lambda: time[0])

    def wait(seconds):
        time[0] += timedelta(seconds=seconds)

    return wait


@pytest.fixture
def nadia(epic, staff_store, clock):
    return sign_in(STAFF)


@pytest.fixture
def omar(nadia, staff_store):
    with Session(staff_store) as session:
        email = "omar@clinic.example"
        password_hash = own.hash_password("another password")
        session.add(own.Staff(name="Omar Haddad", email=email, password_hash=password_hash, role="front desk"))
        session.commit()
    return sign_in({"email": email, "password": "another password"})


def sign_in(details):
    browser = TestClient(app)
    assert browser.post("/api/staff/sign-in", json=details).status_code == 204
    return browser


class Patient:
    """A patient using Talk in their own browser."""

    def __init__(self, *turns):
        self.browser, self.last = TestClient(app), {}
        self.send()
        for turn in turns:
            self.say(turn)

    def send(self, path="/api/talk", **body):
        body |= {key: self.last[key] for key in ("call_id", "turn") if key in self.last}
        response = self.browser.post(path, json=body)
        assert response.status_code == 200, response.text
        self.last = response.json()

    def say(self, turn):
        self.send(**({"text": turn} if " " in turn else {"choice": turn}))


def the_desk(browser, **params):
    response = browser.get("/api/staff/handoffs", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def people(browser, **params):
    return the_desk(browser, **params)["people"]


def facts(person):
    return {fact["label"]: fact["value"] for fact in person["facts"]}


# The order (AC1)

def test_nobody_is_waiting_at_first(nadia):
    Patient("book", MAYA)
    shown = the_desk(nadia)
    assert (shown["waiting"], shown["people"]) == (0, [])
    assert shown["now"].startswith("Monday 4 January, ")


def test_emergencies_come_first_then_the_longest_wait(nadia, clock):
    Patient("person")
    clock(60)
    Patient("book", MAYA, "other")
    clock(60)
    Patient("book", MAYA, CHEST_PAIN)
    clock(30)
    Patient("book", CHEST_PAIN)
    clock(10)
    shown = the_desk(nadia)
    assert [(person["why"], person["urgent"], person["waited_seconds"]) for person in shown["people"]] == [
        ("Possible emergency", True, 40), ("Possible emergency", True, 10),
        ("Asked for a person", False, 160), ("Needs the specialist referrals team", False, 100),
    ]
    assert shown["waiting"] == 4


# What it shows (AC2)

def test_an_emergency_shows_what_staff_need(nadia):
    Patient("book", MAYA, "primary_care", CHEST_PAIN)
    [person] = people(nadia)
    assert (person["name"], person["title"], person["action"]) == ("Maya Fernandes", "Call Maya back now", "Call 555-0100")
    assert person["summary"] == f'Possible emergency: "{CHEST_PAIN}". Asha said to call the local emergency number.'
    assert facts(person) == {
        "Identity": "Confirmed", "Phone": "555-0100", "Wanted": "To book a primary care visit", "Done": "Nothing",
    }
    assert len(person["said"]) == 4
    assert person["said"][-2] == {"who": "Maya", "text": CHEST_PAIN}


def test_an_unconfirmed_caller_shows_the_name_they_gave_but_never_the_date(nadia, staff_store):
    Patient("change", "June Park, 9 May 1990", "June Park, 10 May 1990")
    [person] = people(nadia)
    assert (person["name"], person["why"], person["title"]) == ("June Park", "Identity not confirmed", "Check who June is")
    assert facts(person) == {
        "Identity": "Failed twice", "Phone": "Not known", "Wanted": "To change or cancel a visit", "Done": "Nothing",
    }
    assert "Confirm who they are before you share any details." in person["summary"]
    assert {"who": "June", "text": "Name and date of birth given"} in person["said"]
    with Session(staff_store) as session:
        saved = session.exec(select(own.Handoff)).one().model_dump_json()
    assert "1990" not in saved and "May" not in saved


def test_someone_who_gave_no_name(nadia):
    Patient("person")
    [person] = people(nadia)
    assert (person["name"], person["title"]) == ("Name not given", "Someone asked for a person")
    assert person["phone"] is None and person["action"] == "Take this one"


def test_what_was_already_done_is_shown(nadia):
    patient = Patient("change", MAYA, "cancel", "yes")
    patient.say("Talk to a person")
    [person] = people(nadia)
    assert facts(person)["Done"] == "Cancelled the visit on Mon 4 Jan at 3:00 PM"


def test_every_reason_has_words(nadia, clock):
    for reason in own.HandoffReason.__args__:
        for name in ("Maya Fernandes", None):
            row = own.Handoff(
                call_id="c", reason=reason, team="the front desk", name=name, identity="", summary="", wanted="", done="",
                said=[], created_at=desk.now(),
            )
            why, title = desk.words_for(row)
            assert why and title and "None" not in title and "_" not in why + title


def test_when_the_booking_system_stops(nadia, engine, client_for, monkeypatch):
    patient = Patient("book")
    broken = client_for(engine, error_rate=1)
    monkeypatch.setattr("agent.tools.get_client", lambda: broken)
    patient.say(MAYA)
    [person] = people(nadia)
    assert (person["why"], person["name"], person["title"]) == ("Booking system stopped", "Maya Fernandes", "Finish this for Maya")


# One line per person

def test_going_back_from_an_emergency_keeps_the_alert(nadia, clock):
    patient = Patient("book", MAYA, CHEST_PAIN)
    clock(20)
    patient.say("not-emergency")
    patient.say("primary_care")
    [person] = people(nadia)
    assert person["urgent"] and person["waited_seconds"] == 20
    assert "They then said it wasn't an emergency." in person["summary"]


def test_a_person_after_an_emergency_is_still_one_red_line(nadia):
    patient = Patient("book", MAYA, CHEST_PAIN)
    patient.say("person")
    [person] = people(nadia)
    assert person["urgent"]
    assert "chest pain" in person["summary"] and "asked for a person" in person["summary"]


def test_an_emergency_after_a_handoff_turns_the_line_red(nadia, clock):
    patient = Patient("person")
    clock(30)
    patient.say(CHEST_PAIN)
    [person] = people(nadia)
    assert person["urgent"] and person["waited_seconds"] == 30


def test_needing_help_again_after_being_taken_adds_a_new_line(nadia):
    patient = Patient("book", MAYA, CHEST_PAIN)
    nadia.post(f"/api/staff/handoffs/{people(nadia)[0]['id']}/take")
    patient.say("not-emergency")
    assert the_desk(nadia)["waiting"] == 0
    patient.say("Talk to a person")
    waiting, taken = people(nadia)
    assert (waiting["why"], waiting["taken_by"], taken["taken_by"]) == ("Asked for a person", None, "you")


def test_two_patients_in_one_call_are_never_mixed_up(nadia):
    patient = Patient("book", MAYA, CHEST_PAIN)
    patient.say("not-emergency")
    patient.say("change-who")
    patient.say("June Park, 9 May 1990")
    patient.say("June Park, 10 May 1990")
    first, second = people(nadia)
    assert (first["name"], first["phone"], first["urgent"]) == ("Maya Fernandes", "555-0100", True)
    assert (second["name"], second["phone"], second["urgent"]) == ("June Park", None, False)


def test_an_answer_sent_twice_adds_one_line(nadia):
    patient = Patient("book")
    before = dict(patient.last)
    for _ in range(2):
        patient.last = before
        patient.say("person")
    assert len(people(nadia)) == 1


def test_patients_carry_on_if_the_list_cannot_be_saved(nadia, monkeypatch, capsys):
    patient, get_engine = Patient("book", MAYA), own.get_engine

    def broken():
        raise OperationalError("secret statement", {}, Exception())

    monkeypatch.setattr(own, "get_engine", broken)
    patient.say(CHEST_PAIN)
    assert patient.last["step"] == "sos"
    logged = capsys.readouterr().out
    assert "handoff_not_saved" in logged and "secret" not in logged
    monkeypatch.setattr(own, "get_engine", get_engine)
    patient.say("not-emergency")  # tries again
    assert people(nadia)[0]["urgent"]


# Taking and undoing (AC3, AC4)

def test_take_and_undo(nadia, clock):
    Patient("person")
    clock(100)
    Patient("book", MAYA, "other")
    first = people(nadia)[0]["id"]
    for _ in range(2):  # pressed twice
        assert nadia.post(f"/api/staff/handoffs/{first}/take").status_code == 204
    shown = the_desk(nadia)
    assert shown["waiting"] == 1
    assert [(person["id"] == first, person["taken_by"]) for person in shown["people"]] == [(False, None), (True, "you")]
    clock(5)
    for _ in range(2):
        assert nadia.post(f"/api/staff/handoffs/{first}/release").status_code == 204
    shown = the_desk(nadia)
    assert shown["waiting"] == 2
    assert (shown["people"][0]["id"], shown["people"][0]["waited_seconds"]) == (first, 105)  # back in their place


def test_a_colleague_who_was_first_is_named(nadia, omar):
    Patient("person")
    person = people(nadia)[0]["id"]
    assert omar.post(f"/api/staff/handoffs/{person}/take").status_code == 204
    for action in ("take", "release"):
        response = nadia.post(f"/api/staff/handoffs/{person}/{action}")
        assert (response.status_code, response.json()["detail"]) == (409, "Omar Haddad has already taken this one.")
    assert people(nadia) == []
    assert people(nadia, selected=person)[0]["taken_by"] == "Omar Haddad"  # stays while it is on my screen
    assert people(omar)[0]["taken_by"] == "you"


def test_someone_not_on_the_list(nadia):
    for action in ("take", "release"):
        assert nadia.post(f"/api/staff/handoffs/999/{action}").status_code == 404


def test_people_i_took_leave_the_list_after_a_working_day_but_nobody_waiting_does(nadia, clock):
    Patient("person")
    Patient("person")
    nadia.post(f"/api/staff/handoffs/{people(nadia)[0]['id']}/take")
    clock(8 * 3600 + 1)
    assert [person["taken_by"] for person in people(nadia)] == [None]


# Live calls (AC5)

def test_live_calls_show_their_step(nadia, monkeypatch):
    Patient()
    Patient("book")
    Patient("book", MAYA, "primary_care")
    Patient("change", MAYA)
    Patient("change", MAYA, "move")
    Patient("change", MAYA, "cancel")
    Patient("question")
    Patient("person")  # over, so not listed
    live = nadia.get("/api/staff/live").json()
    assert [(call["what"], call["step"], call["position"], call["steps"]) for call in live] == [
        ("New call", "Choosing what to do", 1, 6), ("Booking", "Checking identity", 2, 6),
        ("Booking", "Choosing a time", 4, 6), ("Changing a visit", "Finding the visit", 3, 6),
        ("Moving a visit", "Choosing a time", 4, 6), ("Cancelling a visit", "Confirming", 4, 5),
        ("Question", "Asking", 2, 3),
    ]
    later = calls.monotonic() + 301
    monkeypatch.setattr(calls, "monotonic", lambda: later)
    assert nadia.get("/api/staff/live").json() == []


# Privacy and the page

def test_visitors_get_nothing(nadia):
    Patient("person")
    visitor = TestClient(app)
    assert visitor.get("/api/staff/handoffs").status_code == visitor.get("/api/staff/live").status_code == 401
    assert visitor.post("/api/staff/handoffs/1/take").status_code == 401
    assert people(nadia)[0]["taken_by"] is None


def test_the_phone_number_never_reaches_the_model(nadia, monkeypatch):
    asked = []

    def record(*args):
        asked.append(repr(args))
        raise LLMError("busy")

    for module in (intent, booking):
        monkeypatch.setattr(module, "ask_json", record)
    patient = Patient("book", MAYA, "primary_care")
    patient.say("I would like something towards the end of the month")
    patient.say("person")
    assert people(nadia)[0]["phone"] == "555-0100"  # staff have it
    assert asked and "555-0100" not in "".join(asked)


def test_logs_say_nothing_about_the_patient(nadia, capsys):
    Patient("book", MAYA, CHEST_PAIN)
    nadia.post(f"/api/staff/handoffs/{people(nadia)[0]['id']}/take")
    logged = capsys.readouterr().out
    assert '"action": "take"' in logged
    assert not any(private in without_chance(logged) for private in ("Maya", "1988", "555-0100", "chest"))


def test_the_page(nadia):
    page = nadia.get("/staff").text
    assert "isn't built" not in page and 'src="/desk.js"' in page and "Maya" not in page
    script = (UI_DIR / "desk.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script  # it shows what patients typed
    assert "EVERY_MS = 5000" in script
