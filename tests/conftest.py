import re
from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine

from agent.config import Settings
from agent.faq_rag import sections
from api import staff
from api.store import DEMO_EMAIL, add_demo_staff, connect
from mock_epic.db import get_session
from mock_epic.main import app, get_settings, get_today
from mock_epic.seed import seed


def without_chance(text):
    """Logs and replies without their times and call ids, which can contain "1988" by chance."""
    return re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z?|\bc_[0-9a-f]{32}\b", "", text)


def nearest_by_words(question):
    """Stands in for the FAQ search model: the share of words in common."""
    words = lambda text: set(re.findall(r"[a-z]+", text.lower()))  # noqa: E731

    def score(asked):
        return len(words(question) & words(asked)) / max(len(words(question) | words(asked)), 1)

    return max(
        ((section, score(asked)) for section in sections() for asked in section.questions), key=lambda found: found[1]
    )


def alike_by_words(first, second):
    one, two = (set(re.findall(r"[a-z]+", text.lower())) for text in (first, second))
    return len(one & two) / max(len(one | two), 1)


@pytest.fixture(autouse=True)
def no_real_services(monkeypatch):
    """Tests never call OpenRouter or a running mock Epic, whatever .env says."""

    def refuse():
        raise AssertionError("A test tried to use a real service")

    monkeypatch.setattr("agent.llm.get_client", refuse)
    monkeypatch.setattr("agent.tools.get_client", refuse)
    monkeypatch.setattr("agent.tools.sleep", lambda seconds: None)
    monkeypatch.setattr("agent.faq_rag.nearest", nearest_by_words)
    monkeypatch.setattr("agent.faq_rag.likeness", alike_by_words)
    monkeypatch.setattr("agent.faq_rag.written", {})
    monkeypatch.setattr("api.store.get_engine", refuse)


@pytest.fixture
def store(monkeypatch):
    """An empty in-memory copy of Asha's own database."""
    engine = connect("sqlite://", poolclass=StaticPool)
    monkeypatch.setattr("api.store.get_engine", lambda: engine)
    yield engine
    engine.dispose()


STAFF = {"email": DEMO_EMAIL, "password": "a made-up password"}


@pytest.fixture
def staff_store(store, monkeypatch):
    """Asha's database with the demo staff account, and nobody signed in."""
    add_demo_staff(store, STAFF["password"])
    staff.sessions.clear()
    monkeypatch.setattr(staff, "tries", staff.Tries())
    yield store
    staff.sessions.clear()


TODAY = date(2027, 1, 4)  # the Monday of the sample conversations


def copy_database(source, target):
    with closing(source.raw_connection()) as old, closing(target.raw_connection()) as new:
        old.driver_connection.backup(new.driver_connection)


@pytest.fixture(scope="session")
def seeded():
    """Mock Epic's data, made once because it is slow. Tests only get copies."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    seed(engine, TODAY)
    yield engine
    engine.dispose()


@pytest.fixture
def engine(seeded):
    """A freshly seeded in-memory mock Epic database."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    copy_database(seeded, engine)
    yield engine
    engine.dispose()


@pytest.fixture
def file_engine(seeded, tmp_path):
    """The same data in a file, where each request has its own connection, as in the real app."""
    engine = create_engine(f"sqlite:///{tmp_path / 'test.sqlite'}", connect_args={"check_same_thread": False})
    copy_database(seeded, engine)
    yield engine
    engine.dispose()


@pytest.fixture
def client_for():
    """Return a function that gives a mock Epic client using the given database."""

    def make(engine, latency_ms=0, error_rate=0):
        settings = Settings(_env_file=None, mock_latency_ms=latency_ms, mock_error_rate=error_rate)

        def session():
            with Session(engine) as session:
                yield session

        app.dependency_overrides[get_session] = session
        app.dependency_overrides[get_today] = lambda: TODAY
        app.dependency_overrides[get_settings] = lambda: settings
        return TestClient(app)

    yield make
    app.dependency_overrides.clear()


@pytest.fixture
def client(engine, client_for):
    return client_for(engine)


@pytest.fixture
def epic(client, store, monkeypatch):
    """Connect the agent to the test mock Epic, on the Monday of the sample conversations."""
    monkeypatch.setenv("ASHA_TODAY", TODAY.isoformat())
    get_settings.cache_clear()
    monkeypatch.setattr("agent.tools.get_client", lambda: client)
    yield client
    get_settings.cache_clear()
