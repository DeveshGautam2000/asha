"""Turns a call into what the chat page shows. The shape is defined in SPEC.md section 9."""

from agent.prompts import ANYTHING_ELSE, ASK_QUESTION, CANT_READ, CANT_READ_NOTE
from agent.state import CallState
from agent.times import dated
from agent.tools import EHRError, clinician_week, list_appointments
from api.schemas import CallProgress, ChatResponse, Diary, DiaryBlock, Message, QuickReply, ToolCall, Visit

PERSON = "Talk to a person"
CHOICES = {
    "need": ["Book a visit", "Change or cancel", "Where do I park?", "Talk to a person"],
    "question": ["Where do I park?", "When are you open?", "What should I bring?", "Do you take my insurance?", PERSON],
    "identity": ["Maya Fernandes, 14 March 1988", "Talk to a person"],
    "specialty": ["Primary care", "Orthopedics", "Something else"],
    "visit_reason": ["Knee", "Back", "Shoulder", "Somewhere else"],
    "confirm": ["Yes", "No"],
    "change": ["Move it", "Cancel it"],
    "confirm_cancel": ["Yes", "No"],
    "book_instead": ["Yes", "No"],
    "anything_else": ["No, that's all", "Book a visit", "Change or cancel", "What should I bring?"],
}
# The rest have the same name on the page.
STEPS = {
    "question": "need",
    "visit_reason": "specialty", "time": "choose_time", "which_visit": "find_visit", "change": "change_visit",
    "confirm_cancel": "confirm", "book_instead": "anything_else",
}


def message(state: CallState) -> Message:
    """Everything Asha said since the patient last spoke: the first line large, the rest as the note."""
    lines = []
    for said in reversed(state.messages):
        if said.role == "patient":
            break
        lines = [said.text, *([said.note] if said.note else []), *lines]
    return Message(text=lines[0], note=" ".join(lines[1:]) or None)


def question(state: CallState) -> str:
    """What the patient is being asked."""
    if state.ended:
        return "staff" if state.handoff_reason else "ended"
    if state.awaiting:
        return state.awaiting
    return {ANYTHING_ELSE: "anything_else", ASK_QUESTION: "question"}.get(state.messages[-1].text, "need")


def quick_replies(state: CallState) -> list[QuickReply]:
    if state.awaiting == "time":
        times = [QuickReply(label=dated(slot.start), slot_id=str(slot.id)) for slot in state.candidate_slots]
        return [*times, QuickReply(label="None of these")]
    if state.awaiting == "which_visit":
        return [QuickReply(label=dated(visit.slot.start), slot_id=str(visit.slot.id)) for visit in state.upcoming]
    return [QuickReply(label=label) for label in CHOICES.get(question(state), [])]


def progress(state: CallState) -> CallProgress:
    asked = question(state)
    path = state.intent or "none"
    if state.handoff_reason:
        path = "human"
    elif asked in ("need", "question") or path == "unknown":
        path = "none"
    identity = "failed_once" if state.verification_attempts else "not_verified"
    return CallProgress(
        path=path,
        step=STEPS.get(asked, asked),
        identity="verified" if state.verified_patient_id is not None else identity,
        emergency=state.handoff_reason == "emergency",
        ended=state.ended,
    )


def diary(state: CallState) -> Diary | None:
    if state.diary is None or state.verified_patient_id is None or state.handoff_reason == "ehr_error":
        return None
    try:  # only once, so the picture never keeps the patient waiting
        week = clinician_week(state.diary.clinician_id, state.diary.week_start, tries=1)
        mine = {visit.slot.id for visit in list_appointments(state.verified_patient_id, tries=1)}
    except EHRError:
        return None  # Asha's answer still stands, so don't lose it over the picture beside it.

    offered = {slot.id for slot in state.candidate_slots} if state.awaiting == "time" else set()
    blocks = []
    for block in week.blocks:
        if block.id in mine:
            status = "mine"
        elif state.chosen_slot and block.id == state.chosen_slot.id:
            status = "held"
        elif block.status == "busy":
            status = "taken"
        elif block.id in offered:
            status = "open"
        else:
            continue  # free, but not on offer now
        blocks.append(DiaryBlock(
            start=block.start.isoformat(timespec="minutes"), minutes=block.minutes, status=status,
            slot_id=str(block.id) if status == "open" else None,
        ))
    return Diary(
        clinician=week.practitioner.name, specialty=week.practitioner.specialty,
        week_start=week.week_start.isoformat(), blocks=blocks,
    )


def booked_visit(state: CallState) -> Visit | None:
    """The visit just booked or moved, shown whenever Asha isn't in the middle of something."""
    if state.booked_visit is None or question(state) not in ("anything_else", "ended"):
        return None
    slot = state.booked_visit.slot
    return Visit(
        start=slot.start.isoformat(timespec="minutes"), minutes=slot.minutes, clinician=slot.clinician,
        specialty=slot.specialty,
    )


def show_unread(state: CallState, latency_ms: int) -> ChatResponse:
    """No model could read the message. The call is as it was before it, and every button still works."""
    response = show(state)
    response.message = Message(text=CANT_READ, note=CANT_READ_NOTE)
    if PERSON not in [reply.label for reply in response.quick_replies]:
        response.quick_replies.append(QuickReply(label=PERSON))
    response.tool_calls = [ToolCall(name="model", result="No answer", latency_ms=latency_ms)]
    return response


def show(state: CallState) -> ChatResponse:
    return ChatResponse(
        message=message(state),
        quick_replies=quick_replies(state),
        diary=diary(state),
        visit=booked_visit(state),
        state=progress(state),
        tool_calls=[ToolCall(**call.model_dump()) for call in state.tool_calls],
    )
