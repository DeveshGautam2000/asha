"""The conversation graph. SPEC.md section 3 has the full call flow; each story adds its part.

The graph runs once per patient turn, and stops when it is the patient's turn again.
"""

from collections.abc import Callable

from langgraph.graph import END, START, StateGraph

from agent.config import get_settings
from agent.logs import log_turn, tool_call, traced
from agent.nodes.booking import hear_confirmation, hear_specialty, hear_time, hear_visit_reason, start_booking
from agent.nodes.changing import (
    hear_book_instead,
    hear_cancel_confirmation,
    hear_change,
    hear_which_visit,
    start_change,
)
from agent.nodes.faq import answer_question
from agent.nodes.greeting import greet
from agent.nodes.handoff import hand_off, stop_for_emergency
from agent.nodes.identity import ask_identity, check_identity
from agent.nodes.intent import ask_question, clarify, is_question_button, next_request, understand
from agent.nodes.outage import or_staff
from agent.nodes.wrap_up import (
    ask_anything_else,
    ask_what_else,
    is_closing,
    is_only_yes,
    say_goodbye,
)
from agent.personal_details import read_details
from agent.safety import is_emergency
from agent.state import CallState, Message

# What handles each kind of request.
BRANCHES: dict[str, Callable[[CallState], dict]] = {
    "new_appointment": start_booking,
    "change_cancel": start_change,
    "faq": answer_question,
}
# What hears the answer to each question asked inside a branch.
ANSWERS: dict[str, Callable[[CallState], dict]] = {
    "specialty": hear_specialty,
    "visit_reason": hear_visit_reason,
    "time": hear_time,
    "confirm": hear_confirmation,
    "which_visit": hear_which_visit,
    "change": hear_change,
    "confirm_cancel": hear_cancel_confirmation,
    "book_instead": hear_book_instead,
}
NEEDS_IDENTITY = ("new_appointment", "change_cancel")


def first_step(state: CallState) -> str:
    if not state.messages:
        return "greet"
    with tool_call("emergency_check") as check:  # always first
        urgent = is_emergency(state.messages[-1].text)
        check.result = "Matched" if urgent else None
    if urgent:
        return "stop_for_emergency"
    if state.awaiting == "identity":
        return "check_identity"
    if state.awaiting:
        return ANSWERS[state.awaiting].__name__
    if is_question_button(state.messages[-1].text):
        return "ask_question"
    if state.asked_anything_else:
        text = state.messages[-1].text
        if is_closing(text):
            return "say_goodbye"
        if is_only_yes(text):
            return "ask_what_else"
    return "understand"


def handoff_step(state: CallState) -> str:
    return "stop_for_emergency" if state.handoff_reason == "emergency" else "hand_off"


def after_understand(state: CallState) -> str:
    if state.handoff_reason:
        return handoff_step(state)
    return "next_request" if state.pending_requests else "clarify"


def after_next_request(state: CallState) -> str:
    if state.handoff_reason:
        return "hand_off"
    if state.intent in NEEDS_IDENTITY and state.verified_patient_id is None:
        return "ask_identity"
    return state.intent


def after_check_identity(state: CallState) -> str:
    if state.handoff_reason:
        return "hand_off"
    return END if state.verified_patient_id is None else state.intent


def after_branch(state: CallState) -> str:
    """A branch is finished unless it handed off or asked the patient something."""
    if state.handoff_reason:
        return handoff_step(state)
    if state.awaiting:
        return END
    return "next_request" if state.pending_requests else "ask_anything_else"


def build_graph(branches: dict[str, Callable[[CallState], dict]] = BRANCHES):
    graph = StateGraph(CallState)
    for node in (
        greet, understand, clarify, ask_question, next_request, ask_identity, check_identity,
        ask_anything_else, ask_what_else, say_goodbye, hand_off, stop_for_emergency,
    ):
        graph.add_node(node.__name__, traced(node.__name__, or_staff(node)))
    steps = {**branches, **{answer.__name__: answer for answer in ANSWERS.values()}}
    for name, step in steps.items():
        graph.add_node(name, traced(name, or_staff(step)))
        graph.add_conditional_edges(
            name, after_branch, ["next_request", "ask_anything_else", "hand_off", "stop_for_emergency", END]
        )

    graph.add_conditional_edges(
        START, first_step,
        [
            "greet", "stop_for_emergency", "check_identity", "say_goodbye", "ask_what_else", "ask_question", "understand",
            *(answer.__name__ for answer in ANSWERS.values()),
        ],
    )
    graph.add_conditional_edges("understand", after_understand, ["next_request", "clarify", "hand_off", "stop_for_emergency"])
    graph.add_conditional_edges("next_request", after_next_request, ["ask_identity", *branches, "hand_off"])
    graph.add_conditional_edges("check_identity", after_check_identity, [*branches, "hand_off", END])
    for node in (
        "greet", "clarify", "ask_question", "ask_identity", "ask_anything_else", "ask_what_else", "say_goodbye", "hand_off",
        "stop_for_emergency",
    ):
        graph.add_edge(node, END)
    return graph.compile()


graph = build_graph()


def known_name(state: CallState) -> set[str]:
    return {state.patient_name} if state.patient_name else set()


def names_in(state: CallState) -> set[str]:
    """Names the patient may have just given, so the logs can mask them."""
    names = {state.given_name}
    if state.messages:
        names.add(read_details(state.messages[-1].text, get_settings().today())[0])
    full_names = {name for name in names if name}
    return full_names | {word for name in full_names for word in name.split() if len(word) > 2}


def run(state: CallState, graph) -> CallState:
    with log_turn(state, names_in(state) if state.awaiting == "identity" else known_name(state)) as finish:
        after = CallState.model_validate(graph.invoke(state))
        finish(after)
        return after


def start_call(call_id: str) -> CallState:
    """Begin a call: Asha greets the patient."""
    return run(CallState(call_id=call_id), graph)


def take_turn(state: CallState, text: str, graph=graph, slot_id: int | None = None) -> CallState:
    """Return the call after the patient says something, or selects a time. `state` itself is left as it was."""
    if state.ended and (state.handoff_reason == "emergency" or not is_emergency(text)):
        return state
    said = Message(role="patient", text=text)
    return run(state.model_copy(update={"messages": [*state.messages, said], "picked_slot_id": slot_id}), graph)
