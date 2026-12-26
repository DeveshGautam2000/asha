"""Asha's own database. Patients, times and visits are not here: they stay in mock Epic."""

from functools import lru_cache

from sqlalchemy import Engine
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
