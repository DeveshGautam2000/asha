"""The Diary: every doctor's day, for signed-in staff. api/staff.py guards this address."""

from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agent.config import get_settings
from agent.tools import DiaryBlock, DiaryColumn, EHRError, day_diary
from agent.times import clock, full_day
from api import store

OPENS = 8
SPECIALTIES = {"primary_care": "Primary care", "orthopedics": "Orthopedics"}  # in this order
SYSTEM_DOWN = "The clinic system isn't answering. Please try again."

Kind = Literal["open", "asha", "staff", "blocked"]


class Day(BaseModel):
    date: date
    label: str


class Time(BaseModel):
    id: int
    kind: Kind
    name: str
    time: str
    about: str
    call_id: str | None  # to review, if Asha booked it and the call was saved
    row: int  # half hours after opening, from 0
    rows: int


class Doctor(BaseModel):
    name: str
    specialty: str
    times: list[Time]


class Diary(BaseModel):
    date: date
    title: str
    days: list[Day]
    last_week: date
    next_week: date
    counts: dict[Kind, int]
    doctors: list[Doctor]


def shown(block: DiaryBlock, doctor: str, now: datetime, saved_calls: set[str]) -> Time:
    when = f"{clock(block.start)} with {doctor}"
    if visit := block.visit:
        kind, name = visit.booked_by, visit.patient_name
        about = f"{name}, {when}. Booked by {'Asha' if kind == 'asha' else 'staff'}."
    elif block.status == "busy":
        kind, name, about = "blocked", "Blocked", f"{when} is blocked. Asha can't offer it."
    elif block.start <= now:
        kind, name, about = "blocked", "Not booked", f"{when} wasn't booked."
    else:
        kind, name, about = "open", "Open", f"{when} is open. Asha can offer it."
    after_opening = (block.start.hour - OPENS) * 60 + block.start.minute
    return Time(
        id=block.id, kind=kind, name=name, time=clock(block.start), about=about,
        call_id=visit.call_id if visit and visit.call_id in saved_calls else None,
        row=after_opening // 30, rows=max(block.minutes // 30, 1),
    )


def working_day(day: date) -> date:
    """The clinic is closed at weekends, so show the Monday after."""
    return day + timedelta(days=7 - day.weekday()) if day.weekday() >= 5 else day


router = APIRouter(prefix="/api/staff")


@router.get("/diary")
def diary(date: date | None = None) -> Diary:
    settings = get_settings()
    day = working_day(date or settings.today())
    try:
        columns: list[DiaryColumn] = day_diary(day)
    except EHRError:
        raise HTTPException(503, SYSTEM_DOWN) from None
    columns.sort(key=lambda column: list(SPECIALTIES).index(column.practitioner.specialty))
    saved = store.saved_calls({block.visit.call_id for column in columns for block in column.blocks if block.visit})
    doctors = [
        Doctor(
            name=column.practitioner.name, specialty=SPECIALTIES[column.practitioner.specialty],
            times=[shown(block, column.practitioner.name, settings.now(), saved) for block in column.blocks],
        )
        for column in columns
    ]
    monday = day - timedelta(days=day.weekday())
    week = [monday + timedelta(days=number) for number in range(5)]
    kinds = [time.kind for doctor in doctors for time in doctor.times]
    return Diary(
        date=day, title=full_day(day), days=[Day(date=each, label=f"{each:%a} {each.day}") for each in week],
        last_week=monday - timedelta(days=7), next_week=monday + timedelta(days=7),
        counts={kind: kinds.count(kind) for kind in Kind.__args__}, doctors=doctors,
    )
