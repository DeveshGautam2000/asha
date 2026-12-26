"""Mock Epic: a fake patient record system."""

import asyncio
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from pydantic import NaiveDatetime
from sqlmodel import Session, select

from agent.config import Settings, get_settings
from mock_epic.db import begin_write, engine, get_session
from mock_epic.models import (
    Appointment,
    AppointmentCreate,
    AppointmentMove,
    AppointmentRead,
    BookingRequest,
    DiaryBlock,
    DiaryColumn,
    DiaryVisit,
    Patient,
    PatientRead,
    Practitioner,
    Slot,
    SlotRead,
    SlotStatus,
    Specialty,
    Week,
    name_key,
)
from mock_epic.seed import seed

MAX_SLOTS = 5

def get_today(settings: Annotated[Settings, Depends(get_settings)]) -> date:
    return settings.today()


async def simulate_problems(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    """Delay or fail a request on purpose, before it can change anything."""
    await asyncio.sleep(settings.mock_latency_ms / 1000)
    if random.random() < settings.mock_error_rate:
        raise HTTPException(503, "Simulated outage")


DbSession = Annotated[Session, Depends(get_session)]
Today = Annotated[date, Depends(get_today)]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    seed(engine, get_settings().today())
    yield


app = FastAPI(title="Mock Epic", lifespan=lifespan)
# Every route except /health, which always answers.
router = APIRouter(dependencies=[Depends(simulate_problems)])


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/Patient", response_model=list[PatientRead])
def find_patient(
    name: Annotated[str, Query(pattern=r"\S")], birthdate: date, session: DbSession
) -> list[Patient]:
    """Return the one patient matching both name and date of birth, or an empty list."""
    query = select(Patient).where(Patient.name_key == name_key(name), Patient.birthdate == birthdate)
    return list(session.exec(query))


@router.get("/Slot", response_model=list[SlotRead])
def search_slots(
    specialty: Specialty, start: NaiveDatetime, end: date, session: DbSession, status: SlotStatus = "free",
    limit: Annotated[int, Query(ge=1, le=200)] = MAX_SLOTS,
) -> list[Slot]:
    """Return the first times from `start` (a date, or a date and time) to the end of the day `end`."""
    query = (
        select(Slot)
        .join(Practitioner)
        .where(
            Practitioner.specialty == specialty,
            Slot.status == status,
            Slot.start >= start,
            Slot.start < datetime.combine(end + timedelta(days=1), time()),
        )
        .order_by(Slot.start)
        .limit(limit)
    )
    return list(session.exec(query))


@router.get("/Practitioner/{practitioner_id}/week", response_model=Week)
def clinician_week(practitioner_id: int, start: date, session: DbSession) -> dict:
    """Return all of a clinician's times in the Monday-to-Sunday week containing `start`."""
    practitioner = session.get(Practitioner, practitioner_id)
    if practitioner is None:
        raise HTTPException(404, "No such practitioner")
    monday = start - timedelta(days=start.weekday())
    week_start = datetime.combine(monday, time())
    query = (
        select(Slot)
        .where(
            Slot.practitioner_id == practitioner_id,
            Slot.start >= week_start,
            Slot.start < week_start + timedelta(days=7),
        )
        .order_by(Slot.start)
    )
    return {"practitioner": practitioner, "week_start": monday, "blocks": list(session.exec(query))}


@router.get("/Diary")
def diary(date: date, session: DbSession) -> list[DiaryColumn]:
    """Every clinician's times on one day, with who has them. For staff only."""
    midnight = datetime.combine(date, time())
    query = (
        select(Slot, Appointment)
        .join(Appointment, (Appointment.slot_id == Slot.id) & (Appointment.status == "booked"), isouter=True)
        .where(Slot.start >= midnight, Slot.start < midnight + timedelta(days=1))
        .order_by(Slot.start)
    )
    blocks: dict[int, list[DiaryBlock]] = {}
    for slot, visit in session.exec(query):
        shown = visit and DiaryVisit(
            id=visit.id, patient_name=visit.patient.name, booked_by=visit.booked_by, call_id=visit.call_id,
        )
        blocks.setdefault(slot.practitioner_id, []).append(DiaryBlock(**slot.model_dump(), visit=shown))
    clinicians = session.exec(select(Practitioner).order_by(Practitioner.id)).all()
    return [DiaryColumn(practitioner=clinician.model_dump(), blocks=blocks.get(clinician.id, [])) for clinician in clinicians]


def claim_slot(session: Session, slot_id: int) -> Slot:
    """Mark a free slot busy. Call begin_write first."""
    slot = session.get(Slot, slot_id)
    if slot is None:
        raise HTTPException(404, "No such slot")
    if slot.status != "free":
        raise HTTPException(409, "That time is already taken")
    slot.status = "busy"
    return slot


@router.post("/Appointment", status_code=201)
def book(
    request: AppointmentCreate,
    session: DbSession,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=200)] = None,
) -> AppointmentRead:
    """Book a free slot. Repeating a key returns the original result and books nothing new."""
    begin_write(session)
    if idempotency_key and (earlier := session.get(BookingRequest, idempotency_key)):
        if (earlier.patient_id, earlier.slot_id) != (request.patient_id, request.slot_id):
            # Not 409, which always means the time is taken.
            raise HTTPException(422, "This Idempotency-Key was used for a different booking")
        return AppointmentRead.model_validate_json(earlier.response)

    if session.get(Patient, request.patient_id) is None:
        raise HTTPException(404, "No such patient")
    slot = claim_slot(session, request.slot_id)
    appointment = Appointment(
        patient_id=request.patient_id, slot=slot, reason=request.reason, booked_by=request.booked_by, call_id=request.call_id,
    )
    session.add(appointment)
    session.flush()
    result = AppointmentRead.model_validate(appointment)
    if idempotency_key:
        session.add(BookingRequest(
            key=idempotency_key, patient_id=request.patient_id, slot_id=request.slot_id, response=result.model_dump_json(),
        ))
    session.commit()
    return result


@router.get("/Appointment", response_model=list[AppointmentRead])
def appointments(patient: int, session: DbSession, today: Today, earlier: bool = False) -> list[Appointment]:
    """Return a patient's booked visits from today onwards, or those before today. The nearest comes first."""
    midnight = datetime.combine(today, time())
    query = (
        select(Appointment)
        .join(Slot)
        .where(
            Appointment.patient_id == patient,
            Appointment.status == "booked",
            Slot.start < midnight if earlier else Slot.start >= midnight,
        )
        .order_by(Slot.start.desc() if earlier else Slot.start)
    )
    return list(session.exec(query))


def get_appointment(session: Session, appointment_id: int) -> Appointment:
    appointment = session.get(Appointment, appointment_id)
    if appointment is None:
        raise HTTPException(404, "No such appointment")
    return appointment


@router.patch("/Appointment/{appointment_id}")
def reschedule(appointment_id: int, request: AppointmentMove, session: DbSession) -> AppointmentRead:
    """Move a visit to a free slot, all or nothing. Repeating a move is safe."""
    begin_write(session)
    appointment = get_appointment(session, appointment_id)
    if appointment.status == "cancelled":
        raise HTTPException(410, "This appointment was cancelled")
    if appointment.slot_id != request.slot_id:
        new_slot = claim_slot(session, request.slot_id)
        appointment.slot.status = "free"
        appointment.slot = new_slot
        session.flush()
    result = AppointmentRead.model_validate(appointment)
    session.commit()
    return result


@router.delete("/Appointment/{appointment_id}", status_code=204)
def cancel(appointment_id: int, session: DbSession) -> None:
    """Cancel a visit and free its slot. Repeating a cancellation is safe."""
    begin_write(session)
    appointment = get_appointment(session, appointment_id)
    if appointment.status == "booked":
        appointment.status = "cancelled"
        appointment.slot.status = "free"
    session.commit()



@router.post("/Appointment/{appointment_id}/restore")
def restore(appointment_id: int, session: DbSession) -> AppointmentRead:
    """Undo a cancellation, unless someone has taken the time. Repeating it is safe."""
    begin_write(session)
    appointment = get_appointment(session, appointment_id)
    if appointment.status == "cancelled":
        claim_slot(session, appointment.slot_id)
        appointment.status = "booked"
        session.flush()
    result = AppointmentRead.model_validate(appointment)
    session.commit()
    return result


app.include_router(router)
