"""Fake data generator. The same data comes out every time."""

from datetime import date, datetime, time, timedelta

from faker import Faker
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, select

from mock_epic.models import Appointment, Patient, Practitioner, Slot, name_key

PATIENT_COUNT = 20
SEED = 1988
DAYS_AHEAD = 14

CLINICIANS = {"primary_care": "Dr. Lena Ortiz", "orthopedics": "Dr. Samuel Hale"}

# Every week repeats the one in design/chat-window.dc.html, so the sample conversations work.
# Per weekday, Monday first: (start hour, length in hours). Lunch is 12 to 1.
FREE = {
    "primary_care": [[], [(10, 1), (14.5, 1)], [], [(9, 1)], []],
    "orthopedics": [[], [], [(11, 1)], [(15.5, 1)], [(13.5, 1)]],
}
BUSY = {
    "primary_care": [
        [(8, 1.5), (9.5, 1.5), (11, 1), (13, 2), (15, 1), (16, 1)],
        [(8, 1), (9, 1), (11, 1), (13, 1.5), (15.5, 1.5)],
        [(8, 2), (10, 1), (11, 1), (13, 2), (15, 2)],
        [(8, 1), (10, 2), (13, 1), (14, 1.5), (15.5, 1.5)],
        [(8, 1), (9, 1.5), (10.5, 1.5), (13, 2), (15, 2)],
    ],
    "orthopedics": [
        [(8, 4), (13, 1.5), (14.5, 2.5)],
        [(8, 1.5), (9.5, 2.5), (13, 4)],
        [(8, 1.5), (9.5, 1.5), (13, 2), (15, 2)],
        [(8, 2), (10, 2), (13, 2.5), (16.5, 0.5)],
        [(8, 2.5), (10.5, 1.5), (13, 0.5), (14.5, 2.5)],
    ],
}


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


def slots_for_day(clinician: Practitioner, day: date) -> list[Slot]:
    if day.weekday() >= 5:
        return []
    midnight = datetime.combine(day, time())
    times = [
        (hour, length, status)
        for status, week in (("free", FREE), ("busy", BUSY))
        for hour, length in week[clinician.specialty][day.weekday()]
    ]
    return [
        Slot(
            practitioner_id=clinician.id,
            start=midnight + timedelta(hours=hour),
            minutes=int(length * 60),
            status=status,
        )
        for hour, length, status in sorted(times)
    ]


def add_mayas_visit(session: Session, today: date) -> None:
    """Give Maya the Monday 3 PM visit from the sample conversations, once."""
    maya = session.exec(select(Patient).where(Patient.name_key == name_key("Maya Fernandes"))).one()
    if session.exec(select(Appointment).where(Appointment.patient_id == maya.id)).first():
        return
    # Monday 4 January 2027, or the next Monday once that has passed.
    earliest = max(today, date(2027, 1, 4))
    monday = earliest + timedelta(days=-earliest.weekday() % 7)
    slot = session.exec(
        select(Slot)
        .join(Practitioner)
        .where(Practitioner.specialty == "primary_care", Slot.start == datetime.combine(monday, time(15)))
    ).first()
    if slot:
        session.add(Appointment(patient_id=maya.id, slot_id=slot.id))


def seed(engine: Engine, today: date) -> None:
    """Create the tables and add whatever is missing. Existing rows are never changed."""
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        if session.exec(select(Patient)).first() is None:
            session.add_all(fake_patients())
        if session.exec(select(Practitioner)).first() is None:
            session.add_all(Practitioner(name=name, specialty=key) for key, name in CLINICIANS.items())
        session.flush()

        # Runs at every start, so there are always times ahead as the days pass.
        filled = {(slot.practitioner_id, slot.start.date()) for slot in session.exec(select(Slot))}
        for clinician in session.exec(select(Practitioner).order_by(Practitioner.id)).all():
            for offset in range(DAYS_AHEAD):
                day = today + timedelta(days=offset)
                if (clinician.id, day) not in filled:
                    session.add_all(slots_for_day(clinician, day))
        session.flush()
        add_mayas_visit(session, today)
        session.commit()
