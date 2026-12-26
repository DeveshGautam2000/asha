"""The state of one call, shared by every node in the conversation graph."""

import operator
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime

Intent = Literal["new_appointment", "change_cancel", "faq", "human", "unknown"]
Specialty = Literal["primary_care", "orthopedics"]
HandoffReason = Literal[
    "human_requested",
    "other_specialty",
    "verification_failed",
    "repeated_unknown",
    "no_suitable_time",
    "low_faq_confidence",
    "medical_question",
    "ehr_error",
    "emergency",
]


class Message(BaseModel):
    role: Literal["patient", "asha"]
    text: str
    note: str | None = None  # Asha's optional smaller second line


class Slot(BaseModel):
    id: int
    start: NaiveDatetime  # clinic local time
    minutes: int
    clinician: str
    specialty: Specialty


class Appointment(BaseModel):
    id: int
    slot: Slot


class CallState(BaseModel):
    """Everything known about a call.

    `model_dump_json()` includes what the patient said, so names and dates of birth.
    Redact it before writing it to a log (US-4.3).
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    call_id: str = Field(min_length=1)
    # Nodes return only their new messages; LangGraph adds them to the end.
    messages: Annotated[list[Message], operator.add] = []
    intent: Intent | None = None
    verified_patient_id: int | None = None
    verification_attempts: int = Field(default=0, ge=0)  # failed ones
    specialty: Specialty | None = None
    candidate_slots: list[Slot] = []
    chosen_slot: Slot | None = None
    target_appointment: Appointment | None = None
    handoff_reason: HandoffReason | None = None
    ended: bool = False
