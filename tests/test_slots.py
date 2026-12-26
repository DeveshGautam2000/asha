from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session, create_engine, select

from mock_epic.models import Practitioner, Slot
from mock_epic.seed import seed

WEEK = {"start": "2027-01-04", "end": "2027-01-08"}


def starts(response):
    assert response.status_code == 200, response.text
    return [slot["start"] for slot in response.json()]


def all_slots(engine):
    """Every time in the diary, apart from Maya's visits last year."""
    with Session(engine) as session:
        return session.exec(select(Slot).where(Slot.start >= date(2027, 1, 1)).order_by(Slot.practitioner_id, Slot.start)).all()


# Seed data

def test_seed_covers_14_days_of_weekdays_for_every_doctor(engine):
    weekdays = [date(2027, 1, day) for day in (4, 5, 6, 7, 8, 11, 12, 13, 14, 15)]
    for practitioner_id in (1, 2, 3, 4):
        days = {slot.start.date() for slot in all_slots(engine) if slot.practitioner_id == practitioner_id}
        assert sorted(days) == weekdays


def test_times_fill_the_working_day_without_overlapping(engine):
    days = {}
    for slot in all_slots(engine):
        days.setdefault((slot.practitioner_id, slot.start.date()), []).append(slot)
    for (_, day), slots in days.items():
        def at(hour):
            return datetime(day.year, day.month, day.day, hour)

        for opens, closes in ((at(8), at(12)), (at(13), at(17))):
            clock = opens
            for slot in (s for s in slots if opens <= s.start < closes):
                assert slot.start == clock
                clock += timedelta(minutes=slot.minutes)
            assert clock == closes


def test_seeding_again_adds_only_the_missing_days(engine):
    with Session(engine) as session:
        slot = session.exec(select(Slot).where(Slot.status == "free")).first()
        slot.status, booked_id = "busy", slot.id
        session.add(slot)
        session.commit()
    before = len(all_slots(engine))

    seed(engine, date(2027, 1, 4))
    assert len(all_slots(engine)) == before

    seed(engine, date(2027, 1, 11))
    slots = all_slots(engine)
    assert max(slot.start.date() for slot in slots) == date(2027, 1, 22)
    assert len(slots) == before * 3 // 2
    assert next(slot for slot in slots if slot.id == booked_id).status == "busy"


# GET /Slot

@pytest.mark.parametrize("specialty, clinician, expected", [
    ("primary_care", "Dr. Priya Raman", ["2027-01-05T09:30:00", "2027-01-05T15:00:00", "2027-01-06T11:00:00"]),
    ("orthopedics", "Dr. Owen Castell", ["2027-01-04T09:00:00", "2027-01-05T08:00:00", "2027-01-05T16:00:00"]),
    ("primary_care", "Dr. Lena Ortiz", ["2027-01-05T10:00:00", "2027-01-05T14:30:00", "2027-01-07T09:00:00"]),
    ("orthopedics", "Dr. Samuel Hale", ["2027-01-06T11:00:00", "2027-01-07T15:30:00", "2027-01-08T13:30:00"]),
])
def test_search_finds_free_times_for_the_specialty(client, specialty, clinician, expected):
    response = client.get("/Slot", params={"specialty": specialty, **WEEK, "status": "free", "limit": 50})
    found = starts(response)
    assert found == sorted(found) and len(found) == 6
    slots = [slot for slot in response.json() if slot["practitioner"]["name"] == clinician]
    assert [slot["start"] for slot in slots] == expected
    for slot in slots:
        assert slot["status"] == "free"
        assert slot["minutes"] == 60


def test_search_returns_the_first_five_unless_asked_for_more(client):
    found = starts(client.get("/Slot", params={"specialty": "primary_care", "start": "2027-01-04", "end": "2027-01-17"}))
    assert len(found) == 5
    assert found == sorted(found)
    assert found[-1] == "2027-01-06T11:00:00"
    everything = {"specialty": "primary_care", "start": "2027-01-04", "end": "2027-01-17", "limit": 200}
    assert len(starts(client.get("/Slot", params=everything))) == 12
    assert client.get("/Slot", params={**everything, "limit": 0}).status_code == 422


@pytest.mark.parametrize("start, end, expected", [
    ("2027-01-07", "2027-01-07", ["2027-01-07T09:00:00"]),  # both days count
    ("2027-01-05T14:30", "2027-01-05", ["2027-01-05T14:30:00", "2027-01-05T15:00:00"]),
    ("2027-01-05T14:31", "2027-01-05", ["2027-01-05T15:00:00"]),
    ("2027-01-08", "2027-01-08", []),
    ("2027-03-01", "2027-03-31", []),
])
def test_search_respects_the_date_range(client, start, end, expected):
    params = {"specialty": "primary_care", "start": start, "end": end}
    assert starts(client.get("/Slot", params=params)) == expected


@pytest.mark.parametrize("change", [
    {"specialty": "cardiology"},
    {"start": "Tuesday"},
    {"start": "2027-01-05T10:00Z"},
    {"end": ""},
    {"status": "held"},
])
def test_search_rejects_invalid_details(client, change):
    params = {"specialty": "primary_care", **WEEK, **change}
    assert client.get("/Slot", params=params).status_code == 422


# GET /Practitioner/{id}/week

@pytest.mark.parametrize("start", ["2027-01-04", "2027-01-07", "2027-01-10"])
def test_week_shows_every_time_from_monday(client, start):
    week = client.get("/Practitioner/1/week", params={"start": start}).json()
    assert week["practitioner"] == {"id": 1, "name": "Dr. Lena Ortiz", "specialty": "primary_care"}
    assert week["week_start"] == "2027-01-04"
    found = [block["start"] for block in week["blocks"]]
    assert found == sorted(found)
    assert found[0] == "2027-01-04T08:00:00"
    assert found[-1] == "2027-01-08T15:00:00"
    assert [block["status"] for block in week["blocks"]].count("free") == 3
    assert len(found) == 29


def test_week_never_says_who_has_a_time(client):
    blocks = client.get("/Practitioner/2/week", params={"start": "2027-01-04"}).json()["blocks"]
    assert all(set(block) == {"id", "start", "minutes", "status"} for block in blocks)


def test_week_edge_cases(client):
    assert client.get("/Practitioner/1/week", params={"start": "2027-03-01"}).json()["blocks"] == []
    assert client.get("/Practitioner/99/week", params={"start": "2027-01-04"}).status_code == 404
    assert client.get("/Practitioner/1/week").status_code == 422


# Databases made by version 1

def test_an_old_database_gets_the_new_doctors_and_keeps_everything(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.sqlite'}")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE practitioner (id INTEGER NOT NULL, name VARCHAR NOT NULL, specialty VARCHAR NOT NULL, "
            "PRIMARY KEY (id), UNIQUE (specialty))"
        ))
        connection.execute(text(
            "INSERT INTO practitioner VALUES (1, 'Dr. Lena Ortiz', 'primary_care'), (2, 'Dr. Samuel Hale', 'orthopedics')"
        ))
    for _ in range(2):  # safe to run at every start
        seed(engine, date(2027, 1, 4))
        with Session(engine) as session:
            doctors = session.exec(select(Practitioner).order_by(Practitioner.id)).all()
            assert [(doctor.id, doctor.name) for doctor in doctors] == [
                (1, "Dr. Lena Ortiz"), (2, "Dr. Samuel Hale"), (3, "Dr. Priya Raman"), (4, "Dr. Owen Castell"),
            ]
    engine.dispose()
