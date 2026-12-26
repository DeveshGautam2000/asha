"""Request and response models for /chat. The shape is defined in SPEC.md section 9."""

from typing import Literal

from pydantic import BaseModel, Field


class ResetRequest(BaseModel):
    call_id: str = Field(min_length=1)


class ChatRequest(BaseModel):
    call_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    slot_id: str | None = Field(default=None, pattern=r"^\d{1,9}$")


class Message(BaseModel):
    text: str
    note: str | None = None


class QuickReply(BaseModel):
    label: str
    slot_id: str | None = None


class DiaryBlock(BaseModel):
    start: str
    minutes: int
    status: Literal["open", "taken", "held", "mine"]
    slot_id: str | None = None


class Diary(BaseModel):
    clinician: str
    specialty: str
    week_start: str
    blocks: list[DiaryBlock]


class Visit(BaseModel):
    start: str
    minutes: int
    clinician: str
    specialty: str


class CallProgress(BaseModel):
    path: str = "none"
    step: str = "need"
    identity: str = "not_verified"
    emergency: bool = False
    ended: bool = False


class ToolCall(BaseModel):
    name: str
    result: str
    latency_ms: int


class ChatResponse(BaseModel):
    message: Message
    quick_replies: list[QuickReply] = []
    diary: Diary | None = None
    visit: Visit | None = None
    state: CallProgress = CallProgress()
    tool_calls: list[ToolCall] = []
