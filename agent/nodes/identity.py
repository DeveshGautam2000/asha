"""Checking who the patient is, before anything about their visits."""

import re

from agent.config import get_settings
from agent.personal_details import read_details
from agent.prompts import ASK_IDENTITY, IDENTITY_INCOMPLETE, IDENTITY_NOT_FOUND
from agent.state import CallState, Message
from agent.tools import PatientQuery, find_patient

MAX_FAILED_ATTEMPTS = 2
WANTS_A_PERSON = re.compile(r"\b(person|human|staff|someone|somebody|representative)\b", re.I)


def ask_identity(state: CallState) -> dict:
    return {"awaiting": "identity", "messages": [Message(role="asha", text=ASK_IDENTITY)]}


def change_patient(state: CallState) -> dict:
    """Start again with someone else. Failed tries still count."""
    done = [f"{item} (for record {state.verified_patient_id})" for item in state.done]
    return {
        "verified_patient_id": None, "patient_name": None, "patient_phone": None, "specialty": None, "visit_reason": None,
        "candidate_slots": [], "chosen_slot": None, "booking_key": None, "target_appointment": None, "upcoming": [],
        "booked_visit": None, "done": done, "unclear_count": 0, **ask_identity(state),
    }


def check_identity(state: CallState) -> dict:
    text = state.messages[-1].text
    if WANTS_A_PERSON.search(text):
        return {"awaiting": None, "handoff_reason": "human_requested"}

    # Keep what we already heard, so a patient can give their name and date in two goes.
    name, birthdate = read_details(text, get_settings().today())
    name, birthdate = name or state.given_name, birthdate or state.given_birthdate
    problem = IDENTITY_INCOMPLETE
    if name and birthdate:
        if patient := find_patient(PatientQuery(name=name, birthdate=birthdate)):
            return {
                "awaiting": None, "verified_patient_id": patient.id, "patient_name": patient.name,
                "patient_phone": patient.phone,
                "given_name": None, "given_birthdate": None,
            }
        # Never say which part was wrong, or whether the name is known.
        problem = IDENTITY_NOT_FOUND

    attempts = state.verification_attempts + 1
    if attempts >= MAX_FAILED_ATTEMPTS:
        return {
            "awaiting": None, "verification_attempts": attempts, "handoff_reason": "verification_failed",
            "given_name": None, "given_birthdate": None,
        }
    return {
        "verification_attempts": attempts, "given_name": name, "given_birthdate": birthdate,
        "messages": [Message(role="asha", text=problem)],
    }
