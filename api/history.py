"""The Calls page: every conversation, how long Asha took, and whether staff think it went well.

`record` runs after every turn of a call. The rest is for signed-in staff: api/staff.py guards these addresses.
"""

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from agent.logs import log
from agent.state import CallState
from agent.times import clock
from api import drafts, store
from api.calls import Call
from api.desk import LIVE_SECONDS, first_name, name_given, now
from api.screens import conversation, screen
from api.store import CallRecord, CallTurn

SLOW_MS = 2000


# ---------- Saving ----------

def record(call: Call) -> None:
    """Save what is new. A call counts from the patient's first answer, not from opening the page."""
    with call.lock:
        if len(call.state.messages) <= call.recorded:
            return
        try:
            save(call)
        except SQLAlchemyError as error:  # the patient carries on, and their next message tries again
            log.error("call_not_saved", call_id=call.state.call_id, error=type(error).__name__)
            return
        call.recorded = len(call.state.messages)


def save(call: Call) -> None:
    state, time = call.state, now()
    with Session(store.get_engine()) as session:
        row = session.get(CallRecord, state.call_id)
        if not row:
            row = CallRecord(id=state.call_id, identity="not checked", current_step="need", started_at=time, last_at=time)
        row.last_at = time
        row.ended_at = (row.ended_at or time) if state.ended else None
        row.current_step = screen(state).step
        # Always the person being helped now: two people can use one call, one after the other.
        row.patient_id = state.verified_patient_id
        row.name = state.patient_name or name_given(state) or row.name
        if state.verified_patient_id:
            row.identity = "confirmed"
        else:
            row.identity = "failed" if state.handoff_reason == "verification_failed" else "not checked"
        if state.intent and row.path[-1:] != [state.intent]:
            row.path = [*row.path, state.intent]
        row.done = list(state.done)
        row.outcome = outcome(state)
        row.handoff_reason = state.handoff_reason or ("emergency" if state.alerts else None)
        session.add(row)
        session.flush()
        for number, line in enumerate(conversation(state)[call.recorded:], call.recorded):
            think, tool = call.timings.get(number, (None, None))
            session.add(CallTurn(
                call_id=row.id, speaker="asha" if line.who == "Asha" else "patient", text=line.text,
                think_ms=think, tool_ms=tool, created_at=time,
            ))
        session.commit()


def outcome(state: CallState) -> str | None:
    if state.alerts:
        return "emergency"
    if state.handoff_reason:
        return "handed_off"
    results = [item.split()[0] for item in state.done]
    return next((result for result in reversed(results) if result != "answered"), results[-1] if results else None)


# ---------- For staff ----------

class CallLine(BaseModel):
    id: str
    at: str
    name: str
    result: str
    length: str
    sent_to_staff: bool


class Turn(BaseModel):
    who: str
    text: str
    is_asha: bool
    think_ms: int | None
    tool_ms: int | None


class OneCall(BaseModel):
    id: str
    title: str
    about: str
    turns: list[Turn]
    live: bool
    rating: Literal["good", "bad"] | None


class Rating(BaseModel):
    rating: Literal["good", "bad"]


class Rated(BaseModel):
    note: str


RESULTS = {
    "booked": ("Booked a visit", "{} booked a visit"),
    "moved": ("Moved a visit", "{} moved a visit"),
    "cancelled": ("Cancelled a visit", "{} cancelled a visit"),
    "answered": ("Asked a question", "{} asked a question"),
}
SENT_TO_STAFF = {
    "emergency": ("Emergency", "{} may have had an emergency"),
    "human_requested": ("Asked for a person", "{} asked for a person"),
    "other_specialty": ("Other specialty", "{} needed another specialty"),
    "verification_failed": ("Not verified", "Asha couldn't confirm {}"),
    "repeated_unknown": ("Not understood", "Asha didn't understand {}"),
    "no_suitable_time": ("No time suited", "No time suited {}"),
    "low_faq_confidence": ("No answer", "Asha couldn't answer {}"),
    "medical_question": ("Medical question", "{} asked a medical question"),
    "ehr_error": ("Clinic system down", "The clinic system stopped answering"),
}
IDENTITY = {
    "confirmed": "Identity confirmed.", "failed": "Identity check failed twice, so no visit details were shared.",
    "not checked": "No identity check was completed.",
}


def is_live(row: CallRecord) -> bool:
    return row.ended_at is None and now() - row.last_at <= timedelta(seconds=LIVE_SECONDS)


def words_for(row: CallRecord) -> tuple[str, str]:
    """The result for the list, and the title."""
    name = first_name(row.name) or "a caller"
    if row.outcome in ("emergency", "handed_off"):
        result, title = SENT_TO_STAFF["emergency" if row.outcome == "emergency" else row.handoff_reason]
        result += ", sent to staff"
    elif row.outcome:
        result, title = RESULTS[row.outcome]
    elif is_live(row):
        result, title = "Still talking", "{} is talking to Asha now"
    else:
        result, title = "Left before finishing", "{} left before finishing"
    title = title.format(name)
    return result, title[0].upper() + title[1:]


def length(row: CallRecord) -> str:
    seconds = int((row.last_at - row.started_at).total_seconds())
    return f"{seconds // 60}:{seconds % 60:02d}"


def find(session: Session, call_id: str) -> CallRecord:
    if row := session.get(CallRecord, call_id):
        return row
    raise HTTPException(404, "That call isn't saved.")


def turns_of(session: Session, call_id: str) -> list[CallTurn]:
    return list(session.exec(select(CallTurn).where(CallTurn.call_id == call_id).order_by(col(CallTurn.id))))


router = APIRouter(prefix="/api/staff/calls")


@router.get("")
def todays_calls() -> list[CallLine]:
    """The latest first."""
    midnight = now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    query = select(CallRecord).where(CallRecord.started_at >= midnight).order_by(col(CallRecord.started_at).desc())
    with Session(store.get_engine()) as session:
        return [
            CallLine(
                id=row.id, at=clock(row.started_at.astimezone()), name=row.name or "Unknown caller",
                result=words_for(row)[0], length=length(row), sent_to_staff=row.outcome in ("emergency", "handed_off"),
            )
            for row in session.exec(query)
        ]


@router.get("/{call_id}")
def one_call(call_id: str) -> OneCall:
    with Session(store.get_engine()) as session:
        row, turns = find(session, call_id), turns_of(session, call_id)
        # If they changed who the visit is for, one name would be wrong for some lines.
        several = any(turn.speaker == "patient" and turn.text == drafts.CHANGED_WHO for turn in turns)
        patient = "Caller" if several else first_name(row.name) or "Caller"
        start: datetime = row.started_at.astimezone()
        about = [f"{start:%a} {start.day} {start:%b} at {clock(start)} {start:%p}.", IDENTITY[row.identity]]
        if any((turn.tool_ms or 0) >= SLOW_MS for turn in turns):
            about.append("The clinic system was slow.")
        return OneCall(
            id=row.id, title=words_for(row)[1], about=" ".join(about), live=is_live(row), rating=row.rating,
            turns=[
                Turn(
                    who="Asha" if turn.speaker == "asha" else patient, text=turn.text, is_asha=turn.speaker == "asha",
                    think_ms=turn.think_ms, tool_ms=turn.tool_ms,
                )
                for turn in turns
            ],
        )


@router.put("/{call_id}/rating")
def rate(call_id: str, given: Rating) -> Rated:
    with Session(store.get_engine()) as session:
        row = find(session, call_id)
        if is_live(row):
            raise HTTPException(409, "This call isn't finished yet.")
        note = "Saved."
        if given.rating == "bad":
            try:
                drafts.write(row, turns_of(session, call_id))
            except OSError as error:
                log.error("draft_not_saved", call_id=call_id, error=type(error).__name__)
                raise HTTPException(500, "Sorry, the test couldn't be saved. Please try again.") from None
            note = "Saved as a draft test. It won't run until someone reviews it."
        elif row.rating == "bad":
            note = "Saved. The draft test is still there, in case someone has worked on it."
        row.rating = given.rating
        session.add(row)
        session.commit()
    log.info("call_rated", call_id=call_id, rating=given.rating)
    return Rated(note=note)
