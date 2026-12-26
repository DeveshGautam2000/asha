"""Working out what the patient needs."""

from pydantic import BaseModel, ConfigDict

from agent.llm import ask_json
from agent.prompts import CLARIFY_NEED, FIND_REQUESTS
from agent.state import CallState, Intent, Message, Request

# The chat page's suggested replies. Handled here, so they don't use up the model's daily limit.
BUTTONS: dict[str, Intent] = {
    "book a visit": "new_appointment",
    "change or cancel": "change_cancel",
    "where do i park?": "faq",
    "what should i bring?": "faq",
    "talk to a person": "human",
}


class FoundRequests(BaseModel):
    """The shape of the model's answer."""

    model_config = ConfigDict(extra="forbid")

    emergency: bool
    requests: list[Request]


def find_requests(state: CallState) -> FoundRequests:
    text = state.messages[-1].text
    if intent := BUTTONS.get(" ".join(text.lower().split())):
        return FoundRequests(emergency=False, requests=[Request(intent=intent, text=text)])
    messages = [{"role": "system", "content": FIND_REQUESTS}]
    # Asha's last line gives short replies their meaning. Nothing older is sent.
    if len(state.messages) > 1:
        messages.append({"role": "assistant", "content": state.messages[-2].text})
    messages.append({"role": "user", "content": text})
    return ask_json(messages, FoundRequests)


def understand(state: CallState) -> dict:
    """Queue what the patient asked for, in the order they said it."""
    found = find_requests(state)
    if found.emergency:  # one that the fixed patterns in agent/safety.py missed
        return {"handoff_reason": "emergency"}
    if requests := [request for request in found.requests if request.intent != "unknown"]:
        return {"pending_requests": state.pending_requests + requests, "unclear_count": 0}
    unclear_count = state.unclear_count + 1
    update = {"intent": "unknown", "request_text": None, "unclear_count": unclear_count}
    if unclear_count > 1:
        update["handoff_reason"] = "repeated_unknown"
    return update


def next_request(state: CallState) -> dict:
    """Take the next request from the queue."""
    request, *rest = state.pending_requests
    update = {
        "intent": request.intent, "request_text": request.text, "pending_requests": rest,
        "asked_anything_else": False,
    }
    if request.intent == "human":
        update["handoff_reason"] = "human_requested"
    return update


def clarify(state: CallState) -> dict:
    return {"messages": [Message(role="asha", text=CLARIFY_NEED)]}
