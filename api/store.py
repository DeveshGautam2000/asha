"""Asha's own database. Patients, times and visits are not here: they stay in mock Epic."""

from datetime import datetime
from functools import lru_cache
from typing import Literal

from sqlalchemy import JSON, Engine, String
from sqlalchemy.orm import registry
from sqlmodel import Field, Session, SQLModel, create_engine, select

from agent.config import get_settings
from api.passwords import hash_password, matches

DEMO_EMAIL = "nadia@clinic.example"
PLACEHOLDER = "choose-a-password"  # in .env.example


class AshaTable(SQLModel, registry=registry()):
    """Keeps these tables apart from mock Epic's, so neither database gets the other's."""


class Reminders(AshaTable, table=True):
    """What a patient asked for. Nothing is ever sent."""

    patient_id: int = Field(primary_key=True)
    day_before: bool = True
    two_hours_before: bool = True
    email_details: bool = False


class Staff(AshaTable, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    email: str = Field(unique=True)  # lower case
    password_hash: str | None = None  # None can't sign in
    role: str


HandoffReason = Literal[
    "emergency", "other_specialty", "not_verified", "asked_for_person", "unclear", "system_down", "medical_question",
    "no_suitable_time", "no_answer",
]


class Handoff(AshaTable, table=True):
    """Someone who needs a person. It quotes the patient, so only staff may see it and it is never logged."""

    __tablename__ = "handoffs"

    id: int | None = Field(default=None, primary_key=True)
    call_id: str = Field(index=True)
    reason: HandoffReason = Field(sa_type=String)
    team: str
    patient_id: int | None = None  # None if Asha couldn't confirm who they are
    name: str | None = None  # from the record, or else what they said it was
    phone: str | None = None  # only from the record
    identity: str
    summary: str
    wanted: str
    done: str
    said: list[dict[str, str]] = Field(sa_type=JSON)  # the last few things, without name and date of birth
    status: Literal["waiting", "taken"] = Field(default="waiting", sa_type=String, index=True)
    taken_by: int | None = Field(default=None, foreign_key="staff.id")
    created_at: datetime  # UTC, like taken_at
    taken_at: datetime | None = None


class CallRecord(AshaTable, table=True):
    """A conversation, for staff to review. Like handoffs, only staff may see it and it is never logged."""

    __tablename__ = "calls"

    id: str = Field(primary_key=True)
    patient_id: int | None = None
    name: str | None = None  # from the record, or else what they said it was
    identity: Literal["confirmed", "failed", "not checked"] = Field(sa_type=String)
    path: list[str] = Field(default_factory=list, sa_type=JSON)  # the kinds of request, in order
    done: list[str] = Field(default_factory=list, sa_type=JSON)
    outcome: Literal["booked", "moved", "cancelled", "answered", "handed_off", "emergency"] | None = Field(
        default=None, sa_type=String,
    )
    handoff_reason: str | None = None  # as the agent names it
    current_step: str
    started_at: datetime = Field(index=True)  # UTC, like the others
    last_at: datetime
    ended_at: datetime | None = None
    rating: Literal["good", "bad"] | None = Field(default=None, sa_type=String)


class CallTurn(AshaTable, table=True):
    __tablename__ = "call_turns"

    id: int | None = Field(default=None, primary_key=True)
    call_id: str = Field(foreign_key="calls.id", index=True)
    speaker: Literal["patient", "asha"] = Field(sa_type=String)
    text: str  # without the name and date of birth given at the identity check
    think_ms: int | None = None  # both only for Asha's replies
    tool_ms: int | None = None  # waiting for the clinic system
    created_at: datetime


class Answer(AshaTable, table=True):
    """Written by staff. The answers that come with Asha are in faq/."""

    __tablename__ = "answers"

    id: int | None = Field(default=None, primary_key=True)
    question: str = Field(unique=True)
    answer: str
    updated_at: datetime


class Unanswered(AshaTable, table=True):
    """A question that Asha sent to staff. Each time it is asked is kept, so that they can be counted by date."""

    __tablename__ = "unanswered"

    call_id: str = Field(primary_key=True)  # the call ends there, so there is only one in each
    question: str
    asked_at: datetime = Field(index=True)


class TestRun(AshaTable, table=True):
    """The practice conversations, run from the Tests page. Saved only once all of them have finished."""

    __tablename__ = "test_runs"
    __test__ = False  # not a test, whatever pytest thinks of its name

    id: int | None = Field(default=None, primary_key=True)
    started_at: datetime
    finished_at: datetime
    real_ai: bool  # or prepared replies
    passed: int
    total: int


class TestResult(AshaTable, table=True):
    __tablename__ = "test_results"
    __test__ = False

    id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="test_runs.id", index=True)
    scenario: str
    should: str
    passed: bool | None = None  # None if the AI didn't answer
    said: list[str] = Field(default_factory=list, sa_type=JSON)  # this and the next two only for a failure
    expected: list[str] = Field(default_factory=list, sa_type=JSON)
    actual: list[str] = Field(default_factory=list, sa_type=JSON)


def connect(url: str, **options) -> Engine:
    engine = create_engine(url, connect_args={"check_same_thread": False}, **options)
    AshaTable.metadata.create_all(engine)
    return engine


def add_demo_staff(engine: Engine, password: str | None) -> None:
    """One made-up person, whose password always follows .env."""
    if password == PLACEHOLDER:
        password = None
    with Session(engine) as session:
        nadia = session.exec(select(Staff).where(Staff.email == DEMO_EMAIL)).first()
        nadia = nadia or Staff(name="Nadia Rahman", email=DEMO_EMAIL, role="front desk")
        if not password:
            nadia.password_hash = None
        elif not nadia.password_hash or not matches(password, nadia.password_hash):
            nadia.password_hash = hash_password(password)
        session.add(nadia)
        session.commit()


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    engine = connect(f"sqlite:///{settings.asha_db_path}")
    add_demo_staff(engine, settings.staff_password and settings.staff_password.get_secret_value())
    return engine


def find_staff(email: str) -> Staff | None:
    with Session(get_engine()) as session:
        return session.exec(select(Staff).where(Staff.email == email.strip().lower())).first()


def staff_can_sign_in() -> bool:
    with Session(get_engine()) as session:
        return session.exec(select(Staff).where(Staff.password_hash.is_not(None))).first() is not None


def get_reminders(patient_id: int) -> Reminders:
    with Session(get_engine()) as session:
        return session.get(Reminders, patient_id) or Reminders(patient_id=patient_id)


def save_reminders(patient_id: int, **choices: bool) -> None:
    with Session(get_engine()) as session:
        session.merge(Reminders(patient_id=patient_id, **choices))
        session.commit()


def saved_calls(call_ids: set[str | None]) -> set[str]:
    with Session(get_engine()) as session:
        return set(session.exec(select(CallRecord.id).where(CallRecord.id.in_(call_ids - {None}))))
