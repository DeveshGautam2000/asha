"""Request and response models for /api/talk. The shape is defined in SPEC-V2.md section 5."""

from typing import Literal

from pydantic import BaseModel, Field

Step = Literal[
    "need", "id", "clinic", "time", "confirm", "done", "manage", "cancel", "gone", "ask", "answer", "staff", "sos",
]


class BackRequest(BaseModel):
    call_id: str = Field(min_length=1, max_length=64)
    turn: int | None = None  # the `turn` of the screen the patient was looking at


class TalkRequest(BaseModel):
    """One turn: something typed, or the id of a choice. Neither, to see the current step again."""

    call_id: str | None = Field(default=None, min_length=1, max_length=64)  # null to start a call
    turn: int | None = None
    text: str | None = Field(default=None, min_length=1, max_length=1000)
    choice: str | None = Field(default=None, min_length=1, max_length=64)
    from_visits: bool = False  # to start as the patient verified on My visits
    visit: int | None = None  # the one to move, from My visits


class Choice(BaseModel):
    id: str
    label: str
    hint: str | None = None


class OpenTime(BaseModel):
    id: str
    label: str


class Day(BaseModel):
    label: str
    slots: list[OpenTime]


Part = Literal["who", "clinic", "when"]


class VisitSoFar(BaseModel):
    who: str | None = None
    clinic: str | None = None
    doctor: str | None = None
    when: str | None = None
    can_change: list[Part] = []  # by sending the choice "change-who", and so on


class Said(BaseModel):
    who: Literal["Asha", "You"]
    text: str


class TalkResponse(BaseModel):
    call_id: str
    turn: int
    step: Step
    step_number: int | None
    done: str | None  # what was just finished, such as "You're booked"
    line: str
    help: str | None
    error: str | None  # why the last answer couldn't be used
    choices: list[Choice]
    days: list[Day]
    has_later: bool
    visit: VisitSoFar
    said: list[Said]  # the conversation so far
    can_type: bool
    can_go_back: bool
    ended: bool
