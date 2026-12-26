from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from mock_epic.main import app, get_today
from mock_epic.models import Appointment, Slot
from mock_epic.seed import seed

MAYA, OTHER = 1, 2


def free_slots(client, specialty="primary_care"):
    """The three open times of the specialty's first doctor."""
    params = {"specialty": specialty, "start": "2027-01-04", "end": "2027-01-08", "limit": 50}
    return [slot["id"] for slot in client.get("/Slot", params=params).json() if slot["practitioner"]["id"] in (1, 2)]


def status_of(client, slot_id):
    blocks = [
        block
        for practitioner in (1, 2)
        for block in client.get(f"/Practitioner/{practitioner}/week", params={"start": "2027-01-04"}).json()["blocks"]
    ]
    return next(block["status"] for block in blocks if block["id"] == slot_id)


def book(client, slot_id, patient_id=OTHER, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/Appointment", json={"patient_id": patient_id, "slot_id": slot_id}, headers=headers)


def visits(client, patient_id=OTHER):
    return client.get("/Appointment", params={"patient": patient_id}).json()


# Booking

def test_booking_takes_the_slot(client):
    slot_id = free_slots(client)[0]
    response = book(client, slot_id)
    assert response.status_code == 201
    visit = response.json()
    assert visit["patient_id"] == OTHER
    assert visit["status"] == "booked"
    assert visit["slot"]["start"] == "2027-01-05T10:00:00"
    assert visit["slot"]["status"] == "busy"
    assert visit["slot"]["practitioner"]["name"] == "Dr. Lena Ortiz"
    assert slot_id not in free_slots(client)
    assert visits(client) == [visit]


def test_booking_a_taken_slot_is_refused(client):
    slot_id = free_slots(client)[0]
    book(client, slot_id)
    assert book(client, slot_id, MAYA).status_code == 409
    assert book(client, slot_id).status_code == 409
    assert len(visits(client)) == 1


@pytest.mark.parametrize("body, status", [
    ({"patient_id": 999, "slot_id": 9}, 404),
    ({"patient_id": OTHER, "slot_id": 9999}, 404),
    ({"patient_id": OTHER}, 422),
])
def test_booking_with_bad_details_changes_nothing(client, body, status):
    before = free_slots(client)
    assert client.post("/Appointment", json=body).status_code == status
    assert free_slots(client) == before


# Idempotency-Key

def test_repeating_a_key_returns_the_original_result(client):
    slot_id = free_slots(client)[0]
    first = book(client, slot_id, key="k1")
    again = book(client, slot_id, key="k1")
    assert (again.status_code, again.json()) == (201, first.json())
    assert len(visits(client)) == 1


def test_repeating_a_key_after_cancelling_does_not_book_again(client):
    slot_id = free_slots(client)[0]
    first = book(client, slot_id, key="k1")
    client.delete(f"/Appointment/{first.json()['id']}")
    assert book(client, slot_id, key="k1").json() == first.json()
    assert visits(client) == []
    assert status_of(client, slot_id) == "free"


def test_reusing_a_key_for_another_booking_is_rejected(client):
    first, second, _ = free_slots(client)
    book(client, first, key="k1")
    assert book(client, second, key="k1").status_code == 422
    assert book(client, first, MAYA, key="k1").status_code == 422
    assert status_of(client, second) == "free"


def test_a_failed_booking_does_not_use_up_its_key(client):
    slot_id = free_slots(client)[0]
    other = book(client, slot_id, MAYA).json()
    assert book(client, slot_id, key="k1").status_code == 409
    client.delete(f"/Appointment/{other['id']}")
    assert book(client, slot_id, key="k1").status_code == 201


# Two requests at once

@pytest.mark.parametrize("key, expected", [
    (None, [201] + [409] * 7),
    ("same", [201] * 8),
])
def test_simultaneous_bookings_make_one_visit(file_engine, client_for, key, expected):
    client = client_for(file_engine)
    slot_id = free_slots(client)[0]
    with ThreadPoolExecutor(8) as pool:
        responses = list(pool.map(lambda _: book(client, slot_id, key=key), range(8)))
    assert sorted(response.status_code for response in responses) == expected
    assert len({response.json()["id"] for response in responses if response.status_code == 201}) == 1
    assert len(visits(client)) == 1


def test_simultaneous_moves_to_one_slot_give_it_to_one_visit(file_engine, client_for):
    client = client_for(file_engine)
    first, second, target = free_slots(client)
    ids = [book(client, first).json()["id"], book(client, second).json()["id"]]
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda id: client.patch(f"/Appointment/{id}", json={"slot_id": target}), ids))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert [status_of(client, slot) for slot in (first, second)].count("free") == 1
    assert len(visits(client)) == 2


# Moving

def test_moving_frees_the_old_slot_and_takes_the_new_one(client):
    old, new, _ = free_slots(client)
    visit = book(client, old).json()
    moved = client.patch(f"/Appointment/{visit['id']}", json={"slot_id": new})
    assert moved.status_code == 200
    assert moved.json()["id"] == visit["id"]
    assert moved.json()["slot"]["id"] == new
    assert (status_of(client, old), status_of(client, new)) == ("free", "busy")
    assert visits(client) == [moved.json()]


def test_repeating_a_move_is_safe(client):
    old, new, _ = free_slots(client)
    url = f"/Appointment/{book(client, old).json()['id']}"
    first = client.patch(url, json={"slot_id": new})
    again = client.patch(url, json={"slot_id": new})
    assert (again.status_code, again.json()) == (200, first.json())


@pytest.mark.parametrize("target, status", [("taken", 409), ("missing", 404)])
def test_a_failed_move_keeps_the_original_time(client, target, status):
    old, taken, _ = free_slots(client)
    visit = book(client, old).json()
    book(client, taken, MAYA)
    slot_id = taken if target == "taken" else 9999
    assert client.patch(f"/Appointment/{visit['id']}", json={"slot_id": slot_id}).status_code == status
    assert visits(client) == [visit]
    assert status_of(client, old) == "busy"


def test_a_move_that_breaks_halfway_changes_nothing(client, monkeypatch):
    first, second = free_slots(client)[:2]
    visit = book(client, first).json()

    class Broken:
        @staticmethod
        def model_validate(appointment):
            assert appointment.slot_id == second  # both times have been changed, but not saved
            raise RuntimeError("power cut")

    with monkeypatch.context() as patched:
        patched.setattr("mock_epic.main.AppointmentRead", Broken)
        with pytest.raises(RuntimeError, match="power cut"):
            client.patch(f"/Appointment/{visit['id']}", json={"slot_id": second})
    assert (status_of(client, first), status_of(client, second)) == ("busy", "free")
    assert [found["slot"]["id"] for found in visits(client)] == [first]


def test_a_cancelled_visit_cannot_be_moved(client):
    old, new, _ = free_slots(client)
    url = f"/Appointment/{book(client, old).json()['id']}"
    client.delete(url)
    assert client.patch(url, json={"slot_id": new}).status_code == 410
    assert status_of(client, new) == "free"


# Cancelling

def test_cancelling_frees_the_slot_for_someone_else(client):
    slot_id = free_slots(client)[0]
    url = f"/Appointment/{book(client, slot_id).json()['id']}"
    assert client.delete(url).status_code == 204
    assert visits(client) == []
    assert book(client, slot_id, MAYA).status_code == 201


def test_repeating_a_cancellation_does_not_free_someone_elses_time(client):
    slot_id = free_slots(client)[0]
    url = f"/Appointment/{book(client, slot_id).json()['id']}"
    client.delete(url)
    book(client, slot_id, MAYA)
    assert client.delete(url).status_code == 204
    assert status_of(client, slot_id) == "busy"


def test_undoing_a_cancellation_takes_the_time_back(client):
    slot_id = free_slots(client)[0]
    visit = book(client, slot_id).json()
    client.delete(f"/Appointment/{visit['id']}")
    for _ in range(2):  # safe to repeat
        response = client.post(f"/Appointment/{visit['id']}/restore")
        assert (response.status_code, response.json()["status"]) == (200, "booked")
    assert status_of(client, slot_id) == "busy"
    assert [found["id"] for found in visits(client)] == [visit["id"]]


def test_a_cancellation_cannot_be_undone_once_the_time_is_taken(client):
    slot_id = free_slots(client)[0]
    visit = book(client, slot_id).json()
    client.delete(f"/Appointment/{visit['id']}")
    book(client, slot_id, patient_id=3)
    assert client.post(f"/Appointment/{visit['id']}/restore").status_code == 409
    assert visits(client) == []
    assert len(visits(client, 3)) == 1
    assert client.post("/Appointment/999/restore").status_code == 404


def test_the_reason_is_kept_with_the_visit(client):
    body = {"patient_id": OTHER, "slot_id": free_slots(client)[0], "reason": "Knee"}
    assert client.post("/Appointment", json=body, headers={"Idempotency-Key": "k"}).json()["reason"] == "Knee"
    assert visits(client)[0]["reason"] == "Knee"
    assert client.post("/Appointment", json={**body, "reason": "x" * 81}).status_code == 422


def test_earlier_visits_come_latest_first(client):
    found = client.get("/Appointment", params={"patient": MAYA, "earlier": True}).json()
    assert [(visit["slot"]["start"][:10], visit["reason"], visit["slot"]["practitioner"]["name"]) for visit in found] == [
        ("2026-10-12", "Check-up", "Dr. Lena Ortiz"), ("2026-06-03", "Knee pain", "Dr. Samuel Hale"),
        ("2026-01-19", "Check-up", "Dr. Lena Ortiz"),
    ]
    assert client.get("/Appointment", params={"patient": OTHER, "earlier": True}).json() == []


def test_databases_without_reasons_are_upgraded(file_engine):
    with file_engine.begin() as connection:
        for column in ("reason", "booked_by", "call_id"):
            connection.execute(text(f"ALTER TABLE appointment DROP COLUMN {column}"))
        before = connection.execute(text("SELECT id, patient_id, slot_id, status FROM appointment")).all()
    for _ in range(2):
        seed(file_engine, date(2027, 1, 4))
    with file_engine.begin() as connection:
        assert connection.execute(text("SELECT id, patient_id, slot_id, status FROM appointment")).all() == before


def test_unknown_appointment(client):
    assert client.delete("/Appointment/999").status_code == 404
    assert client.patch("/Appointment/999", json={"slot_id": 9}).status_code == 404


# Listing

def test_maya_has_her_sample_visit(client):
    [visit] = visits(client, MAYA)
    assert visit["slot"]["start"] == "2027-01-04T15:00:00"
    assert visit["slot"]["practitioner"]["name"] == "Dr. Lena Ortiz"
    assert visits(client, 999) == []


def test_list_is_in_date_order_and_leaves_out_past_visits(client, engine):
    for slot_id in reversed(free_slots(client)):
        book(client, slot_id)
    found = [visit["slot"]["start"] for visit in visits(client)]
    assert found == ["2027-01-05T10:00:00", "2027-01-05T14:30:00", "2027-01-07T09:00:00"]

    app.dependency_overrides[get_today] = lambda: date(2027, 1, 6)
    assert [visit["slot"]["start"] for visit in visits(client)] == ["2027-01-07T09:00:00"]


@pytest.mark.parametrize("today, expected", [
    (date(2026, 12, 26), date(2027, 1, 4)),
    (date(2027, 1, 5), date(2027, 1, 11)),
])
def test_mayas_visit_is_on_a_monday_still_to_come(today, expected):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    seed(engine, today)
    with Session(engine) as session:
        coming = select(Appointment).join(Slot).where(Appointment.patient_id == MAYA, Slot.start >= date(2027, 1, 1))
        assert session.exec(coming).one().slot.start.date() == expected


def test_her_earlier_visits_do_not_stop_the_monday_one_being_added_later(client):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    for today, expected in ((date(2026, 12, 1), 3), (date(2027, 1, 4), 4), (date(2027, 1, 4), 4)):
        seed(engine, today)  # Monday 4 January is too far ahead the first time
        with Session(engine) as session:
            assert len(session.exec(select(Appointment).where(Appointment.patient_id == MAYA)).all()) == expected


def test_restarting_does_not_bring_back_a_cancelled_visit(client, engine):
    client.delete(f"/Appointment/{visits(client, MAYA)[0]['id']}")
    seed(engine, date(2027, 1, 4))
    assert visits(client, MAYA) == []


def test_every_booked_visit_has_a_busy_slot(engine):
    with Session(engine) as session:
        for visit in session.exec(select(Appointment).where(Appointment.status == "booked")):
            assert session.get(Slot, visit.slot_id).status == "busy"
