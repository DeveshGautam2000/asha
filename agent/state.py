"""The state of one call, shared by every node in the conversation graph."""

import operator
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, model_validator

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


class Request(BaseModel):
    """One thing the patient asked for."""

    model_config = ConfigDict(extra="forbid")

    intent: Intent
    text: str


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
    Never write it to a log; see agent/logs.py for what is logged.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True, hide_input_in_errors=True)

    call_id: str = Field(min_length=1)
    # Nodes return only their new messages; LangGraph adds them to the end.
    messages: Annotated[list[Message], operator.add] = []
    intent: Intent | None = None  # of the request being handled now
    request_text: str | None = None
    pending_requests: list[Request] = []  # still to handle, in order
    unclear_count: int = Field(default=0, ge=0)  # unclear messages in a row
    awaiting: Literal["identity"] | None = None  # the question the patient's next message answers
    given_name: str | None = None  # kept only until the patient is verified
    given_birthdate: date | None = None
    verified_patient_id: int | None = None
    verification_attempts: int = Field(default=0, ge=0)  # failed ones
    specialty: Specialty | None = None
    candidate_slots: list[Slot] = []
    chosen_slot: Slot | None = None
    target_appointment: Appointment | None = None
    handoff_reason: HandoffReason | None = None
    asked_anything_else: bool = False  # since the last request was finished
    ended: bool = False

    @model_validator(mode="after")
    def ask_before_ending(self) -> "CallState":
        """Only a handoff may end a call without asking if anything else is needed."""
        if self.ended and not (self.asked_anything_else or self.handoff_reason):
            raise ValueError("The call can't end before asking if anything else is needed")
        return self
