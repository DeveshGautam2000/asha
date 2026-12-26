"""Fake data generator. The same data comes out every time."""

from datetime import date

from faker import Faker
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, select

from mock_epic.models import Patient, name_key

PATIENT_COUNT = 20
SEED = 1988


def fake_patients() -> list[Patient]:
    fake = Faker("en_US")
    fake.seed_instance(SEED)
    # Maya is the patient in the sample conversations (SPEC.md section 10).
    people = [("Maya Fernandes", date(1988, 3, 14))]
    while len(people) < PATIENT_COUNT:
        name = f"{fake.unique.first_name()} {fake.unique.last_name()}"
        # Fixed limits, so the dates don't depend on when the seed runs.
        people.append((name, fake.date_between_dates(date(1940, 1, 1), date(2005, 12, 31))))
    # 555-01xx numbers are reserved for fiction.
    return [
        Patient(name=name, name_key=name_key(name), birthdate=birthdate, phone=f"555-01{number:02d}")
        for number, (name, birthdate) in enumerate(people)
    ]


def seed(engine: Engine) -> None:
    """Create the tables, and fill them if they are empty."""
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        if session.exec(select(Patient)).first() is None:
            session.add_all(fake_patients())
            session.commit()
