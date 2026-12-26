"""The calls in progress, kept in memory. Restarting the server forgets them."""

from dataclasses import dataclass, field
from threading import Lock
from time import monotonic, perf_counter
from uuid import uuid4

from agent.graph import start_call, take_turn
from agent.nodes.booking import start_booking
from agent.nodes.identity import change_patient
from agent.state import CallState, Message
from agent.times import full
from agent.tools import CLINIC_TOOLS
from api.schemas import VisitSoFar
from api.screens import NOT_EMERGENCY, PERSON, just_said, screen, visit_so_far

MAX_CALLS = 500
MAX_STEPS_BACK = 30


@dataclass
class Call:
    state: CallState
    earlier: list[CallState] = field(default_factory=list)  # one for each step the patient can go back to
    went_back: bool = False  # to this step, so what was wrong with the last answer no longer matters
    lock: Lock = field(default_factory=Lock)  # one message at a time
    last_used: float = field(default_factory=monotonic)
    reported: tuple[int, str | None] = (0, None)  # what the front desk has been told; see api/desk.py
    # For each reply, by its place in the messages: milliseconds spent thinking, and waiting for the clinic system
    timings: dict[int, tuple[int, int]] = field(default_factory=dict)
    recorded: int = 1  # how many messages api/history.py has saved. The greeting isn't


calls: dict[str, Call] = {}
calls_lock = Lock()


def start(patient_id: int | None = None, name: str | None = None, phone: str | None = None) -> Call:
    """Start a call, already verified for a patient who comes from My visits."""
    call_id = f"c_{uuid4().hex}"
    state = start_call(call_id)
    call = Call(state.model_copy(update={"verified_patient_id": patient_id, "patient_name": name, "patient_phone": phone}))
    with calls_lock:
        while len(calls) >= MAX_CALLS:
            del calls[next(iter(calls))]
        calls[call_id] = call
    return call


def find(call_id: str) -> Call | None:
    return calls.get(call_id)


def in_progress(max_idle_seconds: float) -> list[Call]:
    """Newest last. A patient who has gone quiet has probably left the page."""
    with calls_lock:
        everyone = list(calls.values())
    return [call for call in everyone if not call.state.ended and monotonic() - call.last_used <= max_idle_seconds]


def can_go_back(call: Call) -> bool:
    return bool(call.earlier) and not call.state.ended


def take(call: Call, text: str, slot_id: int | None) -> None:
    """The patient's turn. If this fails, the call stays as it was, so they can safely try again."""
    before = call.state
    started = perf_counter()
    after = take_turn(before, text, slot_id=slot_id)
    if after is not before:
        total = round((perf_counter() - started) * 1000)
        waiting = min(sum(tool.latency_ms for tool in after.tool_calls if tool.name in CLINIC_TOOLS), total)
        call.timings[len(before.messages) + 1] = (total - waiting, waiting)  # the first reply after what they said
    if changed_a_visit(before, after):
        call.earlier = []  # a saved change can't be undone by going back
    elif not same_step(before, after):
        call.earlier = [*call.earlier, before][-MAX_STEPS_BACK:]
    if after.verified_patient_id:  # nobody can go back into someone else's call
        call.earlier = [old for old in call.earlier if old.verified_patient_id in (None, after.verified_patient_id)]
    call.state, call.went_back = after, False


def move_visit(call: Call, visit_id: int) -> None:
    """Go straight to the times for one visit. If it has gone, stop at whatever Asha asks instead."""
    take(call, "Change or cancel a visit", None)
    if call.state.awaiting == "which_visit":
        if slot := next((visit.slot for visit in call.state.upcoming if visit.id == visit_id), None):
            take(call, full(slot.start), slot.id)
    if call.state.awaiting == "change" and call.state.target_appointment.id == visit_id:
        take(call, "Move it", None)


def changed_a_visit(before: CallState, after: CallState) -> bool:
    return any(not item.startswith("answered") for item in after.done[len(before.done):])


def same_step(before: CallState, after: CallState) -> bool:
    """Whether Asha is only asking the same thing again."""
    first, second = screen(before), screen(after)
    return (first.step, first.line, first.days, first.choices) == (second.step, second.line, second.days, second.choices)


def back(call: Call) -> None:
    if can_go_back(call):
        return_to_last_step(call, Message(role="patient", text="Back"))


def after_emergency(call: Call, choice: str) -> None:
    """The red screen's two ways on. Either way, the front desk keeps the alert."""
    if choice == NOT_EMERGENCY.id:
        return_to_last_step(call, Message(role="patient", text=NOT_EMERGENCY.label))
    elif choice == PERSON.id:
        return_to_last_step(call)
        take(call, PERSON.label, None)


def return_to_last_step(call: Call, *said: Message) -> None:
    *call.earlier, before = call.earlier
    now = call.state
    call.state = before.model_copy(update={
        # Everything said is kept for staff, and Asha asks the earlier question again.
        "messages": [*now.messages, *said, *just_said(before)],
        # Going back must not give anyone more tries at guessing a date of birth.
        "verification_attempts": max(now.verification_attempts, before.verification_attempts),
        "done": now.done,
        "alerts": now.alerts,
        "unclear_count": 0,
        "tool_calls": [],
    })
    call.went_back = True


def visit(call: Call) -> VisitSoFar:
    """For the panel. A handoff clears the visit, so then it shows what was known just before."""
    known = visit_so_far(call.state)
    if call.state.handoff_reason and call.earlier:
        last = call.earlier[-1]
        if last.verified_patient_id == call.state.verified_patient_id:  # never someone else's visit
            known = visit_so_far(last).model_copy(update={"who": known.who, "can_change": []})
    return known


def change(call: Call, part: str) -> None:
    """Go straight to a step in the panel. Whatever was chosen after it is cleared."""
    before = call.state
    if part not in visit_so_far(before).can_change:
        return
    if part == "when":
        return take(call, "Choose another time", None)
    if part == "who":
        said, update = "Change who the visit is for", change_patient(before)
    else:
        said, update = "Change the clinic", start_booking(before.model_copy(update={"request_text": None}))
    messages = [*before.messages, Message(role="patient", text=said), *update.pop("messages")]
    call.state = before.model_copy(update={**update, "messages": messages, "tool_calls": []})
    call.earlier, call.went_back = [*call.earlier, before][-MAX_STEPS_BACK:], False
