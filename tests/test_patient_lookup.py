from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from mock_epic.db import get_session
from mock_epic.main import app
from mock_epic.models import Patient
from mock_epic.seed import fake_patients, seed

MAYA = {"name": "Maya Fernandes", "birthdate": "1988-03-14"}


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    seed(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine):
    def session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = session
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_match_returns_one_patient(client):
    response = client.get("/Patient", params=MAYA)
    assert response.status_code == 200
    assert response.json() == [{"id": 1, **MAYA, "phone": "555-0100"}]


def test_every_seeded_patient_can_be_found(client):
    for patient in fake_patients():
        params = {"name": patient.name, "birthdate": patient.birthdate.isoformat()}
        assert [found["name"] for found in client.get("/Patient", params=params).json()] == [patient.name]


def test_case_and_extra_spaces_do_not_matter(client):
    found = client.get("/Patient", params={**MAYA, "name": "  maya   FERNANDES "}).json()
    assert [patient["name"] for patient in found] == ["Maya Fernandes"]


@pytest.mark.parametrize("change", [
    {"birthdate": "1988-03-15"},
    {"name": "Nobody Here"},
    {"name": "Maya"},
    {"name": "%"},
])
def test_no_match_returns_empty_list(client, change):
    response = client.get("/Patient", params={**MAYA, **change})
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("params", [
    {"name": MAYA["name"]},
    {"birthdate": MAYA["birthdate"]},
    {**MAYA, "name": "   "},
    {**MAYA, "birthdate": "14 March 1988"},
])
def test_missing_or_invalid_details_are_rejected(client, params):
    assert client.get("/Patient", params=params).status_code == 422


def test_seed_is_repeatable_and_runs_once(engine):
    first, second = fake_patients(), fake_patients()
    assert [p.model_dump() for p in first] == [p.model_dump() for p in second]
    assert all(date(1940, 1, 1) <= p.birthdate <= date(2005, 12, 31) for p in first)
    seed(engine)
    with Session(engine) as session:
        assert len(session.exec(select(Patient)).all()) == 20
