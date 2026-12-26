"""Typed tools for the patient record system. Nothing else in the agent talks to it."""

from datetime import date, datetime
from typing import Literal
from functools import lru_cache
from time import sleep

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter

from agent.config import get_settings
from agent.logs import tool_call
from agent.state import Appointment, Slot, Specialty

TIMEOUT_SECONDS = 3
TRIES = 3  # the first, and up to 2 more
FIRST_PAUSE_SECONDS = 0.3  # doubles each time


class EHRError(Exception):
    """The patient record system failed. The message never includes the web address, which can name the patient."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status

    @property
    def refused(self) -> bool:
        """It answered with a clear no (4xx). Otherwise a change may have been made before the reply was lost."""
        return self.status is not None and self.status < 500


class TimeTaken(Exception):
    """Someone else booked that time first."""


class PatientQuery(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    name: str
    birthdate: date


class PatientMatch(BaseModel):
    """The phone number is only for staff to call back. The agent has no need for other details."""

    model_config = ConfigDict(hide_input_in_errors=True)

    id: int
    name: str
    phone: str | None = None


@lru_cache
def get_client() -> httpx.Client:
    return httpx.Client(base_url=get_settings().mock_epic_url, timeout=TIMEOUT_SECONDS)


# What a conversation asks of the clinic system, including any retries. "retry" is part of one of these.
CLINIC_TOOLS = {
    "find_patient", "search_slots", "book_appointment", "reschedule", "cancel_appointment", "list_appointments",
    "list_earlier_appointments",
}


def request_once(method: str, path: str, **details) -> httpx.Response:
    problem = status = None
    try:
        response = get_client().request(method, path, **details)
        if response.is_success:
            return response
        problem = status = response.status_code
    except httpx.HTTPError as error:
        problem = type(error).__name__
    raise EHRError(f"{method} {path}: {problem}", status)


def request(method: str, path: str, tries: int = TRIES, **details) -> httpx.Response:
    """Send a request, trying again if the system is slow or failing.

    Every request is safe to repeat: bookings carry a key, and moving or cancelling twice changes nothing more.
    """
    for number in range(1, tries):
        with tool_call("retry") as attempt:
            attempt.result = refusal = None  # only failed tries are worth a line in the log
            try:
                return request_once(method, path, **details)
            except EHRError as error:
                if error.refused:
                    refusal = error
                else:
                    attempt.result = f"Try {number} failed: {error.status or 'no reply'}"
        if refusal:
            raise refusal
        sleep(FIRST_PAUSE_SECONDS * 2 ** (number - 1))
    return request_once(method, path, **details)


def find_patient(query: PatientQuery) -> PatientMatch | None:
    with tool_call("find_patient") as call:
        response = request("GET", "/Patient", params=query.model_dump(mode="json"))
        matches = TypeAdapter(list[PatientMatch]).validate_json(response.content)
        call.result = "1 match" if matches else "no match"
        return matches[0] if matches else None


# ---------- Times and visits ----------

class SlotQuery(BaseModel):
    specialty: Specialty
    start: datetime
    end: date
    limit: int = 200  # enough for every doctor of the specialty


class BookingQuery(BaseModel):
    patient_id: int
    slot_id: int
    reason: str | None = None
    booked_by: Literal["asha"] = "asha"
    call_id: str | None = None


class MoveQuery(BaseModel):
    appointment_id: int
    slot_id: int


class Clinician(BaseModel):
    id: int
    name: str
    specialty: Specialty


class EpicSlot(BaseModel):
    id: int
    start: datetime
    minutes: int
    practitioner: Clinician

    def to_slot(self) -> Slot:
        clinician = self.practitioner
        return Slot(
            id=self.id, start=self.start, minutes=self.minutes,
            clinician=clinician.name, clinician_id=clinician.id, specialty=clinician.specialty,
        )


class EpicAppointment(BaseModel):
    id: int
    slot: EpicSlot
    reason: str | None = None

    def to_appointment(self) -> Appointment:
        return Appointment(id=self.id, slot=self.slot.to_slot(), reason=self.reason)


class Block(BaseModel):
    id: int
    start: datetime
    minutes: int
    status: Literal["free", "busy"]


class Week(BaseModel):
    practitioner: Clinician
    week_start: date
    blocks: list[Block]


class DiaryVisit(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    patient_name: str
    booked_by: Literal["asha", "staff"]
    call_id: str | None


class DiaryBlock(Block):
    visit: DiaryVisit | None


class DiaryColumn(BaseModel):
    practitioner: Clinician
    blocks: list[DiaryBlock]


def search_slots(query: SlotQuery) -> list[Slot]:
    """The next open times, earliest first."""
    with tool_call("search_slots") as call:
        response = request("GET", "/Slot", params=query.model_dump(mode="json"))
        slots = [slot.to_slot() for slot in TypeAdapter(list[EpicSlot]).validate_json(response.content)]
        call.result = f"{len(slots)} open time{'' if len(slots) == 1 else 's'}"
        return slots


def claim_time(tool: str, method: str, path: str, **details) -> int:
    """Send a request that takes a time, and return the visit's id."""
    with tool_call(tool) as call:
        try:
            response = request(method, path, **details)
        except EHRError as error:
            if error.status != 409:
                raise
            call.result = "Time already taken"
        else:
            call.result = "Confirmed"
            return EpicAppointment.model_validate_json(response.content).id
    raise TimeTaken


def book_appointment(query: BookingQuery, key: str) -> int:
    """Book a time and return the visit's id. The same key never books twice."""
    return claim_time(
        "book_appointment", "POST", "/Appointment", json=query.model_dump(), headers={"Idempotency-Key": key}
    )


def reschedule(query: MoveQuery) -> int:
    """Move a visit and return its id. Repeating a move is safe."""
    return claim_time("reschedule", "PATCH", f"/Appointment/{query.appointment_id}", json={"slot_id": query.slot_id})


def cancel_appointment(appointment_id: int) -> None:
    """Cancel a visit. Repeating a cancellation is safe."""
    with tool_call("cancel_appointment") as call:
        request("DELETE", f"/Appointment/{appointment_id}")
        call.result = "Cancelled, time freed"


def restore_appointment(appointment_id: int) -> None:
    """Undo a cancellation. Raises TimeTaken if someone else has the time now."""
    claim_time("restore_appointment", "POST", f"/Appointment/{appointment_id}/restore")


def list_appointments(patient_id: int, tries: int = TRIES) -> list[Appointment]:
    """A patient's upcoming visits, earliest first."""
    with tool_call("list_appointments") as call:
        response = request("GET", "/Appointment", tries, params={"patient": patient_id})
        found = TypeAdapter(list[EpicAppointment]).validate_json(response.content)
        call.result = f"{len(found)} upcoming" if found else "None found"
        return [visit.to_appointment() for visit in found]


def list_earlier_appointments(patient_id: int) -> list[Appointment]:
    """A patient's visits before today, latest first."""
    with tool_call("list_earlier_appointments") as call:
        response = request("GET", "/Appointment", params={"patient": patient_id, "earlier": True})
        found = TypeAdapter(list[EpicAppointment]).validate_json(response.content)
        call.result = f"{len(found)} earlier"
        return [visit.to_appointment() for visit in found]


def clinician_week(clinician_id: int, week_start: date, tries: int = TRIES) -> Week:
    """All of a clinician's times in one week. It never says who has a taken one."""
    with tool_call("clinician_week"):
        response = request(
            "GET", f"/Practitioner/{clinician_id}/week", tries, params={"start": week_start.isoformat()}
        )
        return Week.model_validate_json(response.content)


def day_diary(day: date) -> list[DiaryColumn]:
    """Everyone's times on one day, with patients' names. Only for staff pages, never for the conversation."""
    with tool_call("day_diary"):
        response = request("GET", "/Diary", params={"date": day.isoformat()})
        return TypeAdapter(list[DiaryColumn]).validate_json(response.content)
