"""The Tests page (B-3)."""

import json
import sys
import time
from datetime import timedelta

import pytest
import run_evals
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from agent.config import Settings
from api import practice, sessions
from api.main import UI_DIR, app
from api.store import TestResult, TestRun
from mock_epic.models import Appointment
from tests.conftest import STAFF

URL = "/api/staff/tests"


@pytest.fixture
def nadia(epic, staff_store, monkeypatch):
    sessions.sessions.clear()
    monkeypatch.setattr(practice, "running", None)
    monkeypatch.setattr(practice, "problem", None)
    monkeypatch.setattr(practice, "get_settings", lambda: Settings(_env_file=None, llm_api_key=None, llm_model=None))
    browser = TestClient(app)
    assert browser.post("/api/staff/sign-in", json=STAFF).status_code == 204
    yield browser
    practice.stop()
    finish()


def finish(seconds=60):
    end = time.monotonic() + seconds
    while practice.running and time.monotonic() < end:
        time.sleep(0.02)
    assert practice.running is None


def result(name, status="pass", **details):
    return {"name": name, "status": status, "should": f"Do {name}", "said": [], "expected": [], "actual": [], **details}


def runner(monkeypatch, *lines, end=""):
    """Stand in for the practice program with one that prints these."""
    code = "import sys, time\n" + "".join(f"print({json.dumps(json.dumps(line))}, flush=True)\n" for line in lines) + end
    monkeypatch.setattr(practice, "RUNNER", [sys.executable, "-c", code])


def run(browser, monkeypatch, *results):
    runner(monkeypatch, {"total": len(results)}, *results)
    assert browser.post(f"{URL}/run", json={}).status_code == 202
    finish()
    return browser.get(URL).json()


# Results (AC1)

def test_nothing_has_run_yet(nadia):
    page = nadia.get(URL).json()
    assert page["title"] == "No practice calls have been run yet"
    assert (page["rows"], page["failure"], page["running"], page["can_use_ai"]) == ([], None, None, False)


def test_the_latest_result_and_each_scenarios_runs(nadia, monkeypatch):
    run(nadia, monkeypatch, result("books"), result("moves", "fail"))
    page = run(nadia, monkeypatch, result("books"), result("moves"), result("new one", "not run"))
    assert page["title"] == "2 of 3 practice calls went right"
    assert page["status"].startswith("Last run today at ") and "with prepared replies." in page["status"]
    assert "1 couldn't run because the AI didn't answer." in page["status"]
    assert [(row["name"], row["runs"]) for row in page["rows"]] == [
        ("Books", ["pass", "pass"]), ("Moves", ["fail", "pass"]), ("New one", ["not run"]),
    ]


def test_only_the_last_eight_runs_are_shown(nadia, staff_store):
    with Session(staff_store) as session:
        for number in range(10):
            session.add(TestRun(id=number + 1, started_at=practice.now(), finished_at=practice.now(), real_ai=False, passed=1, total=1))
            session.flush()
            session.add(TestResult(run_id=number + 1, scenario="books", should="Book", passed=number > 2))
        session.commit()
    assert nadia.get(URL).json()["rows"][0]["runs"] == ["fail"] + ["pass"] * 7


def test_when_is_easy_to_read():
    noon = practice.now().astimezone().replace(hour=12, minute=5)
    assert practice.when(noon) == "today at 12:05 PM"
    assert practice.when(noon - timedelta(days=1)) == "yesterday at 12:05 PM"
    assert practice.when(noon - timedelta(days=9)).startswith("on ")


# The newest failure (AC2)

def test_the_newest_failure_is_explained(nadia, monkeypatch):
    run(nadia, monkeypatch, result("books", "fail"), result("moves"))
    page = run(nadia, monkeypatch, result("books"), result("moves", "fail", said=["Move it"], expected=["Moved"], actual=["Booked nothing"]))
    assert page["failure"] == {
        "name": "Moves", "times": "This failed in 1 of the last 2 runs.", "said": ["Move it"], "should": "Do moves",
        "expected": ["Moved"], "actual": ["Booked nothing"],
    }
    page = run(nadia, monkeypatch, result("books"), result("moves"))
    assert page["failure"]["times"] == "This failed in 1 of the last 3 runs. It has passed since."


def test_real_failures_are_put_in_plain_words():
    scenario = {each.name: each for each in run_evals.load_scenarios()}["cancel a visit"]
    turns = [turn.model_copy(update={"asha": "Hello"}) if turn.say == "Cancel it" else turn for turn in scenario.turns]
    wrong = scenario.model_copy(update={"turns": turns, "expect": scenario.expect.model_copy(update={"removed": [], "handoff": "emergency"})})
    failed = run_evals.run_scenario(wrong, offline=True)
    assert failed.said[0] == "Change or cancel"
    assert failed.expected == ["After “Cancel it”, say “Hello”", "Cancelled or freed nothing", "Sent the call to staff (emergency)"]
    assert failed.actual == [
        "After “Cancel it”, said “Cancel Mon 4 Jan at 3:00 PM?”",
        "Cancelled or freed: Maya Fernandes, primary_care, 2027-01-04 15:00", "Didn't send the call to staff",
    ]


def test_every_conversation_says_what_asha_should_do():
    for scenario in run_evals.load_scenarios():
        assert 0 < len(scenario.should.split()) <= 12, scenario.name


# Running them (AC3)

def test_progress_is_shown_and_only_one_runs_at_a_time(nadia, monkeypatch):
    runner(monkeypatch, {"total": 3}, result("books"), end="time.sleep(60)")
    assert nadia.post(f"{URL}/run", json={}).status_code == 202
    end = time.monotonic() + 30
    while (progress := nadia.get(URL).json()["running"])["done"] < 1 and time.monotonic() < end:
        time.sleep(0.05)
    assert progress == {"done": 1, "total": 3, "real_ai": False}
    again = nadia.post(f"{URL}/run", json={})
    assert (again.status_code, again.json()["detail"]) == (409, "They are already running.")


@pytest.mark.parametrize("end", ["sys.exit(1)", "", "print('[1]'); print('oops')"])
def test_a_run_that_stops_early_is_not_counted(nadia, monkeypatch, end):
    runner(monkeypatch, {"total": 2}, result("books"), end=end)
    nadia.post(f"{URL}/run", json={})
    finish()
    page = nadia.get(URL).json()
    assert page["problem"] == practice.FAILED and page["rows"] == []
    assert run(nadia, monkeypatch, result("books"))["problem"] is None


def test_a_run_that_takes_too_long_is_stopped(nadia, monkeypatch):
    monkeypatch.setattr(practice, "LONGEST_SECONDS", {False: 0.5})
    runner(monkeypatch, {"total": 1}, end="time.sleep(60)")
    nadia.post(f"{URL}/run", json={})
    finish(20)
    assert nadia.get(URL).json()["problem"] == practice.FAILED


def test_results_that_cannot_be_saved(nadia, monkeypatch):
    def fail(run):
        raise OperationalError("insert", {}, Exception("locked"))

    monkeypatch.setattr(practice, "save", fail)
    assert run(nadia, monkeypatch, result("books"))["problem"] == practice.FAILED


def test_a_runner_that_cannot_start(nadia, monkeypatch):
    monkeypatch.setattr(practice, "RUNNER", ["no-such-program-here"])
    assert nadia.post(f"{URL}/run", json={}).status_code == 500
    assert practice.running is None


def test_the_real_ai_is_only_used_when_asked_for(nadia, monkeypatch):
    commands, real = [], practice.subprocess.Popen

    def note(command, **options):
        commands.append(command)
        return real(command, **options)

    monkeypatch.setattr(practice.subprocess, "Popen", note)
    assert nadia.post(f"{URL}/run", json={"real_ai": True}).status_code == 409  # no key
    run(nadia, monkeypatch, result("books"))
    assert "--offline" in commands[0]
    monkeypatch.setattr(practice, "get_settings", lambda: Settings(_env_file=None, llm_api_key="made-up", llm_model="made-up"))
    nadia.post(f"{URL}/run", json={"real_ai": True})
    finish()
    assert "--offline" not in commands[1]
    assert "with the real AI." in nadia.get(URL).json()["status"]


# A separate database (AC4)

def test_a_real_run_leaves_the_clinic_and_asha_alone(nadia, engine, monkeypatch):
    def visits():
        with Session(engine) as session:
            return [visit.model_dump() for visit in session.exec(select(Appointment))]

    before = visits()
    monkeypatch.setattr(practice, "RUNNER", [*practice.RUNNER, "--only", "move a visit"])
    assert nadia.post(f"{URL}/run", json={}).status_code == 202
    finish()
    page = nadia.get(URL).json()
    assert (page["title"], page["problem"]) == ("1 of 1 practice calls went right", None)
    assert page["rows"][0]["should"] == "Free the old time and book the new one"
    assert visits() == before


def test_the_runner_never_opens_ashas_database():
    source = (UI_DIR.parent / "evals" / "run_evals.py").read_text(encoding="utf-8")
    assert "from api" not in source and "import api" not in source


# Privacy and the page

def test_only_staff_can_see_or_run_them(nadia):
    visitor = TestClient(app)
    assert visitor.get(URL).status_code == visitor.post(f"{URL}/run", json={}).status_code == 401
    assert practice.running is None


def test_the_page(nadia):
    page = nadia.get("/staff/tests").text
    assert 'src="/practice.js"' in page and "Sample results" not in page
    assert "innerHTML" not in (UI_DIR / "practice.js").read_text(encoding="utf-8")


def test_staff_never_see_internal_names():
    from agent.state import HandoffReason, Intent

    shown = [run_evals.in_words("path", list(Intent.__args__)), *(run_evals.in_words("handoff", each) for each in HandoffReason.__args__)]
    assert not any(word in " ".join(shown) for word in ("_", "faq", "ehr"))
