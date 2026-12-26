"""Asha's own database. Patients, times and visits are not here: they stay in mock Epic."""

from functools import lru_cache

from sqlalchemy import Engine
from sqlalchemy.orm import registry
from sqlmodel import Field, Session, SQLModel, create_engine

from agent.config import get_settings


class AshaTable(SQLModel, registry=registry()):
    """Keeps these tables apart from mock Epic's, so neither database gets the other's."""


class Reminders(AshaTable, table=True):
    """What a patient asked for. Nothing is ever sent."""

    patient_id: int = Field(primary_key=True)
    day_before: bool = True
    two_hours_before: bool = True
    email_details: bool = False


def connect(url: str, **options) -> Engine:
    engine = create_engine(url, connect_args={"check_same_thread": False}, **options)
    AshaTable.metadata.create_all(engine)
    return engine


@lru_cache
def get_engine() -> Engine:
    return connect(f"sqlite:///{get_settings().asha_db_path}")


def get_reminders(patient_id: int) -> Reminders:
    with Session(get_engine()) as session:
        return session.get(Reminders, patient_id) or Reminders(patient_id=patient_id)


def save_reminders(patient_id: int, **choices: bool) -> None:
    with Session(get_engine()) as session:
        session.merge(Reminders(patient_id=patient_id, **choices))
        session.commit()
