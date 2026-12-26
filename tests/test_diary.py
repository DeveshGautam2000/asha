"""The Diary (A-10)."""

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from api import calls, sessions
from api.main import UI_DIR, app
from mock_epic.models import Appointment, Patient, Slot
from mock_epic.seed import DIARY_PATIENTS, seed
from tests.conftest import STAFF

MAYA = "Maya Fernandes, 14 March 1988"
TUESDAY = "2027-01-05"


@pytest.fixture
def nadia(epic, staff_store):
    calls.calls.clear()
    sessions.sessions.clear()
    browser = TestClient(app)
    assert browser.post("/api/staff/sign-in", json=STAFF).status_code == 204
    return browser


def diary(browser, day=None):
    response = browser.get("/api/staff/diary", params={"date": day} if day else {})
    assert response.status_code == 200, response.text
    return response.json()


def at(shown, doctor, time):
    [column] = [column for column in shown["doctors"] if column["name"] == doctor]
    [found] = [each for each in column["times"] if each["time"] == time]
    return found


def book_with_asha(slot_time="Tuesday 5 January at 10:00 AM"):
    """A patient books in Talk."""
    browser, last = TestClient(app), {}
    for turn in (None, "book", MAYA, "primary_care", slot_time, "yes"):
        said = {} if turn is None else {"text": turn} if " " in turn else {"choice": turn}
        last = browser.post("/api/talk", json={key: last[key] for key in ("call_id", "turn") if last} | said).json()
    assert last["step"] == "done"
    return last["call_id"]


# One day (AC1)

def test_a_day_shows_four_doctors_and_the_week(nadia):
    shown = diary(nadia, TUESDAY)
    assert shown["title"] == "Tuesday 5 January"
    assert [(doctor["name"], doctor["specialty"]) for doctor in shown["doctors"]] == [
        ("Dr. Lena Ortiz", "Primary care"), ("Dr. Priya Raman", "Primary care"),
        ("Dr. Samuel Hale", "Orthopedics"), ("Dr. Owen Castell", "Orthopedics"),
    ]
    assert [day["label"] for day in shown["days"]] == ["Mon 4", "Tue 5", "Wed 6", "Thu 7", "Fri 8"]
    assert (shown["last_week"], shown["next_week"]) == ("2026-12-28", "2027-01-11")


def test_times_are_placed_by_the_half_hour(nadia):
    shown = diary(nadia, TUESDAY)
    placed = [(each["time"], each["row"], each["rows"]) for each in shown["doctors"][0]["times"]]
    assert placed == [("8:00", 0, 2), ("9:00", 2, 2), ("10:00", 4, 2), ("11:00", 6, 2), ("1:00", 10, 3), ("2:30", 13, 2), ("3:30", 15, 3)]


def test_it_opens_on_today_and_weekends_open_on_monday(nadia):
    assert diary(nadia)["date"] == "2027-01-04"
    assert diary(nadia, "2027-01-09")["date"] == diary(nadia, "2027-01-10")["date"] == "2027-01-11"


def test_a_day_without_times_is_empty(nadia):
    shown = diary(nadia, "2028-03-01")
    assert [doctor["times"] for doctor in shown["doctors"]] == [[], [], [], []]
    assert nadia.get("/api/staff/diary", params={"date": "soon"}).status_code == 422


# Who booked it (AC2, AC3)

def test_a_visit_booked_by_asha_says_so(nadia, engine):
    before = diary(nadia, TUESDAY)
    assert at(before, "Dr. Lena Ortiz", "10:00")["about"] == "10:00 with Dr. Lena Ortiz is open. Asha can offer it."
    assert (before["counts"]["open"], before["counts"]["asha"]) == (6, 0)
    call_id = book_with_asha()
    after = diary(nadia, TUESDAY)
    visit = at(after, "Dr. Lena Ortiz", "10:00")
    assert (visit["kind"], visit["name"]) == ("asha", "Maya Fernandes")
    assert visit["about"] == "Maya Fernandes, 10:00 with Dr. Lena Ortiz. Booked by Asha."
    assert visit["call_id"] == call_id
    assert at(after, "Dr. Lena Ortiz", "9:00")["call_id"] is None  # booked by staff
    assert (after["counts"]["open"], after["counts"]["asha"]) == (5, 1)
    with Session(engine) as session:
        assert session.exec(select(Appointment.call_id).where(Appointment.booked_by == "asha")).all() == [call_id]


def test_the_visits_the_clinic_already_had_were_booked_by_staff(nadia):
    visit = at(diary(nadia), "Dr. Lena Ortiz", "3:00")
    assert visit["about"] == "Maya Fernandes, 3:00 with Dr. Lena Ortiz. Booked by staff."


def test_the_counts_match_what_is_shown(nadia):
    for day in (4, 5, 6, 7, 8):
        shown = diary(nadia, f"2027-01-0{day}")
        kinds = [time["kind"] for doctor in shown["doctors"] for time in doctor["times"]]
        assert shown["counts"] == {kind: kinds.count(kind) for kind in ("open", "asha", "staff", "blocked")}
        assert shown["counts"]["staff"] > 0


def test_long_times_are_blocked_and_past_open_times_are_not_offered(nadia, monkeypatch):
    shown = diary(nadia)
    assert at(shown, "Dr. Samuel Hale", "8:00")["about"] == "8:00 with Dr. Samuel Hale is blocked. Asha can't offer it."
    monkeypatch.setattr("agent.config.Settings.now", lambda self: datetime(2027, 1, 5, 12))
    past = at(diary(nadia, TUESDAY), "Dr. Lena Ortiz", "10:00")
    assert (past["kind"], past["about"]) == ("blocked", "10:00 with Dr. Lena Ortiz wasn't booked.")
    assert at(diary(nadia, TUESDAY), "Dr. Lena Ortiz", "2:30")["kind"] == "open"


def test_a_cancelled_visit_is_open_again(nadia, epic):
    book_with_asha()
    [monday, tuesday] = epic.get("/Appointment", params={"patient": 1}).json()
    epic.delete(f"/Appointment/{tuesday['id']}")
    assert at(diary(nadia, TUESDAY), "Dr. Lena Ortiz", "10:00")["kind"] == "open"


# The clinic's data

def test_nobody_is_in_two_places_at_once(engine):
    with Session(engine) as session:
        visits = session.exec(
            select(Patient.name, Slot.start, Slot.minutes).select_from(Appointment).join(Patient).join(Slot)
            .where(Appointment.status == "booked").order_by(Patient.name, Slot.start)
        ).all()
    for (name, start, minutes), (next_name, next_start, _) in zip(visits, visits[1:]):
        assert name != next_name or (next_start - start).total_seconds() >= minutes * 60


def test_restarting_adds_nothing_and_changes_nobody(engine):
    def everything():
        with Session(engine) as session:
            return [visit.model_dump() for visit in session.exec(select(Appointment))], len(session.exec(select(Patient)).all())

    before = everything()
    seed(engine, date(2027, 1, 4))
    assert everything() == before
    assert before[1] == 20 + len(DIARY_PATIENTS)


def test_older_databases_know_what_asha_booked(file_engine):
    with file_engine.begin() as connection:
        connection.execute(text("DELETE FROM appointment WHERE patient_id > 1"))
        slot = connection.scalar(text("SELECT min(id) FROM slot WHERE status = 'free'"))
        connection.execute(text(f"UPDATE slot SET status = 'busy' WHERE id = {slot}"))
        connection.execute(text(f"INSERT INTO appointment (patient_id, slot_id, status, booked_by) VALUES (5, {slot}, 'booked', '')"))
        for column in ("booked_by", "call_id"):
            connection.execute(text(f"ALTER TABLE appointment DROP COLUMN {column}"))
    seed(file_engine, date(2027, 1, 4))
    with Session(file_engine) as session:
        booked_by = {visit.patient_id: visit.booked_by for visit in session.exec(select(Appointment))}
    assert booked_by[1] == "staff" and booked_by[5] == "asha"
    assert set(booked_by.values()) == {"asha", "staff"}


# Privacy, problems and the page

def test_only_staff_see_the_diary(nadia, epic):
    assert TestClient(app).get("/api/staff/diary").status_code == 401
    for response in (epic.get("/Practitioner/1/week", params={"start": TUESDAY}),
                     epic.get("/Slot", params={"specialty": "primary_care", "start": TUESDAY, "end": TUESDAY, "status": "busy", "limit": 200})):
        assert response.status_code == 200
        assert not any(name in response.text for name in DIARY_PATIENTS)


def test_when_the_clinic_system_is_down(nadia, engine, client_for, monkeypatch):
    broken = client_for(engine, error_rate=1)
    monkeypatch.setattr("agent.tools.get_client", lambda: broken)
    response = nadia.get("/api/staff/diary")
    assert (response.status_code, response.json()["detail"]) == (503, "The clinic system isn't answering. Please try again.")


def test_the_page(nadia):
    page = nadia.get("/staff/diary").text
    assert "isn't built" not in page and 'src="/diary.js"' in page
    assert '<a class="btn btn-secondary" id="review" hidden>Review the call</a>' in page
    assert "innerHTML" not in (UI_DIR / "diary.js").read_text(encoding="utf-8")
