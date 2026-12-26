import time

import pytest
from pydantic import ValidationError
from sqlmodel import Session, select

from agent.config import Settings
from mock_epic.models import Appointment, Slot

SEARCH = {"specialty": "primary_care", "start": "2027-01-04", "end": "2027-01-08"}
REQUESTS = [
    ("GET", "/Patient", {"params": {"name": "Maya Fernandes", "birthdate": "1988-03-14"}}),
    ("GET", "/Slot", {"params": SEARCH}),
    ("GET", "/Practitioner/1/week", {"params": {"start": "2027-01-04"}}),
    ("GET", "/Appointment", {"params": {"patient": 1}}),
    ("POST", "/Appointment", {"json": {"patient_id": 2, "slot_id": 9}}),
    ("PATCH", "/Appointment/1", {"json": {"slot_id": 9}}),
    ("DELETE", "/Appointment/1", {}),
]


def everything(engine):
    with Session(engine) as session:
        return [[row.model_dump() for row in session.exec(select(table))] for table in (Slot, Appointment)]


def test_both_are_off_by_default(monkeypatch):
    monkeypatch.delenv("MOCK_LATENCY_MS", raising=False)
    monkeypatch.delenv("MOCK_ERROR_RATE", raising=False)
    settings = Settings(_env_file=None)
    assert (settings.mock_latency_ms, settings.mock_error_rate) == (0, 0)


def test_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("MOCK_LATENCY_MS", "250")
    monkeypatch.setenv("MOCK_ERROR_RATE", "0.2")
    settings = Settings(_env_file=None)
    assert (settings.mock_latency_ms, settings.mock_error_rate) == (250, 0.2)


@pytest.mark.parametrize("name, value", [
    ("MOCK_LATENCY_MS", "-1"),
    ("MOCK_LATENCY_MS", "slow"),
    ("MOCK_ERROR_RATE", "-0.1"),
    ("MOCK_ERROR_RATE", "20"),
])
def test_invalid_values_are_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        Settings(_env_file=None)


def test_an_outage_fails_every_request_and_changes_nothing(engine, client_for):
    before = everything(engine)
    client = client_for(engine, error_rate=1)
    for method, url, details in REQUESTS:
        assert client.request(method, url, **details).status_code == 503, (method, url)
    assert everything(engine) == before
    assert client.get("/health").status_code == 200


def test_the_same_requests_work_without_an_outage(client):
    for method, url, details in REQUESTS:
        # The move comes after the booking has taken its slot.
        expected = 409 if method == "PATCH" else 200
        assert client.request(method, url, **details).status_code in (expected, 201, 204), (method, url)


def test_error_rate_is_the_share_of_requests_that_fail(engine, client_for, monkeypatch):
    client = client_for(engine, error_rate=0.3)
    for roll, status in ((0.0, 503), (0.29, 503), (0.3, 200), (0.99, 200)):
        monkeypatch.setattr("mock_epic.main.random.random", lambda: roll)
        assert client.get("/Slot", params=SEARCH).status_code == status


def test_a_failed_booking_can_be_retried_with_the_same_key(engine, client_for, monkeypatch):
    client = client_for(engine, error_rate=0.5)
    rolls = iter([0.1, 0.1, 0.9, 0.9])
    monkeypatch.setattr("mock_epic.main.random.random", lambda: next(rolls))
    details = {"json": {"patient_id": 2, "slot_id": 9}, "headers": {"Idempotency-Key": "k1"}}
    responses = [client.post("/Appointment", **details) for _ in range(4)]
    assert [response.status_code for response in responses] == [503, 503, 201, 201]
    assert responses[2].json() == responses[3].json()


def test_latency_delays_replies_but_not_health(engine, client_for):
    client = client_for(engine, latency_ms=300)

    def seconds(url, **details):
        started = time.perf_counter()
        assert client.get(url, **details).status_code == 200
        return time.perf_counter() - started

    assert seconds("/Slot", params=SEARCH) >= 0.28  # Windows timers can fire slightly early
    assert seconds("/health") < 0.28
