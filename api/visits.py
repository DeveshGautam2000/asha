"""The My visits page: the patient's visits, cancelling with undo, and reminder choices."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from agent.config import get_settings
from agent.logs import log
from agent.nodes.identity import MAX_FAILED_ATTEMPTS
from agent.personal_details import read_details
from agent.state import Appointment
from agent.times import clock, full, full_date, full_day, length
from agent.tools import (
    EHRError,
    PatientQuery,
    TimeTaken,
    cancel_appointment,
    find_patient,
    list_appointments,
    list_earlier_appointments,
    restore_appointment,
)
from api import sessions, store
from api.screens import CLINICS
from api.sessions import PatientSession

NEED_NAME = "Please enter your first and last name."
NEED_BIRTHDATE = "Please enter your date of birth, for example 14 March 1988."
NOT_FOUND = "I couldn't find a match. Please check your name and date of birth."
LOCKED = "I couldn't find a match, so I can't show your visits here. Please call the front desk on 555-0142."
SYSTEM_DOWN = "Sorry, our booking system isn't answering. Please try again, or call 555-0142."
NOT_BOOKED = "That visit is no longer booked."
TIME_TAKEN = "Sorry, someone has already taken that time."


class Identity(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    name: str = Field(max_length=200)
    birthdate: str = Field(max_length=100)


class ReminderChoices(BaseModel):
    day_before: bool
    two_hours_before: bool
    email_details: bool


class NextVisit(BaseModel):
    id: int
    when: str
    about: str
    was: str  # for once it is cancelled


class OtherVisit(BaseModel):
    date: str
    reason: str
    doctor: str


class MyVisits(BaseModel):
    first_name: str
    next: NextVisit | None
    later: list[OtherVisit]  # booked after the next one
    earlier: list[OtherVisit]
    reminders: ReminderChoices


def never_kept(response: Response) -> None:
    """So the Back button can't show someone's visits after they sign out."""
    response.headers["Cache-Control"] = "no-store"


def verified(request: Request) -> PatientSession:
    session = sessions.find(request)
    if session is None or session.patient_id is None:
        raise HTTPException(401, "Please tell us who you are first.")
    return session


Patient = Annotated[PatientSession, Depends(verified)]
router = APIRouter(prefix="/api", dependencies=[Depends(never_kept)])


def note(action: str, result: str) -> None:
    """A log line without anything about the patient."""
    log.info("my_visits", action=action, result=result)


def unavailable(action: str, error: EHRError) -> HTTPException:
    note(action, f"failed: {error.status or 'no reply'}")
    return HTTPException(503, SYSTEM_DOWN)


# ---------- Who it is ----------

@router.post("/visits/sign-in", status_code=204)
def sign_in(identity: Identity, request: Request, response: Response) -> None:
    session = sessions.find(request) or sessions.replace(request, response, PatientSession())
    if session.failed_tries >= MAX_FAILED_ATTEMPTS:
        raise refused(LOCKED, response)
    name, birthdate = read_details(f"{identity.name}, {identity.birthdate}", get_settings().today())
    if not name or not birthdate:  # nothing was checked, so it isn't a try
        raise refused(NEED_BIRTHDATE if name else NEED_NAME, response)
    try:
        patient = find_patient(PatientQuery(name=name, birthdate=birthdate))
    except EHRError as error:
        raise unavailable("sign in", error) from None
    if patient is None:
        session.failed_tries += 1
        note("sign in", "no match")
        # Never say which part was wrong, or whether the name is known.
        raise refused(LOCKED if session.failed_tries >= MAX_FAILED_ATTEMPTS else NOT_FOUND, response)
    sessions.replace(request, response, PatientSession(patient.id, patient.name, patient.phone))
    note("sign in", "verified")


def refused(message: str, response: Response) -> HTTPException:
    """An error reply leaves out cookies set on `response`, so pass them on. Otherwise failed tries wouldn't count."""
    cookie = response.headers.get("set-cookie")
    return HTTPException(422, message, headers={"set-cookie": cookie} if cookie else None)


@router.post("/visits/sign-out", status_code=204)
def sign_out(request: Request, response: Response) -> None:
    sessions.sign_out(request, response)


# ---------- Visits ----------

def next_visit(visit: Appointment) -> NextVisit:
    slot, check_up = visit.slot, visit.reason == "Check-up"
    about = f"{'Check-up' if check_up else 'Visit'} with {slot.clinician}, {CLINICS[slot.specialty]}. Allow {length(slot.minutes)}."
    if visit.reason and not check_up:
        about += f" Reason: {visit.reason.rstrip(' .')}."
    return NextVisit(
        id=visit.id, when=f"{full_day(slot.start)}, {clock(slot.start)} {slot.start:%p}", about=about,
        was=f"It was {full(slot.start)} with {slot.clinician}.",
    )


def other_visit(visit: Appointment, date: str) -> OtherVisit:
    return OtherVisit(date=date, reason=visit.reason or "Visit", doctor=visit.slot.clinician)


@router.get("/visits")
def my_visits(patient: Patient) -> MyVisits:
    now = get_settings().now()
    try:
        from_today = list_appointments(patient.patient_id)
        before_today = list_earlier_appointments(patient.patient_id)
    except EHRError as error:
        raise unavailable("show", error) from None
    coming = [visit for visit in from_today if visit.slot.start > now]
    earlier_today = [visit for visit in reversed(from_today) if visit.slot.start <= now]
    return MyVisits(
        first_name=patient.name.split()[0],
        next=next_visit(coming[0]) if coming else None,
        later=[other_visit(visit, full(visit.slot.start)) for visit in coming[1:]],
        earlier=[other_visit(visit, full_date(visit.slot.start)) for visit in [*earlier_today, *before_today]],
        reminders=ReminderChoices(**store.get_reminders(patient.patient_id).model_dump(exclude={"patient_id"})),
    )


@router.post("/visits/{visit_id}/cancel", status_code=204)
def cancel(visit_id: int, patient: Patient) -> None:
    if visit_id in patient.cancelled:
        return  # pressed twice
    now = get_settings().now()
    try:
        # Only a visit of this patient's own, that hasn't started.
        mine = [v for v in list_appointments(patient.patient_id) if v.id == visit_id and v.slot.start > now]
        if not mine:
            raise HTTPException(404, NOT_BOOKED)
        cancel_appointment(visit_id)
    except EHRError as error:
        raise unavailable("cancel", error) from None
    patient.cancelled[visit_id] = mine[0]
    note("cancel", "cancelled")


@router.post("/visits/{visit_id}/restore", status_code=204)
def restore(visit_id: int, patient: Patient) -> None:
    """Undo a cancellation made in this session."""
    visit = patient.cancelled.get(visit_id)
    if visit is None:
        raise HTTPException(404, "There is nothing to undo.")
    if visit.slot.start <= get_settings().now():
        raise HTTPException(409, "Sorry, that time has passed.")
    try:
        restore_appointment(visit_id)
    except TimeTaken:
        note("undo", "time taken")
        raise HTTPException(409, TIME_TAKEN) from None
    except EHRError as error:
        raise unavailable("undo", error) from None
    patient.cancelled.pop(visit_id, None)
    note("undo", "restored")


@router.put("/reminders", status_code=204)
def save_reminders(choices: ReminderChoices, patient: Patient) -> None:
    """Only saves the choices. Nothing is ever sent."""
    store.save_reminders(patient.patient_id, **choices.model_dump())
