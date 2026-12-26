"""The front desk: who needs a person, and what Asha is doing now.

`report` runs after every turn of a call. The rest is for signed-in staff: api/staff.py guards these addresses.
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from agent.config import get_settings
from agent.logs import log
from agent.nodes.handoff import goal, need, quote
from agent.personal_details import read_details
from agent.state import CallState
from agent.teams import FRONT_DESK
from agent.times import clock, full_day
from api import calls, store
from api.calls import Call
from api.screens import NOT_EMERGENCY, conversation, screen, with_identity
from api.staff import StaffSession, signed_in
from api.store import Handoff

LAST_SAID = 4
KEEP_TAKEN = timedelta(hours=8)  # a working day
LIVE_SECONDS = 5 * 60

REASONS: dict[str, store.HandoffReason] = {
    "human_requested": "asked_for_person", "verification_failed": "not_verified", "repeated_unknown": "unclear",
    "low_faq_confidence": "no_answer", "ehr_error": "system_down",
}  # the others have the same name


def now() -> datetime:
    return datetime.now(UTC)


# ---------- Telling the front desk ----------

def report(call: Call) -> None:
    """Add the patient to the list, or bring what it says up to date."""
    with call.lock:
        state = call.state
        call.last_used = calls.monotonic()
        if not state.alerts and not state.handoff_reason:
            return
        reason = None if state.handoff_reason == "emergency" else state.handoff_reason
        event = (len(state.alerts), reason)
        try:
            save(state, is_new=event[0] > call.reported[0] or (reason is not None and reason != call.reported[1]))
        except SQLAlchemyError as error:  # the patient carries on, and their next message tries again
            log.error("handoff_not_saved", call_id=state.call_id, error=type(error).__name__)
            return
        call.reported = event


def save(state: CallState, is_new: bool) -> None:
    with Session(store.get_engine()) as session:
        query = select(Handoff).where(Handoff.call_id == state.call_id).order_by(col(Handoff.id).desc())
        row = session.exec(query).first()
        # Two people can use one call, one after the other. Never mix them up.
        someone_else = row and row.patient_id is not None and row.patient_id != state.verified_patient_id
        if is_new and (not row or someone_else or row.status != "waiting"):
            row = Handoff(call_id=state.call_id, created_at=now(), **about(state))
        elif not row or someone_else:
            return
        else:
            details = about(state)
            if not is_new or row.reason == "emergency":  # stays urgent, whatever happens next
                details.pop("reason")
            for key, value in details.items():
                setattr(row, key, value)
        session.add(row)
        session.commit()


def about(state: CallState) -> dict:
    reason = state.handoff_reason or "emergency"  # they went back from the red screen
    name = state.patient_name or name_given(state)
    first = first_name(name) or "Patient"
    said = conversation(state)[-LAST_SAID:]
    if state.verified_patient_id is not None:
        identity = "Confirmed"
    else:
        identity = "Failed twice" if reason == "verification_failed" else "Not confirmed"
    wanted = goal(state)
    return {
        "reason": REASONS.get(reason, reason), "team": state.handoff_team or FRONT_DESK,
        "patient_id": state.verified_patient_id, "name": name, "phone": state.patient_phone, "identity": identity,
        "summary": summary(state),
        "wanted": f"To {wanted}" if wanted else quote(state.request_text).strip(': "') or "Not said",
        "done": sentence("; ".join(state.done)) if state.done else "Nothing",
        "said": [{"who": first if line.who == "You" else "Asha", "text": line.text} for line in said],
    }


def name_given(state: CallState) -> str | None:
    """What an unconfirmed caller said their name was. Their date of birth is never kept."""
    today = get_settings().today()
    answers = [message.text for message, is_identity in with_identity(state) if is_identity]
    return next((name for text in reversed(answers) if (name := read_details(text, today)[0])), None)


def summary(state: CallState) -> str:
    parts = [f"Possible emergency{quote(alert.said)}. Asha said to call the local emergency number." for alert in state.alerts]
    if any(message.role == "patient" and message.text == NOT_EMERGENCY.label for message in state.messages):
        parts.append("They then said it wasn't an emergency.")
    if state.handoff_reason and state.handoff_reason != "emergency":
        parts.append(need(state, state.handoff_team or FRONT_DESK))
    if state.handoff_reason == "verification_failed":
        parts.append("Confirm who they are before you share any details.")
    if state.unconfirmed:
        parts.append(f"Please check the diary, as {state.unconfirmed} may or may not have gone through.")
    return " ".join(parts)


def sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def first_name(name: str | None) -> str | None:
    return name.split()[0] if name else None


# ---------- For staff ----------

class Fact(BaseModel):
    label: str
    value: str


class Line(BaseModel):
    who: str
    text: str


class Person(BaseModel):
    id: int
    name: str
    why: str
    urgent: bool
    waited_seconds: int
    taken_by: str | None  # "you", or a colleague's name
    title: str
    summary: str
    action: str
    phone: str | None
    facts: list[Fact]
    said: list[Line]


class FrontDesk(BaseModel):
    now: str
    waiting: int
    people: list[Person]


class LiveCall(BaseModel):
    what: str
    step: str
    position: int  # counted from 1
    steps: int


def words_for(row: Handoff) -> tuple[str, str]:
    """Why they are on the list, and what to do about it."""
    name = first_name(row.name) or "Someone"
    match row.reason:
        case "emergency":
            return "Possible emergency", f"Call {name} back now" if row.phone else f"{name} may need urgent help"
        case "other_specialty":
            return f"Needs {row.team}", f"{name} needs {row.team}"
        case "not_verified":
            return "Identity not confirmed", f"Check who {name} is" if row.name else "Check who this is"
        case "asked_for_person":
            return "Asked for a person", f"{name} asked for a person"
        case "system_down":
            return "Booking system stopped", f"Finish this for {name}" if row.name else "Finish this for them"
        case "medical_question":
            return "Medical question", f"{name} has a medical question"
        case "no_suitable_time":
            return "No time suited them", f"Find {name} a time" if row.name else "Find them a time"
        case "no_answer":
            return "Asha didn't know the answer", f"{name} has a question"
        case _:
            return "Asha didn't understand", f"Find out what {name} needs" if row.name else "Find out what they need"


def shown(row: Handoff, taker: store.Staff | None, me: StaffSession) -> Person:
    why, title = words_for(row)
    urgent = row.reason == "emergency"
    facts = [
        ("Identity", row.identity), ("Phone", row.phone or "Not known"), ("Wanted", row.wanted), ("Done", row.done),
    ]
    return Person(
        id=row.id, name=row.name or "Name not given", why=why, urgent=urgent,
        waited_seconds=max(int((now() - row.created_at).total_seconds()), 0),
        taken_by=taker and ("you" if taker.id == me.staff_id else taker.name),
        title=title, summary=row.summary, phone=row.phone,
        action=f"Call {row.phone}" if urgent and row.phone else "Take this one",
        facts=[Fact(label=label, value=value) for label, value in facts], said=row.said,
    )


router = APIRouter(prefix="/api/staff")


@router.get("/handoffs")
def handoffs(request: Request, selected: int | None = None) -> FrontDesk:
    """Everyone waiting, then those I took today. The selected person stays, even if a colleague took them."""
    me = signed_in(request)
    mine = (Handoff.taken_by == me.staff_id) & (col(Handoff.taken_at) > now() - KEEP_TAKEN)
    query = select(Handoff, store.Staff).join(store.Staff, isouter=True).where(
        or_(Handoff.status == "waiting", mine, Handoff.id == selected)
    )
    with Session(store.get_engine()) as session:
        rows = session.exec(query).all()
        rows = sorted(rows, key=lambda found: (found[0].status != "waiting", found[0].reason != "emergency", found[0].created_at))
        people = [shown(row, taker, me) for row, taker in rows]
    today = datetime.combine(get_settings().today(), datetime.now().time())
    return FrontDesk(
        now=f"{full_day(today)}, {clock(today)} {today:%p}",
        waiting=sum(person.taken_by is None for person in people), people=people,
    )


def change(handoff_id: int, *only_if, **values) -> bool:
    """In one step, so two people can't both take someone."""
    with Session(store.get_engine()) as session:
        changed = session.exec(update(Handoff).where(col(Handoff.id) == handoff_id, *only_if).values(**values)).rowcount
        session.commit()
        return bool(changed)


def refuse(handoff_id: int, me: StaffSession) -> None:
    """Say why it can't be changed. Nothing is wrong if it is already mine."""
    with Session(store.get_engine()) as session:
        row = session.get(Handoff, handoff_id)
        if not row:
            raise HTTPException(404, "They are no longer on the list.")
        if row.taken_by not in (None, me.staff_id):
            raise HTTPException(409, f"{session.get(store.Staff, row.taken_by).name} has already taken this one.")


@router.post("/handoffs/{handoff_id}/take", status_code=204)
def take(handoff_id: int, request: Request) -> None:
    me = signed_in(request)
    if not change(handoff_id, Handoff.status == "waiting", status="taken", taken_by=me.staff_id, taken_at=now()):
        refuse(handoff_id, me)
    log.info("handoff", action="take", handoff_id=handoff_id, staff_id=me.staff_id)


@router.post("/handoffs/{handoff_id}/release", status_code=204)
def release(handoff_id: int, request: Request) -> None:
    """Undo. They keep the time they have been waiting."""
    me = signed_in(request)
    if not change(handoff_id, Handoff.taken_by == me.staff_id, status="waiting", taken_by=None, taken_at=None):
        refuse(handoff_id, me)
    log.info("handoff", action="release", handoff_id=handoff_id, staff_id=me.staff_id)


# ---------- Live calls ----------

BOOKING = ["need", "id", "clinic", "time", "confirm", "done"]
PATHS = {
    "Booking": BOOKING,
    "Moving a visit": ["need", "id", "manage", "time", "confirm", "done"],
    "Changing a visit": ["need", "id", "manage", "time", "confirm", "done"],
    "Cancelling a visit": ["need", "id", "manage", "cancel", "gone"],
    "Question": ["need", "ask", "answer"],
    "New call": BOOKING,
}
STEPS = {
    "need": "Choosing what to do", "id": "Checking identity", "clinic": "Choosing a clinic", "time": "Choosing a time",
    "confirm": "Confirming a time", "done": "Finished", "manage": "Finding the visit", "cancel": "Confirming",
    "gone": "Finished", "ask": "Asking", "answer": "Answering",
}


def live_call(state: CallState) -> LiveCall:
    step = screen(state).step
    if step in ("ask", "answer"):
        what = "Question"
    elif step in ("cancel", "gone"):
        what = "Cancelling a visit"
    elif state.intent == "change_cancel":
        what = "Moving a visit" if step in ("time", "confirm", "done") else "Changing a visit"
    else:
        what = "Booking" if state.intent == "new_appointment" else "New call"
    path = PATHS[what]
    return LiveCall(
        what=what, step=STEPS.get(step, "Talking"), position=path.index(step) + 1 if step in path else 1, steps=len(path),
    )


@router.get("/live")
def live() -> list[LiveCall]:
    return [live_call(call.state) for call in calls.in_progress(LIVE_SECONDS)]
