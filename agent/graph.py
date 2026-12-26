"""The conversation graph. SPEC.md section 3 has the full call flow; each story adds its part.

The graph runs once per patient turn, and stops when it is the patient's turn again.
"""

from collections.abc import Callable

from langgraph.graph import END, START, StateGraph

from agent.config import get_settings
from agent.logs import log_turn, traced
from agent.nodes.greeting import greet
from agent.nodes.handoff import hand_off, stop_for_emergency
from agent.nodes.identity import ask_identity, check_identity
from agent.nodes.intent import clarify, next_request, understand
from agent.nodes.wrap_up import (
    ask_anything_else,
    ask_what_else,
    is_closing,
    is_only_yes,
    not_built_yet,
    say_goodbye,
)
from agent.personal_details import read_details
from agent.safety import is_emergency
from agent.state import CallState, Message

# What handles each kind of request. Epic 3 replaces the stand-ins.
BRANCHES: dict[str, Callable[[CallState], dict]] = {
    "new_appointment": not_built_yet,
    "change_cancel": not_built_yet,
    "faq": not_built_yet,
}
NEEDS_IDENTITY = ("new_appointment", "change_cancel")


def first_step(state: CallState) -> str:
    if not state.messages:
        return "greet"
    if is_emergency(state.messages[-1].text):  # always first
        return "stop_for_emergency"
    if state.awaiting == "identity":
        return "check_identity"
    if state.asked_anything_else:
        text = state.messages[-1].text
        if is_closing(text):
            return "say_goodbye"
        if is_only_yes(text):
            return "ask_what_else"
    return "understand"


def after_understand(state: CallState) -> str:
    if state.handoff_reason == "emergency":
        return "stop_for_emergency"
    if state.handoff_reason:
        return "hand_off"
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
        return "hand_off"
    if state.awaiting:
        return END
    return "next_request" if state.pending_requests else "ask_anything_else"


def build_graph(branches: dict[str, Callable[[CallState], dict]] = BRANCHES):
    graph = StateGraph(CallState)
    for node in (
        greet, understand, clarify, next_request, ask_identity, check_identity,
        ask_anything_else, ask_what_else, say_goodbye, hand_off, stop_for_emergency,
    ):
        graph.add_node(node.__name__, traced(node.__name__, node))
    for intent, branch in branches.items():
        graph.add_node(intent, traced(intent, branch))
        graph.add_conditional_edges(intent, after_branch, ["next_request", "ask_anything_else", "hand_off", END])

    graph.add_conditional_edges(
        START, first_step,
        ["greet", "stop_for_emergency", "check_identity", "say_goodbye", "ask_what_else", "understand"],
    )
    graph.add_conditional_edges("understand", after_understand, ["next_request", "clarify", "hand_off", "stop_for_emergency"])
    graph.add_conditional_edges("next_request", after_next_request, ["ask_identity", *branches, "hand_off"])
    graph.add_conditional_edges("check_identity", after_check_identity, [*branches, "hand_off", END])
    for node in (
        "greet", "clarify", "ask_identity", "ask_anything_else", "ask_what_else", "say_goodbye", "hand_off",
        "stop_for_emergency",
    ):
        graph.add_edge(node, END)
    return graph.compile()


graph = build_graph()


def names_in(state: CallState) -> set[str]:
    """Names the patient may have just given, so the logs can mask them."""
    names = {state.given_name}
    if state.messages:
        names.add(read_details(state.messages[-1].text, get_settings().today())[0])
    full_names = {name for name in names if name}
    return full_names | {word for name in full_names for word in name.split() if len(word) > 2}


def run(state: CallState, graph) -> CallState:
    with log_turn(state, names_in(state) if state.awaiting == "identity" else set()) as finish:
        after = CallState.model_validate(graph.invoke(state))
        finish(after)
        return after


def start_call(call_id: str) -> CallState:
    """Begin a call: Asha greets the patient."""
    return run(CallState(call_id=call_id), graph)


def take_turn(state: CallState, text: str, graph=graph) -> CallState:
    """Return the call after the patient says something. `state` itself is left as it was."""
    if state.ended and (state.handoff_reason == "emergency" or not is_emergency(text)):
        return state
    said = Message(role="patient", text=text)
    return run(state.model_copy(update={"messages": [*state.messages, said]}), graph)
