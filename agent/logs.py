"""One JSON log line per turn, without personal details.

What the patient typed is never logged, not even masked: a name can't always be recognised in free text.
As a second guard, every value that is logged has names, dates of birth and phone numbers masked.
"""

import logging
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import wraps
from time import perf_counter
from typing import Any

import structlog

from agent.personal_details import DATE_FORMATS, to_date
from agent.state import CallState
from agent.state import ToolCall as ToolCallRecord

HIDDEN = "[hidden]"
PRIVATE_KEYS = {
    "birthdate", "date_of_birth", "dob", "full_name", "given_birthdate", "given_name", "message", "messages", "name",
    "note", "patient_name", "patient_phone", "phone", "request_text", "text",
}
PRIVATE_URL_PARTS = re.compile(r"\b(name|birthdate|phone)=[^&\s'\"]*", re.I)
PHONE = re.compile(r"(?<![\w-])(?:\+?\d{1,3}[ .-]?)?(?:\(?\d{2,4}\)?[ .-]?)?\d{3}[ .-]?\d{4}(?![\w-])")


@dataclass
class Turn:
    """What happened while handling one message."""

    nodes: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    names: set[str] = field(default_factory=set)  # masked wherever they appear


@dataclass
class ToolCall:
    result: str | None = "ok"  # None leaves the call out of the log


current_turn: ContextVar[Turn | None] = ContextVar("current_turn", default=None)


# ---------- Masking ----------

def mask_dates(text: str) -> str:
    """Mask dates over a year old. Appointment times are recent, and useful in a log."""
    today = date.today()

    def mask(match: re.Match) -> str:
        year, month, day = match["year"], match["month"], match["day"]
        found = to_date(year, month, day, today) or (to_date(year, day, month, today) if month.isdigit() else None)
        return HIDDEN if found and found < today - timedelta(days=365) else match[0]

    for pattern in DATE_FORMATS:
        text = pattern.sub(mask, text)
    return text


def mask_text(text: str) -> str:
    text = PRIVATE_URL_PARTS.sub(rf"\1={HIDDEN}", text)
    turn = current_turn.get()
    for name in sorted(turn.names if turn else (), key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(name)}\b", HIDDEN, text, flags=re.I)
    return PHONE.sub(HIDDEN, mask_dates(text))


def mask(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, Mapping):
        return {key: HIDDEN if str(key).lower() in PRIVATE_KEYS and item else mask(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set):
        return [mask(item) for item in value]
    return mask_text(str(value))


def mask_event(logger: Any, method: str, event: Mapping[str, Any]) -> dict[str, Any]:
    return mask(event)


structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.format_exc_info,
        mask_event,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ],
    logger_factory=structlog.PrintLoggerFactory(),
)
log = structlog.get_logger()

# These log whole web addresses and messages, which contain names and dates of birth.
for library in ("httpx", "httpx2", "httpcore", "httpcore2", "openai"):
    logging.getLogger(library).setLevel(logging.WARNING)


# ---------- Recording ----------

def traced(name: str, node: Callable[[CallState], dict]) -> Callable[[CallState], dict]:
    """Note each time a graph node runs."""

    @wraps(node)
    def run(state: CallState) -> dict:
        if turn := current_turn.get():
            turn.nodes.append(name)
        return node(state)

    return run


@contextmanager
def tool_call(tool: str) -> Iterator[ToolCall]:
    """Time a call to another service. Set `result` to a short outcome without personal details."""
    call, started = ToolCall(), perf_counter()
    try:
        yield call
    except Exception as error:
        call.result = type(error).__name__
        raise
    finally:
        if (turn := current_turn.get()) and call.result is not None:
            latency_ms = round((perf_counter() - started) * 1000)
            turn.tool_calls.append({"tool": tool, "result": call.result, "latency_ms": latency_ms})


@contextmanager
def log_turn(state: CallState, names: set[str]) -> Iterator[Callable[[CallState], None]]:
    """Log one line for the turn, whether it works or fails.

    Call the yielded function with the new state. It also adds the turn's tool calls to that state.
    """
    turn, started, after = Turn(names=names), perf_counter(), state
    token = current_turn.set(turn)

    def finish(new_state: CallState) -> None:
        nonlocal after
        new_state.tool_calls = [
            ToolCallRecord(name=c["tool"], result=c["result"], latency_ms=c["latency_ms"]) for c in turn.tool_calls
        ]
        after = new_state

    def details() -> dict[str, Any]:
        return {
            "call_id": state.call_id,
            "nodes": turn.nodes,
            "intent": after.intent,
            "tool_calls": turn.tool_calls,
            "latency_ms": round((perf_counter() - started) * 1000),
        }

    try:
        yield finish
        log.info("turn", **details(), handoff_reason=after.handoff_reason, ended=after.ended)
    except Exception as error:
        # Only the kind of error: its message could quote the patient.
        log.error("turn_failed", **details(), error=type(error).__name__)
        raise
    finally:
        current_turn.reset(token)
