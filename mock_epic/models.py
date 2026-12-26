"""Tables and response models for mock Epic."""

from datetime import date
from typing import Literal

from pydantic import NaiveDatetime
from sqlmodel import Field, Relationship, SQLModel, UniqueConstraint

Specialty = Literal["primary_care", "orthopedics"]
SlotStatus = Literal["free", "busy"]


def name_key(name: str) -> str:
    """The form of a name used for matching: case and extra spaces don't matter."""
    return " ".join(name.split()).casefold()


class PatientRead(SQLModel):
    id: int
    name: str
    birthdate: date
    phone: str


class Patient(SQLModel, table=True):
    # Guarantees that a lookup finds at most one patient.
    __table_args__ = (UniqueConstraint("name_key", "birthdate"),)

    id: int | None = Field(default=None, primary_key=True)
    name: str
    name_key: str
    birthdate: date
    phone: str


class PractitionerRead(SQLModel):
    id: int
    name: str
    specialty: Specialty


class Practitioner(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    specialty: str = Field(unique=True)  # one clinician per specialty


class Block(SQLModel):
    """A time in the diary. It never says who has it."""

    id: int
    start: NaiveDatetime
    minutes: int
    status: SlotStatus


class SlotRead(Block):
    practitioner: PractitionerRead


class Week(SQLModel):
    practitioner: PractitionerRead
    week_start: date
    blocks: list[Block]


class Slot(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("practitioner_id", "start"),)

    id: int | None = Field(default=None, primary_key=True)
    practitioner_id: int = Field(foreign_key="practitioner.id")
    start: NaiveDatetime  # clinic local time
    minutes: int
    status: str = "free"
    practitioner: Practitioner = Relationship()
