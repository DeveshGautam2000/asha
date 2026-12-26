"""Tables and response models for mock Epic."""

from datetime import date
from typing import Literal

from pydantic import NaiveDatetime
from sqlalchemy import Index, text
from sqlmodel import Field, Relationship, SQLModel, UniqueConstraint

Specialty = Literal["primary_care", "orthopedics"]
SlotStatus = Literal["free", "busy"]
AppointmentStatus = Literal["booked", "cancelled"]
Booker = Literal["asha", "staff"]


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
    name: str = Field(unique=True)
    specialty: str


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


class AppointmentCreate(SQLModel):
    patient_id: int
    slot_id: int
    reason: str | None = Field(default=None, max_length=80)
    booked_by: Booker = "staff"
    call_id: str | None = Field(default=None, max_length=80)  # the call in which Asha booked it


class AppointmentMove(SQLModel):
    slot_id: int


class AppointmentRead(SQLModel):
    id: int
    patient_id: int
    status: AppointmentStatus
    reason: str | None = None
    slot: SlotRead


class Appointment(SQLModel, table=True):
    # A second guard, besides the slot's own status, against booking a time twice.
    __table_args__ = (
        Index("one_booking_per_slot", "slot_id", unique=True, sqlite_where=text("status = 'booked'")),
    )

    id: int | None = Field(default=None, primary_key=True)
    patient_id: int = Field(foreign_key="patient.id")
    slot_id: int = Field(foreign_key="slot.id")
    status: str = "booked"
    reason: str | None = None  # such as "Check-up", or in the patient's words
    booked_by: str = "staff"
    call_id: str | None = None
    slot: Slot = Relationship()
    patient: Patient = Relationship()


class DiaryVisit(SQLModel):
    id: int
    patient_name: str
    booked_by: Booker
    call_id: str | None


class DiaryBlock(Block):
    visit: DiaryVisit | None  # None if the time is free, or kept for something else


class DiaryColumn(SQLModel):
    practitioner: PractitionerRead
    blocks: list[DiaryBlock]


class BookingRequest(SQLModel, table=True):
    """The result of each booking that had an Idempotency-Key, so a repeat gets the same answer."""

    key: str = Field(primary_key=True)
    patient_id: int
    slot_id: int
    response: str  # AppointmentRead as JSON
