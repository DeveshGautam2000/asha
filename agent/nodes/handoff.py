"""Passing the call to staff. US-3.4 adds the summary and the team's name."""

from agent.prompts import EMERGENCY, EMERGENCY_NOTE, HANDOFF
from agent.state import CallState, Message


def hand_off(state: CallState) -> dict:
    """End the call. An earlier step has already set `handoff_reason`; staff take over anything still waiting."""
    return {
        "ended": True, "awaiting": None, "pending_requests": [],
        "messages": [Message(role="asha", text=HANDOFF)],
    }


def stop_for_emergency(state: CallState) -> dict:
    """Drop everything and send the patient to emergency services."""
    return {
        "handoff_reason": "emergency", "ended": True, "awaiting": None, "pending_requests": [],
        "candidate_slots": [], "chosen_slot": None,
        "messages": [Message(role="asha", text=EMERGENCY, note=EMERGENCY_NOTE)],
    }
