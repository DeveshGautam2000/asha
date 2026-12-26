"""The My visits page and its API (A-7)."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, inspect, select

from api import calls, sessions
from api import store as own
from api.main import UI_DIR, app
from mock_epic.models import Appointment, Slot
from tests.conftest import without_chance

MAYA = {"name": "Maya Fernandes", "birthdate": "14 March 1988"}
MONDAY, TUESDAY = "Monday 4 January, 3:00 PM", "Tuesday 5 January at 10:00 AM"


@pytest.fixture
def browser(epic, store):
    sessions.sessions.clear()
    return TestClient(app)


@pytest.fixture
def maya(browser):
    assert sign_in(browser).status_code == 204
    return browser


def sign_in(browser, **changes):
    return browser.post("/api/visits/sign-in", json={**MAYA, **changes})


def mine(browser):
    response = browser.get("/api/visits")
    assert response.status_code == 200, response.text
    return response.json()


def talk(browser, *turns, **first):
    """Use Talk in the same browser. Each turn is a choice, or typed if it has a space."""
    last = browser.post("/api/talk", json=first).json()
    for turn in turns:
        said = {"text": turn} if " " in turn else {"choice": turn}
        last = browser.post("/api/talk", json={"call_id": last["call_id"], "turn": last["turn"], **said}).json()
    return last


def slot_status(engine, visit_id):
    with Session(engine) as session:
        visit = session.get(Appointment, visit_id)
        return visit.status, visit.slot.status


# Who it is (AC1)

@pytest.mark.parametrize("method, path, body", [
    ("GET", "/api/visits", None), ("POST", "/api/visits/1/cancel", None), ("POST", "/api/visits/1/restore", None),
    ("PUT", "/api/reminders", {"day_before": True, "two_hours_before": True, "email_details": True}),
])
def test_nothing_works_before_the_identity_check(browser, engine, method, path, body):
    assert browser.request(method, path, json=body).status_code == 401
    browser.cookies.set(sessions.COOKIE, "made-up")
    assert browser.request(method, path, json=body).status_code == 401
    assert slot_status(engine, 1) == ("booked", "busy")


def test_a_match_shows_the_visits(maya):
    assert mine(maya)["first_name"] == "Maya"


def test_the_cookie_is_private_and_holds_no_details(browser):
    cookie = sign_in(browser).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert "Max-Age" not in cookie and "expires" not in cookie.lower()  # gone when the browser closes
    assert "Maya" not in cookie and "1988" not in cookie


@pytest.mark.parametrize("changes, message", [
    ({"name": "Maya"}, "Please enter your first and last name."),
    ({"birthdate": "soon"}, "Please enter your date of birth, for example 14 March 1988."),
])
def test_unfinished_answers_do_not_use_up_a_try(browser, changes, message):
    for _ in range(3):
        response = sign_in(browser, **changes)
        assert (response.status_code, response.json()["detail"]) == (422, message)
    assert sign_in(browser).status_code == 204


def test_two_wrong_tries_lock_the_page_even_for_the_right_answer(browser):
    first = sign_in(browser, birthdate="1 May 1990")
    assert first.json()["detail"] == "I couldn't find a match. Please check your name and date of birth."
    second = sign_in(browser, name="Nobody Known")
    assert "555-0142" in second.json()["detail"]
    assert sign_in(browser).status_code == 422
    assert browser.get("/api/visits").status_code == 401


def test_it_forgets_after_half_an_hour_unused(maya, monkeypatch):
    now = sessions.monotonic()
    monkeypatch.setattr(sessions, "monotonic", lambda: now + 29 * 60)
    mine(maya)
    monkeypatch.setattr(sessions, "monotonic", lambda: now + 58 * 60)
    mine(maya)  # each use starts the half hour again
    monkeypatch.setattr(sessions, "monotonic", lambda: now + 89 * 60)
    assert maya.get("/api/visits").status_code == 401


def test_signing_out_ends_the_session_for_good(maya):
    token = maya.cookies[sessions.COOKIE]
    assert maya.post("/api/visits/sign-out").status_code == 204
    assert sessions.COOKIE not in maya.cookies
    maya.cookies.set(sessions.COOKIE, token)
    assert maya.get("/api/visits").status_code == 401


def test_replies_are_never_kept_by_the_browser(maya):
    assert maya.get("/api/visits").headers["cache-control"] == "no-store"


# Together with Talk

def test_being_verified_in_talk_opens_my_visits(browser):
    talk(browser, "book", "Maya Fernandes, 14 March 1988")
    assert mine(browser)["first_name"] == "Maya"


def test_changing_who_in_talk_closes_my_visits(browser):
    talk(browser, "book", "Maya Fernandes, 14 March 1988", "change-who")
    assert browser.get("/api/visits").status_code == 401


def test_move_opens_talk_on_that_visit_without_asking_again(maya):
    visit = mine(maya)["next"]["id"]
    shown = talk(maya, choice="change", from_visits=True, visit=visit)
    assert (shown["step"], shown["visit"]["who"], shown["error"]) == ("time", "Maya Fernandes", None)
    slot = shown["days"][0]["slots"][0]["id"]
    for choice in (slot, "yes"):
        shown = maya.post("/api/talk", json={"call_id": shown["call_id"], "turn": shown["turn"], "choice": choice}).json()
    assert shown["done"] == "Your visit is moved"
    assert (mine(maya)["next"]["id"], mine(maya)["next"]["when"]) == (visit, "Tuesday 5 January, 10:00 AM")


def test_move_picks_the_right_visit_of_several(maya, epic, engine):
    book(epic, engine, "2027-01-05T10:00")
    for visit in (mine(maya)["next"]["id"], newest(engine)):
        shown = talk(maya, choice="change", from_visits=True, visit=visit)
        assert shown["step"] == "time"
        slot = shown["days"][-1]["slots"][0]["id"]
        shown = maya.post("/api/talk", json={"call_id": shown["call_id"], "turn": shown["turn"], "choice": slot}).json()
        assert calls.find(shown["call_id"]).state.target_appointment.id == visit


def test_moving_a_visit_that_has_gone_never_moves_another(maya):
    shown = talk(maya, choice="change", from_visits=True, visit=999)
    assert (shown["step"], shown["line"]) == ("manage", "Is this the visit you want to change?")


def test_any_other_way_into_talk_still_asks_who(maya):
    assert talk(maya, choice="book")["step"] == "id"
    assert talk(maya, choice="change", visit=1)["step"] == "id"


def test_booking_from_my_visits_does_not_ask_again(maya):
    assert talk(maya, choice="book", from_visits=True)["step"] == "clinic"


def test_from_visits_means_nothing_without_a_session(browser):
    shown = talk(browser, choice="change", from_visits=True, visit=1)
    assert (shown["step"], shown["visit"]["who"]) == ("id", None)


# What it shows (AC2)

def newest(engine):
    with Session(engine) as session:
        return max(session.exec(select(Appointment.id)))


def book(epic, engine, start, reason=None, patient=1):
    with Session(engine) as session:
        slot = session.exec(select(Slot).where(Slot.start == datetime.fromisoformat(start), Slot.status == "free")).first()
    body = {"patient_id": patient, "slot_id": slot.id, "reason": reason}
    assert epic.post("/Appointment", json=body).status_code == 201


def test_it_matches_the_design(maya):
    shown = mine(maya)
    assert (shown["next"]["when"], shown["next"]["about"]) == (
        MONDAY, "Check-up with Dr. Lena Ortiz, primary care. Allow one hour.",
    )
    assert [tuple(visit.values()) for visit in shown["earlier"]] == [
        ("12 October 2026", "Check-up", "Dr. Lena Ortiz"), ("3 June 2026", "Knee pain", "Dr. Samuel Hale"),
        ("19 January 2026", "Check-up", "Dr. Lena Ortiz"),
    ]
    assert shown["later"] == []


def test_visits_after_the_next_one_are_listed(maya, epic, engine):
    book(epic, engine, "2027-01-05T10:00")
    shown = mine(maya)
    assert shown["next"]["when"] == MONDAY
    assert shown["later"] == [{"date": TUESDAY, "reason": "Visit", "doctor": "Dr. Lena Ortiz"}]


def test_the_reason_given_in_talk_is_shown(maya, engine):
    maya.post(f"/api/visits/{mine(maya)['next']['id']}/cancel")
    shown = talk(maya, "orthopedics", "knee", choice="book", from_visits=True)
    for choice in (shown["days"][0]["slots"][0]["id"], "yes"):
        shown = maya.post("/api/talk", json={"call_id": shown["call_id"], "turn": shown["turn"], "choice": choice}).json()
    assert mine(maya)["next"]["about"] == "Visit with Dr. Samuel Hale, orthopedics. Allow one hour. Reason: Knee."


def test_no_visits(maya):
    maya.post(f"/api/visits/{mine(maya)['next']['id']}/cancel")
    assert mine(maya)["next"] is None


def test_a_visit_earlier_today_is_not_the_next_one(maya, monkeypatch):
    monkeypatch.setattr("agent.config.Settings.now", lambda self: datetime(2027, 1, 4, 15, 30))
    shown = mine(maya)
    assert shown["next"] is None
    assert shown["earlier"][0]["date"] == "4 January 2027"


# Cancel and undo (AC3)

def test_cancel_then_undo(maya, engine):
    visit = mine(maya)["next"]
    assert visit["was"] == "It was Monday 4 January at 3:00 PM with Dr. Lena Ortiz."
    for _ in range(2):  # pressed twice
        assert maya.post(f"/api/visits/{visit['id']}/cancel").status_code == 204
    assert slot_status(engine, visit["id"]) == ("cancelled", "free")
    assert maya.post(f"/api/visits/{visit['id']}/restore").status_code == 204
    assert slot_status(engine, visit["id"]) == ("booked", "busy")
    assert mine(maya)["next"] == visit


def test_undo_fails_once_someone_has_the_time(maya, epic, engine):
    visit = mine(maya)["next"]["id"]
    maya.post(f"/api/visits/{visit}/cancel")
    book(epic, engine, "2027-01-04T15:00", patient=2)
    response = maya.post(f"/api/visits/{visit}/restore")
    assert (response.status_code, response.json()["detail"]) == (409, "Sorry, someone has already taken that time.")
    assert mine(maya)["next"] is None


def test_nobody_can_touch_someone_elses_visit(maya, epic, engine):
    book(epic, engine, "2027-01-05T10:00", patient=2)
    theirs = newest(engine)
    assert maya.post(f"/api/visits/{theirs}/cancel").status_code == 404
    assert slot_status(engine, theirs) == ("booked", "busy")
    epic.delete(f"/Appointment/{theirs}")
    assert maya.post(f"/api/visits/{theirs}/restore").status_code == 404
    assert slot_status(engine, theirs) == ("cancelled", "free")


def test_earlier_visits_cannot_be_cancelled(maya, engine):
    with Session(engine) as session:
        old = session.exec(select(Appointment).join(Slot).where(Slot.start < datetime(2027, 1, 1))).first().id
    assert maya.post(f"/api/visits/{old}/cancel").status_code == 404
    assert slot_status(engine, old) == ("booked", "busy")


def test_when_the_clinic_system_is_down(maya, engine, client_for, monkeypatch):
    visit = mine(maya)["next"]["id"]
    broken = client_for(engine, error_rate=1)
    monkeypatch.setattr("agent.tools.get_client", lambda: broken)
    for response in (maya.get("/api/visits"), maya.post(f"/api/visits/{visit}/cancel"), sign_in(TestClient(app))):
        assert response.status_code == 503
        assert "isn't answering" in response.json()["detail"]


# Reminders (AC4)

def test_reminder_choices_are_saved_for_each_patient(maya, store):
    assert mine(maya)["reminders"] == {"day_before": True, "two_hours_before": True, "email_details": False}
    choices = {"day_before": False, "two_hours_before": True, "email_details": True}
    for _ in range(2):
        assert maya.put("/api/reminders", json=choices).status_code == 204
    maya.post("/api/visits/sign-out")
    sign_in(maya)
    assert mine(maya)["reminders"] == choices
    assert own.get_reminders(2).day_before is True


def test_the_two_databases_stay_apart(engine, store):
    assert inspect(store).get_table_names() == [
        "answers", "call_turns", "calls", "handoffs", "reminders", "staff", "test_results", "test_runs", "unanswered",
    ]
    assert not {"handoffs", "reminders", "staff"} & set(inspect(engine).get_table_names())


def test_reminders_survive_a_restart(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'asha.sqlite'}"
    for expected in (True, False):
        engine = own.connect(url)
        monkeypatch.setattr(own, "get_engine", lambda: engine)
        assert own.get_reminders(1).day_before is expected
        own.save_reminders(1, day_before=False, two_hours_before=False, email_details=False)
        engine.dispose()


# Privacy and the page

def test_logs_say_nothing_about_the_patient(browser, capsys):
    sign_in(browser, birthdate="1 May 1990")
    sign_in(browser)
    visit = mine(browser)["next"]["id"]
    browser.post(f"/api/visits/{visit}/cancel")
    browser.post(f"/api/visits/{visit}/restore")
    logged = capsys.readouterr().out
    assert '"action": "cancel"' in logged and '"action": "undo"' in logged
    assert not any(detail in without_chance(logged) for detail in ("Maya", "Fernandes", "1988", "1990"))


def test_the_page_holds_nothing_private_and_is_honest_about_reminders(browser):
    page = browser.get("/visits", headers={"accept": "text/html"}).text
    assert "Maya" not in page and "nothing is sent" in page
    assert "innerHTML" not in (UI_DIR / "visits.js").read_text(encoding="utf-8")  # reasons are the patient's words
