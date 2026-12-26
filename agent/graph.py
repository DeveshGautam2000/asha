"""The conversation graph. SPEC.md section 3 has the full call flow; each story adds its part.

The graph runs once per patient turn, and stops when it is the patient's turn again.
"""

from typing import Literal

from langgraph.graph import END, START, StateGraph

from agent.nodes.greeting import greet
from agent.nodes.intent import clarify, next_request, understand
from agent.state import CallState, Message


def first_step(state: CallState) -> Literal["greet", "understand"]:
    return "understand" if state.messages else "greet"


def after_understand(state: CallState) -> Literal["next_request", "clarify", "__end__"]:
    if state.pending_requests:
        return "next_request"
    return END if state.handoff_reason else "clarify"  # US-2.6 adds the handoff


def build_graph():
    graph = StateGraph(CallState)
    graph.add_node("greet", greet)
    graph.add_node("understand", understand)
    graph.add_node("clarify", clarify)
    graph.add_node("next_request", next_request)
    graph.add_conditional_edges(START, first_step)
    graph.add_edge("greet", END)
    graph.add_conditional_edges("understand", after_understand)
    graph.add_edge("clarify", END)
    graph.add_edge("next_request", END)  # the branches (US-2.4, Epic 3) go here
    return graph.compile()


graph = build_graph()


def start_call(call_id: str) -> CallState:
    """Begin a call: Asha greets the patient."""
    return CallState.model_validate(graph.invoke(CallState(call_id=call_id)))


def take_turn(state: CallState, text: str) -> CallState:
    """Return the call after the patient says something. `state` itself is left as it was."""
    said = Message(role="patient", text=text)
    return CallState.model_validate(graph.invoke(state.model_copy(update={"messages": [*state.messages, said]})))
