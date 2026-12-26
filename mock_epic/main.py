"""Mock Epic: a fake patient record system."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import NaiveDatetime
from sqlmodel import Session, select

from agent.config import Settings
from mock_epic.db import engine, get_session
from mock_epic.models import (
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

DbSession = Annotated[Session, Depends(get_session)]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    seed(engine, Settings().today())
    yield


app = FastAPI(title="Mock Epic", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/Patient", response_model=list[PatientRead])
def find_patient(
    name: Annotated[str, Query(pattern=r"\S")], birthdate: date, session: DbSession
) -> list[Patient]:
    """Return the one patient matching both name and date of birth, or an empty list."""
    query = select(Patient).where(Patient.name_key == name_key(name), Patient.birthdate == birthdate)
    return list(session.exec(query))


@app.get("/Slot", response_model=list[SlotRead])
def search_slots(
    specialty: Specialty, start: NaiveDatetime, end: date, session: DbSession, status: SlotStatus = "free"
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
        .limit(MAX_SLOTS)
    )
    return list(session.exec(query))


@app.get("/Practitioner/{practitioner_id}/week", response_model=Week)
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
