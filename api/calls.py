"""The calls in progress, kept in memory. Restarting the server forgets them."""

from dataclasses import dataclass, field
from threading import Lock

from agent.graph import start_call, take_turn
from agent.state import CallState

MAX_CALLS = 500


@dataclass
class Call:
    state: CallState
    lock: Lock = field(default_factory=Lock)  # one message at a time


calls: dict[str, Call] = {}
calls_lock = Lock()


def start(call_id: str) -> CallState:
    call = Call(start_call(call_id))
    with calls_lock:
        calls.pop(call_id, None)
        while len(calls) >= MAX_CALLS:
            del calls[next(iter(calls))]
        calls[call_id] = call
    return call.state


def current(call_id: str) -> CallState:
    return calls[call_id].state


def reply(call_id: str, text: str, slot_id: int | None) -> CallState:
    if call_id not in calls:
        start(call_id)
    call = calls[call_id]
    with call.lock:
        # If this fails, the call stays as it was, so the patient can safely try again.
        call.state = take_turn(call.state, text, slot_id=slot_id)
        return call.state
