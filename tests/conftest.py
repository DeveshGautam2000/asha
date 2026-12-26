from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine

from mock_epic.db import get_session
from mock_epic.main import app
from mock_epic.seed import seed

TODAY = date(2027, 1, 4)  # the Monday of the sample conversations


@pytest.fixture
def engine():
    """A freshly seeded in-memory mock Epic database."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    seed(engine, TODAY)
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
