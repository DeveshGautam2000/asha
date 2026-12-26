"""Passing the call to staff. US-3.4 adds the summary."""

from agent.prompts import EMERGENCY, EMERGENCY_NOTE, HANDOFF, HANDOFF_NOTES, HANDOFF_RIGHT_TEAM, NOT_VERIFIED_NOTE
from agent.state import CallState, Message


def hand_off(state: CallState) -> dict:
    """End the call. An earlier step has already set `handoff_reason`; staff take over anything still waiting."""
    reason = state.handoff_reason
    note = HANDOFF_NOTES.get(reason)
    if reason == "human_requested" and state.verified_patient_id is None:
        note = NOT_VERIFIED_NOTE
    text = HANDOFF_RIGHT_TEAM if reason == "other_specialty" else HANDOFF
    return {
        "ended": True, "awaiting": None, "pending_requests": [], "candidate_slots": [], "chosen_slot": None,
        "messages": [Message(role="asha", text=text, note=note)],
    }


def stop_for_emergency(state: CallState) -> dict:
    """Drop everything and send the patient to emergency services."""
    return {
        "handoff_reason": "emergency", "ended": True, "awaiting": None, "pending_requests": [],
        "candidate_slots": [], "chosen_slot": None,
        "messages": [Message(role="asha", text=EMERGENCY, note=EMERGENCY_NOTE)],
    }
