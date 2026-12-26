"""Fake data generator. The same data comes out every time."""

from datetime import date, datetime, time, timedelta

from faker import Faker
from sqlalchemy import Engine, text
from sqlmodel import Session, SQLModel, select

from mock_epic.models import Appointment, Patient, Practitioner, Slot, name_key

PATIENT_COUNT = 20
SEED = 1988
DAYS_AHEAD = 14

# The first doctor of each specialty is the one Asha offers first.
CLINICIANS = {
    "Dr. Lena Ortiz": "primary_care", "Dr. Samuel Hale": "orthopedics",
    "Dr. Priya Raman": "primary_care", "Dr. Owen Castell": "orthopedics",
}

# Every week repeats the one in the designs, so the sample conversations work.
# Per weekday, Monday first: (start hour, length in hours). Lunch is 12 to 1.
FREE = {
    "Dr. Lena Ortiz": [[], [(10, 1), (14.5, 1)], [], [(9, 1)], []],
    "Dr. Samuel Hale": [[], [], [(11, 1)], [(15.5, 1)], [(13.5, 1)]],
    "Dr. Priya Raman": [[], [(9.5, 1), (15, 1)], [(11, 1)], [], []],
    "Dr. Owen Castell": [[(9, 1)], [(8, 1), (16, 1)], [], [], []],
}
BUSY = {
    "Dr. Lena Ortiz": [
        [(8, 1.5), (9.5, 1.5), (11, 1), (13, 2), (15, 1), (16, 1)],
        [(8, 1), (9, 1), (11, 1), (13, 1.5), (15.5, 1.5)],
        [(8, 2), (10, 1), (11, 1), (13, 2), (15, 2)],
        [(8, 1), (10, 2), (13, 1), (14, 1.5), (15.5, 1.5)],
        [(8, 1), (9, 1.5), (10.5, 1.5), (13, 2), (15, 2)],
    ],
    "Dr. Samuel Hale": [
        [(8, 4), (13, 1.5), (14.5, 2.5)],
        [(8, 1.5), (9.5, 2.5), (13, 4)],
        [(8, 1.5), (9.5, 1.5), (13, 2), (15, 2)],
        [(8, 2), (10, 2), (13, 2.5), (16.5, 0.5)],
        [(8, 2.5), (10.5, 1.5), (13, 0.5), (14.5, 2.5)],
    ],
    "Dr. Priya Raman": [
        [(8, 2), (10, 2), (13, 1), (14, 2), (16, 1)],
        [(8, 1.5), (10.5, 1.5), (13, 1), (14, 1), (16, 1)],
        [(8, 2), (10, 1), (13, 2), (15, 2)],
        [(8, 1.5), (9.5, 2.5), (13, 4)],
        [(8, 4), (13, 2), (15, 2)],
    ],
    "Dr. Owen Castell": [
        [(8, 1), (10, 2), (13, 2), (15, 2)],
        [(9, 1.5), (10.5, 1.5), (13, 2), (15, 1)],
        [(8, 4), (13, 4)],
        [(8, 2), (10, 2), (13, 4)],
        [(8, 2), (10, 2), (13, 2), (15, 2)],
    ],
}


# More patients, from the Diary design. They have the visits that staff booked.
DIARY_PATIENTS = [
    "Ivo Marsh", "Leila Haddad", "Paul Whitcombe", "Grace Adeyemi", "Hugo Brandt", "Nora Quist", "Sami Koivu", "Dana Reyes",
    "Eli Novak", "Farah Aziz", "Ben Ashworth", "Keiko Mori", "Luis Ferrer", "Anya Petrov", "Marcus Bell", "Tilly Osei",
    "Joan Vickers",
]
LONGEST_VISIT = 120  # minutes. Longer times are kept for something else, such as surgery

# Maya's visits in the past, from the My visits design.
EARLIER_VISITS = [
    (datetime(2026, 1, 19, 10), "Dr. Lena Ortiz", "Check-up"),
    (datetime(2026, 6, 3, 11), "Dr. Samuel Hale", "Knee pain"),
    (datetime(2026, 10, 12, 10), "Dr. Lena Ortiz", "Check-up"),
]


def birthdate(fake: Faker) -> date:
    """From 1940 to 2005. Faker's own dates depend on the operating system and the time zone, and these must not."""
    first, last = datetime(1940, 1, 1), datetime(2005, 12, 31)
    seconds = fake.random.randint(0, int((last - first).total_seconds()))
    # The 200 minutes keep the dates that databases already have.
    return (first + timedelta(seconds=seconds, minutes=-200)).date()


def fake_patients() -> list[Patient]:
    fake = Faker("en_US")
    fake.seed_instance(SEED)
    # Maya is the patient in the sample conversations (SPEC.md section 10).
    people = [("Maya Fernandes", date(1988, 3, 14))]
    while len(people) < PATIENT_COUNT:
        name = f"{fake.unique.first_name()} {fake.unique.last_name()}"
        people.append((name, birthdate(fake)))
    # 555-01xx numbers are reserved for fiction.
    return [
        Patient(name=name, name_key=name_key(name), birthdate=born, phone=f"555-01{number:02d}")
        for number, (name, born) in enumerate(people)
    ]


def diary_patients() -> list[Patient]:
    return [
        Patient(name=name, name_key=name_key(name), birthdate=date(1950 + 3 * number, 6, 1 + number), phone=f"555-01{40 + number}")
        for number, name in enumerate(DIARY_PATIENTS)
    ]


def slots_for_day(clinician: Practitioner, day: date) -> list[Slot]:
    if day.weekday() >= 5:
        return []
    midnight = datetime.combine(day, time())
    times = [
        (hour, length, status)
        for status, week in (("free", FREE), ("busy", BUSY))
        for hour, length in week[clinician.name][day.weekday()]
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
    last_earlier_visit = EARLIER_VISITS[-1][0]
    if session.exec(
        select(Appointment).join(Slot).where(Appointment.patient_id == maya.id, Slot.start > last_earlier_visit)
    ).first():
        return
    # Monday 4 January 2027, or the next Monday once that has passed.
    earliest = max(today, date(2027, 1, 4))
    monday = earliest + timedelta(days=-earliest.weekday() % 7)
    slot = session.exec(
        select(Slot)
        .join(Practitioner)
        .where(Practitioner.name == "Dr. Lena Ortiz", Slot.start == datetime.combine(monday, time(15)))
    ).first()
    if slot:
        session.add(Appointment(patient_id=maya.id, slot_id=slot.id, reason="Check-up"))


def add_mayas_earlier_visits(session: Session, today: date) -> None:
    maya = session.exec(select(Patient).where(Patient.name_key == name_key("Maya Fernandes"))).one()
    for start, doctor, reason in EARLIER_VISITS:
        clinician = session.exec(select(Practitioner).where(Practitioner.name == doctor)).one()
        taken = select(Slot).where(Slot.practitioner_id == clinician.id, Slot.start == start)
        if start.date() < today and session.exec(taken).first() is None:
            slot = Slot(practitioner_id=clinician.id, start=start, minutes=60, status="busy")
            session.add(Appointment(patient_id=maya.id, slot=slot, reason=reason))


def add_staff_visits(session: Session, today: date) -> None:
    """Every taken time from today on belongs to someone, so the diary has names in it."""
    known = {patient.name_key: patient for patient in session.exec(select(Patient))}
    people = [known.get(patient.name_key) or patient for patient in diary_patients()]
    session.add_all(people)
    session.flush()
    booked = select(Appointment.slot_id).where(Appointment.status == "booked")
    slots = session.exec(
        select(Slot)
        .where(
            Slot.status == "busy", Slot.minutes <= LONGEST_VISIT, Slot.start >= datetime.combine(today, time()),
            Slot.id.not_in(booked),
        )
        .order_by(Slot.start, Slot.practitioner_id)
    ).all()
    for number, slot in enumerate(slots):  # in turn, so nobody is in two places at once
        session.add(Appointment(patient_id=people[number % len(people)].id, slot_id=slot.id))


def allow_more_doctors(engine: Engine) -> None:
    """Databases made by version 1 allow one doctor per specialty. SQLite can't drop that rule, so copy the table."""
    with engine.begin() as connection:
        made_by = connection.scalar(text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'practitioner'"))
        if not made_by or "UNIQUE (specialty)" not in made_by:
            return
        connection.execute(text(made_by.replace("TABLE practitioner", "TABLE practitioner_new").replace("(specialty)", "(name)")))
        connection.execute(text("INSERT INTO practitioner_new SELECT * FROM practitioner"))
        connection.execute(text("DROP TABLE practitioner"))
        connection.execute(text("ALTER TABLE practitioner_new RENAME TO practitioner"))


def add_visit_columns(engine: Engine) -> None:
    """Older databases don't have the reason for each visit, or who booked it."""
    with engine.begin() as connection:
        columns = [column.name for column in connection.execute(text("PRAGMA table_info(appointment)"))]
        if columns and "reason" not in columns:
            connection.execute(text("ALTER TABLE appointment ADD COLUMN reason VARCHAR"))
        if columns and "booked_by" not in columns:
            # Until now only Asha could book, apart from the visits Maya started with.
            connection.execute(text("ALTER TABLE appointment ADD COLUMN booked_by VARCHAR NOT NULL DEFAULT 'asha'"))
            connection.execute(text("ALTER TABLE appointment ADD COLUMN call_id VARCHAR"))
            connection.execute(text(
                "UPDATE appointment SET booked_by = 'staff' WHERE patient_id = (SELECT id FROM patient WHERE name_key = :maya)"
                " AND (reason = 'Check-up' OR id = (SELECT min(id) FROM appointment))"
                " OR slot_id IN (SELECT id FROM slot WHERE start < '2026-10-13')"
            ), {"maya": name_key("Maya Fernandes")})


def seed(engine: Engine, today: date) -> None:
    """Create the tables and add whatever is missing. Existing patients, times and visits are never changed."""
    allow_more_doctors(engine)
    add_visit_columns(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        if session.exec(select(Patient)).first() is None:
            session.add_all(fake_patients())
        known = set(session.exec(select(Practitioner.name)))
        session.add_all(Practitioner(name=name, specialty=key) for name, key in CLINICIANS.items() if name not in known)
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
        add_mayas_earlier_visits(session, today)
        session.flush()
        add_staff_visits(session, today)
        session.commit()
