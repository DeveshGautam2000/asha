"""Mock Epic: a fake patient record system."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, Query
from sqlmodel import Session, select

from mock_epic.db import engine, get_session
from mock_epic.models import Patient, PatientRead, name_key
from mock_epic.seed import seed


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    seed(engine)
    yield


app = FastAPI(title="Mock Epic", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/Patient", response_model=list[PatientRead])
def find_patient(
    name: Annotated[str, Query(pattern=r"\S")],
    birthdate: date,
    session: Annotated[Session, Depends(get_session)],
) -> list[Patient]:
    """Return the one patient matching both name and date of birth, or an empty list."""
    query = select(Patient).where(Patient.name_key == name_key(name), Patient.birthdate == birthdate)
    return list(session.exec(query))
