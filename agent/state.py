"""The state of one call, shared by every node in the conversation graph."""

import operator
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, model_validator

Intent = Literal["new_appointment", "change_cancel", "faq", "medical", "human", "unknown"]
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
    clinician_id: int
    specialty: Specialty


class Appointment(BaseModel):
    id: int
    slot: Slot
    reason: str | None = None  # may be in the patient's words, so never logged


class Alert(BaseModel):
    """A possible emergency the front desk has been told about. Quotes the patient, so never logged."""

    team: str
    summary: str
    said: str


class ToolCall(BaseModel):
    """For the agent log. The result never includes personal details."""

    name: str
    result: str
    latency_ms: int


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
    # The question the patient's next message answers
    awaiting: Literal[
        "identity", "specialty", "visit_reason", "time", "confirm", "which_visit", "change", "confirm_cancel",
        "book_instead",
    ] | None = None
    given_name: str | None = None  # kept only until the patient is verified
    given_birthdate: date | None = None
    verified_patient_id: int | None = None
    patient_name: str | None = None  # from the record, once verified. Shown on the page, never logged
    patient_phone: str | None = None  # from the record too, for staff to call back. Never logged
    verification_attempts: int = Field(default=0, ge=0)  # failed ones
    specialty: Specialty | None = None
    visit_reason: str | None = None  # in the patient's words, so never logged
    candidate_slots: list[Slot] = []  # the times on offer
    search_from: NaiveDatetime | None = None  # where the search for those began
    more_times: Literal["later", "other_doctor"] | None = None  # what else there is, after those on offer
    seen_clinicians: list[int] = []  # doctors whose times didn't suit
    picked_slot_id: int | None = None  # the time selected on the page this turn
    chosen_slot: Slot | None = None
    booking_key: str | None = None  # stops one "yes" from booking twice
    upcoming: list[Appointment] = []  # the visits the patient can change
    target_appointment: Appointment | None = None  # the one being changed
    booked_visit: Appointment | None = None  # the last one booked or moved in this call, to show on the page
    done: list[str] = []  # what Asha has finished in this call, for the handoff summary
    unconfirmed: str | None = None  # a change that may or may not have been made, for staff to check
    handoff_reason: HandoffReason | None = None
    handoff_team: str | None = None
    handoff_summary: str | None = None  # for staff; quotes the patient, so never logged
    alerts: list[Alert] = []  # kept even if the patient says it wasn't an emergency
    asked_anything_else: bool = False  # since the last request was finished
    ended: bool = False
    tool_calls: list[ToolCall] = []  # during the last turn

    @model_validator(mode="after")
    def ask_before_ending(self) -> "CallState":
        """Only a handoff may end a call without asking if anything else is needed."""
        if self.ended and not (self.asked_anything_else or self.handoff_reason):
            raise ValueError("The call can't end before asking if anything else is needed")
        return self
