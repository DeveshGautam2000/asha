"""The start of a call."""

from agent.prompts import GREETING
from agent.state import CallState, Message


def greet(state: CallState) -> dict:
    return {"messages": [Message(role="asha", text=GREETING)]}
