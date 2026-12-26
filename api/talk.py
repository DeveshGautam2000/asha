"""/api/talk: one turn of the conversation, and going back a step."""

from fastapi import APIRouter

from agent.llm import LLMError
from api import calls
from api.calls import Call
from api.schemas import BackRequest, TalkRequest, TalkResponse
from api.screens import CANT_READ, LOST, STEP_NUMBERS, chosen, conversation, screen

router = APIRouter(prefix="/api/talk")


def show(call: Call, error: str | None = None) -> TalkResponse:
    state = call.state
    shown = screen(state)
    return TalkResponse(
        **shown.model_dump(exclude={"error"}), error=error or (None if call.went_back else shown.error),
        call_id=state.call_id, turn=len(state.messages), step_number=STEP_NUMBERS.get(shown.step),
        has_later=shown.step == "time" and state.more_times is not None,
        visit=calls.visit(call), said=conversation(state),
        can_type=not state.ended and shown.step != "id", can_go_back=calls.can_go_back(call), ended=state.ended,
    )


def out_of_date(call: Call, turn: int | None) -> bool:
    """The answer was to an earlier screen: pressed twice, or sent again after a lost reply."""
    return turn is not None and turn != len(call.state.messages)


@router.post("")
def talk(request: TalkRequest) -> TalkResponse:
    call = calls.find(request.call_id) if request.call_id else calls.start()
    if call is None:
        return show(calls.start(), LOST)
    with call.lock:
        if out_of_date(call, request.turn):
            return show(call)
        if request.choice and request.choice.startswith("change-"):
            calls.change(call, request.choice.removeprefix("change-"))
            return show(call)
        if request.choice and call.state.handoff_reason == "emergency":
            calls.after_emergency(call, request.choice)
            return show(call)
        said = chosen(call.state, request.choice) if request.choice else (request.text, None)
        if said is None or said[0] is None:
            return show(call)
        try:
            calls.take(call, *said)
        except LLMError:  # already logged
            return show(call, CANT_READ)
        return show(call)


@router.post("/back")
def back(request: BackRequest) -> TalkResponse:
    call = calls.find(request.call_id)
    if call is None:
        return show(calls.start(), LOST)
    with call.lock:
        if not out_of_date(call, request.turn):
            calls.back(call)
        return show(call)
