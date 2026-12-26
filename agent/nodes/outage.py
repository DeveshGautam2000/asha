"""When the patient record system still doesn't answer after the retries, staff take over."""

from collections.abc import Callable
from functools import wraps

from agent.state import CallState
from agent.tools import EHRError


def system_failed(error: EHRError, change: str | None = None) -> dict:
    """`change` is what was being saved. Unless it was refused, staff must check whether it was made."""
    return {
        "awaiting": None, "handoff_reason": "ehr_error", "unconfirmed": None if error.refused else change,
        "given_name": None, "given_birthdate": None,
    }


def or_staff(step: Callable[[CallState], dict]) -> Callable[[CallState], dict]:
    """Hand off instead of failing. The call keeps everything done before this step."""

    @wraps(step)
    def run(state: CallState) -> dict:
        try:
            return step(state)
        except EHRError as error:
            return system_failed(error)

    return run
