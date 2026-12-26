"""The conversation graph. SPEC.md section 3 has the full call flow; each story adds its part.

The graph runs once per patient turn, and stops when it is the patient's turn again.
"""

from typing import Literal

from langgraph.graph import END, START, StateGraph

from agent.nodes.greeting import greet
from agent.nodes.identity import ask_identity, check_identity
from agent.nodes.intent import clarify, next_request, understand
from agent.state import CallState, Message


def first_step(state: CallState) -> Literal["greet", "check_identity", "understand"]:
    if not state.messages:
        return "greet"
    return "check_identity" if state.awaiting == "identity" else "understand"


def after_understand(state: CallState) -> Literal["next_request", "clarify", "__end__"]:
    if state.pending_requests:
        return "next_request"
    return END if state.handoff_reason else "clarify"  # US-2.6 adds the handoff


def after_next_request(state: CallState) -> Literal["ask_identity", "__end__"]:
    about_visits = state.intent in ("new_appointment", "change_cancel")
    if about_visits and state.verified_patient_id is None:
        return "ask_identity"
    return END  # Epic 3 adds the branches


def build_graph():
    graph = StateGraph(CallState)
    graph.add_node("greet", greet)
    graph.add_node("understand", understand)
    graph.add_node("clarify", clarify)
    graph.add_node("next_request", next_request)
    graph.add_node("ask_identity", ask_identity)
    graph.add_node("check_identity", check_identity)
    graph.add_conditional_edges(START, first_step)
    graph.add_edge("greet", END)
    graph.add_conditional_edges("understand", after_understand)
    graph.add_edge("clarify", END)
    graph.add_conditional_edges("next_request", after_next_request)
    graph.add_edge("ask_identity", END)
    graph.add_edge("check_identity", END)  # Epic 3 adds the branches
    return graph.compile()


graph = build_graph()


def start_call(call_id: str) -> CallState:
    """Begin a call: Asha greets the patient."""
    return CallState.model_validate(graph.invoke(CallState(call_id=call_id)))


def take_turn(state: CallState, text: str) -> CallState:
    """Return the call after the patient says something. `state` itself is left as it was."""
    said = Message(role="patient", text=text)
    return CallState.model_validate(graph.invoke(state.model_copy(update={"messages": [*state.messages, said]})))
