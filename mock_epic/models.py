"""Tables and response models for mock Epic."""

from datetime import date

from sqlmodel import Field, SQLModel, UniqueConstraint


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
