import pytest

from agent import tools
from agent.graph import start_call, take_turn
from agent.nodes import intent
from agent.prompts import ANYTHING_ELSE, GOODBYE

HANDOFF = "Connecting you to the front desk."

PARKING = "Parking is free in the garage next to the main entrance."
MAYA = "Maya Fernandes, 14 March 1988"


@pytest.fixture(autouse=True)
def model(client, monkeypatch):
    """Canned model replies, as lists of intents. With none left, the message is unclear."""
    monkeypatch.setattr(tools, "get_client", lambda: client)
    replies = []

    def ask(messages, answer):
        found = replies.pop(0) if replies else []
        return answer.model_validate({"emergency": False, "requests": [{"intent": i, "text": "Where do I park?"} for i in found]})

    monkeypatch.setattr(intent, "ask_json", ask)
    return replies


def talk(*turns, state=None):
    state = state or start_call("abc")
    for text in turns:
        state = take_turn(state, text)
    return state


@pytest.mark.parametrize("turns, reason", [
    (["Talk to a person"], "human_requested"),
    (["Where do I park?", "Talk to a person"], "human_requested"),
    (["Book a visit", "Talk to a person"], "human_requested"),
    (["purple", "still purple"], "repeated_unknown"),
    (["Book a visit", "Maya", "I don't remember"], "verification_failed"),
    (["Book a visit", "Maya Fernandes, 1/1/1990", "Maya Fernandes, 2/1/1990"], "verification_failed"),
])
def test_every_route_to_staff_says_so_and_ends_the_call(turns, reason):
    state = talk(*turns)
    assert state.handoff_reason == reason
    assert state.messages[-1].text == HANDOFF == "Connecting you to the front desk."
    assert [message.text for message in state.messages].count(HANDOFF) == 1
    assert state.ended
    assert state.awaiting is None


def test_a_handoff_does_not_ask_anything_else_or_say_goodbye():
    said = [message.text for message in talk("Talk to a person").messages]
    assert ANYTHING_ELSE not in said
    assert GOODBYE not in said


def test_waiting_requests_are_dropped(model):
    model.append(["human", "faq"])
    state = talk("get me a person, and where do I park?")
    assert state.pending_requests == []
    assert PARKING not in [message.text for message in state.messages]


def test_requests_before_asking_for_a_person_are_handled_first(model):
    model.append(["faq", "human"])
    state = talk("where do I park, and then get me a person")
    assert [message.text for message in state.messages[-2:]] == [PARKING, HANDOFF]


def test_requests_waiting_behind_a_failed_identity_check_are_dropped(model):
    model.append(["new_appointment", "faq"])
    state = talk("book, and where do I park?", "Maya", "I don't remember")
    assert (state.handoff_reason, state.pending_requests) == ("verification_failed", [])


def test_nothing_happens_after_a_handoff():
    state = talk("Talk to a person")
    assert talk("Book a visit", MAYA, state=state) == state


def test_one_unclear_message_or_failed_try_is_not_a_handoff():
    assert talk("purple").handoff_reason is None
    assert talk("Book a visit", "Maya").handoff_reason is None
    assert talk("Book a visit", "Maya", MAYA).handoff_reason is None
