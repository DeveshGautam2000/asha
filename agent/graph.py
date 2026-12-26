"""The conversation graph. SPEC.md section 3 has the full call flow; each story adds its part."""

from langgraph.graph import END, START, StateGraph

from agent.nodes.greeting import greet
from agent.state import CallState


def build_graph():
    graph = StateGraph(CallState)
    graph.add_node("greet", greet)
    graph.add_edge(START, "greet")
    graph.add_edge("greet", END)
    return graph.compile()


graph = build_graph()


def start_call(call_id: str) -> CallState:
    """Begin a call: Asha greets the patient."""
    return CallState.model_validate(graph.invoke(CallState(call_id=call_id)))
