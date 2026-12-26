"""The Calls page (B-1): saved conversations, real timings, ratings and draft tests."""

from datetime import timedelta

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from agent.llm import LLMError
from agent.nodes import booking, intent
from api import calls, desk, drafts, history, sessions
from api.main import UI_DIR, app
from api.store import CallRecord, CallTurn
from evals.run_evals import load_scenarios
from tests.conftest import STAFF

MAYA = "Maya Fernandes, 14 March 1988"
BOOKING = (None, "book", MAYA, "primary_care", "Tuesday 5 January at 10:00 AM", "yes")
DONE = "No, that's all"


@pytest.fixture(autouse=True)
def start_clean(monkeypatch, tmp_path):
    calls.calls.clear()
    sessions.sessions.clear()
    monkeypatch.setattr(drafts, "DRAFTS", tmp_path / "drafts")

    def busy(*args):
        raise LLMError("busy")

    for module in (intent, booking):
        monkeypatch.setattr(module, "ask_json", busy)
    yield
    calls.calls.clear()


@pytest.fixture
def clock(monkeypatch):
    """Call it to let some seconds pass."""
    time = [desk.now().replace(hour=12)]  # so no test crosses midnight
    monkeypatch.setattr(history, "now", lambda: time[0])

    def wait(seconds):
        time[0] += timedelta(seconds=seconds)

    return wait


@pytest.fixture
def nadia(epic, staff_store, clock):
    browser = TestClient(app)
    assert browser.post("/api/staff/sign-in", json=STAFF).status_code == 204
    return browser


class Patient:
    def __init__(self):
        self.browser, self.last = TestClient(app), {}

    def say(self, *turns):
        """None opens the page. A single word is a button."""
        for turn in turns:
            said = {} if turn is None else {"text": turn} if " " in turn else {"choice": turn}
            sent = {key: self.last[key] for key in ("call_id", "turn") if self.last} | said
            self.last = self.browser.post("/api/talk", json=sent).json()
        return self.last

    def back(self):
        self.last = self.browser.post("/api/talk/back", json={key: self.last[key] for key in ("call_id", "turn")}).json()


def talk(*turns):
    patient = Patient()
    patient.say(*turns)
    return patient


def listed(nadia):
    return nadia.get("/api/staff/calls").json()


def read(nadia, patient):
    response = nadia.get(f"/api/staff/calls/{patient.last['call_id']}")
    assert response.status_code == 200, response.text
    return response.json()


def rate(nadia, patient, rating):
    return nadia.put(f"/api/staff/calls/{patient.last['call_id']}/rating", json={"rating": rating})


# The list (AC1)

def test_todays_calls_come_latest_first_with_result_and_length(nadia, clock):
    maya = talk(*BOOKING[:-1])
    clock(108)
    maya.say("yes")
    clock(60)
    talk(None, "I have chest pain")
    rosa, first = listed(nadia)
    assert (first["name"], first["result"], first["length"], first["sent_to_staff"]) == (
        "Maya Fernandes", "Booked a visit", "1:48", False)
    assert (rosa["name"], rosa["result"], rosa["sent_to_staff"]) == ("Unknown caller", "Emergency, sent to staff", True)


def test_opening_the_page_is_not_a_call(nadia):
    talk(None)
    assert listed(nadia) == []


def test_yesterdays_calls_leave_the_list_but_can_still_be_read(nadia, clock):
    maya = talk(*BOOKING)
    clock(24 * 3600)
    assert listed(nadia) == []
    assert read(nadia, maya)["title"] == "Maya booked a visit"


@pytest.mark.parametrize(("turns", "result", "title"), [
    ((None, "book", MAYA, "person"), "Asked for a person, sent to staff", "Maya asked for a person"),
    ((None, "book", "June Park, 1 May 1970", "June Park, 2 May 1970"), "Not verified, sent to staff", "Asha couldn't confirm June"),
    ((None, "book"), "Still talking", "A caller is talking to Asha now"),
])
def test_results_say_what_happened(nadia, turns, result, title):
    patient = talk(*turns)
    assert listed(nadia)[0]["result"] == result
    assert read(nadia, patient)["title"] == title


def test_a_patient_who_goes_quiet_has_left(nadia, clock):
    patient = talk(None, "book", MAYA)
    clock(desk.LIVE_SECONDS + 1)
    assert listed(nadia)[0]["result"] == "Left before finishing"
    assert read(nadia, patient)["live"] is False


def test_every_handoff_reason_has_words():
    from agent.state import HandoffReason

    assert set(history.SENT_TO_STAFF) == set(HandoffReason.__args__)


# One call (AC2)

def test_a_call_shows_each_turn_without_the_date_of_birth(nadia, staff_store):
    maya = talk(*BOOKING)
    call = read(nadia, maya)
    assert [turn["who"] for turn in call["turns"]] == ["Maya", "Asha"] * 5 + ["Asha"]
    assert call["turns"][2]["text"] == "Name and date of birth given"
    assert "Identity confirmed." in call["about"]
    with Session(staff_store) as session:
        saved = [turn.text for turn in session.exec(select(CallTurn))]
    assert not any("1988" in text or "Fernandes" in text for text in saved)


def test_only_replies_have_timings_and_they_are_real(nadia, epic, monkeypatch):
    from time import sleep

    real = epic.request

    def slow(method, path, **details):
        sleep(0.06)
        return real(method, path, **details)

    monkeypatch.setattr(epic, "request", slow)
    turns = read(nadia, talk(*BOOKING))["turns"]
    asha, patient = turns[1::2], turns[::2]
    assert all(turn["think_ms"] is None and turn["tool_ms"] is None for turn in patient)
    assert asha[0]["tool_ms"] == 0  # asking who they are needs nothing from the clinic
    assert asha[1]["tool_ms"] >= 55 and asha[-1]["tool_ms"] >= 55  # finding the patient, booking the time
    assert all(0 <= turn["think_ms"] < 2000 for turn in asha)


def test_going_back_keeps_every_turn_once(nadia):
    maya = talk(None, "book", MAYA, "primary_care")
    maya.back()
    maya.say("orthopedics")
    assert [turn["text"] for turn in read(nadia, maya)["turns"]] == [said["text"] for said in maya.last["said"][1:]]


def test_a_second_person_on_the_same_call_is_not_mixed_up(nadia):
    patient = talk(None, "book", MAYA, "change-who")
    call = read(nadia, patient)
    assert "Identity confirmed" not in call["about"]
    assert {turn["who"] for turn in call["turns"]} == {"Caller", "Asha"}
    patient.say("June Park, 1 May 1970")
    assert listed(nadia)[0]["name"] == "June Park"


def test_a_failed_save_does_not_stop_the_patient_and_is_tried_again(nadia, monkeypatch):
    real, broken = history.save, [True]

    def save(call):
        if broken[0]:
            raise OperationalError("insert", {}, Exception("locked"))
        real(call)

    monkeypatch.setattr(history, "save", save)
    maya = talk(None, "book", MAYA)
    assert maya.last["step"] == "clinic" and listed(nadia) == []
    broken[0] = False
    maya.say("primary_care")
    assert len(read(nadia, maya)["turns"]) == 6


# Ratings and drafts (AC3)

def test_yes_saves_the_rating_without_a_draft(nadia):
    maya = talk(*BOOKING, DONE)
    assert rate(nadia, maya, "good").json() == {"note": "Saved."}
    assert read(nadia, maya)["rating"] == "good"
    assert not drafts.DRAFTS.exists()


def test_no_saves_a_draft_test_that_is_not_run(nadia):
    maya = talk(*BOOKING, DONE)
    assert "won't run until someone reviews it" in rate(nadia, maya, "bad").json()["note"]
    assert read(nadia, maya)["rating"] == "bad"
    [path] = drafts.DRAFTS.iterdir()
    [draft] = load_scenarios(path)  # it is in the right format
    assert draft.turns[1].say == MAYA
    assert (draft.expect.path, draft.expect.handoff, draft.expect.ended) == (["new_appointment"], None, True)
    assert not any(scenario.name.startswith("DRAFT") for scenario in load_scenarios())


def test_a_draft_uses_the_sample_patient_and_keeps_failed_checks_failing(nadia):
    june = talk(None, "book", "June Park, 1 May 1970", "June Park, 2 May 1970")
    rate(nadia, june, "bad")
    text = next(drafts.DRAFTS.iterdir()).read_text(encoding="utf-8")
    assert not any(detail in text for detail in ("June", "Park", "1970"))
    [draft] = yaml.safe_load(text)
    assert draft["turns"][1:] == [drafts.WRONG, drafts.WRONG]
    assert draft["expect"]["handoff"] == "verification_failed"


def test_what_a_patient_typed_cannot_break_the_draft(nadia):
    typed = 'I have chest pain: "really" # - {bad}\n- name: x'
    rate(nadia, talk(None, typed), "bad")
    [draft] = load_scenarios(next(drafts.DRAFTS.iterdir()))
    assert draft.turns[0].say.split() == typed.split()


def test_rating_again_never_overwrites_a_draft(nadia):
    maya = talk(*BOOKING, DONE)
    rate(nadia, maya, "bad")
    [path] = drafts.DRAFTS.iterdir()
    path.write_text("reviewed", encoding="utf-8")
    assert "still there" in rate(nadia, maya, "good").json()["note"]
    rate(nadia, maya, "bad")
    assert path.read_text(encoding="utf-8") == "reviewed"


def test_a_draft_that_cannot_be_saved_leaves_no_rating(nadia, monkeypatch):
    def full(*args):
        raise OSError("disk full")

    maya = talk(*BOOKING, DONE)
    monkeypatch.setattr(drafts, "write", full)
    assert rate(nadia, maya, "bad").status_code == 500
    assert read(nadia, maya)["rating"] is None


def test_what_cannot_be_rated(nadia):
    live = talk(None, "book")
    assert rate(nadia, live, "good").status_code == 409
    assert rate(nadia, live, "maybe").status_code == 422
    assert nadia.put("/api/staff/calls/c_none/rating", json={"rating": "good"}).status_code == 404
    assert nadia.get("/api/staff/calls/c_none").status_code == 404


# Privacy and the page

def test_only_staff_can_read_or_rate_calls(nadia):
    maya = talk(*BOOKING)
    path = f"/api/staff/calls/{maya.last['call_id']}"
    for response in (maya.browser.get("/api/staff/calls"), maya.browser.get(path),
                     maya.browser.put(f"{path}/rating", json={"rating": "good"})):
        assert response.status_code == 401


def test_logs_have_no_names_or_words(nadia, capsys):
    rate(nadia, talk(*BOOKING, DONE), "bad")
    written = "".join(capsys.readouterr())
    assert "call_rated" in written
    assert not any(word in written for word in ("Maya", "Fernandes", "14 March", "10:00 AM"))


def test_the_page(nadia):
    page = nadia.get("/staff/calls").text
    assert "isn't built" not in page and 'src="/calls.js"' in page
    assert "Sample timings" not in page
    assert "innerHTML" not in (UI_DIR / "calls.js").read_text(encoding="utf-8")


def test_drafts_are_not_committed():
    assert "evals/drafts/" in (UI_DIR.parent / ".gitignore").read_text(encoding="utf-8")
