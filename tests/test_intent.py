import pytest

from agent.graph import start_call, take_turn
from agent.llm import LLMError
from agent.nodes import intent
from agent.nodes.intent import BUTTONS, FoundRequests, next_request
from agent.prompts import CLARIFY_NEED, EMERGENCY, EMERGENCY_NOTE, GREETING
from agent.safety import is_emergency
from agent.state import Message, Request
from api.screens import CHOICES


@pytest.fixture
def model(monkeypatch):
    """Canned model replies: each is a list of (intent, text). Records what the model was sent."""

    class Fake:
        def __init__(self):
            self.replies, self.asked = [], []

        def ask(self, messages, answer):
            self.asked.append(messages)
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return answer.model_validate({"emergency": False, "requests": [{"intent": i, "text": t} for i, t in reply]})

    fake = Fake()
    monkeypatch.setattr(intent, "ask_json", fake.ask)
    return fake


@pytest.fixture
def call():
    return start_call("abc")


@pytest.mark.parametrize("text, expected", [
    ("I've got a sore knee, can someone look at it?", "new_appointment"),
    ("I can't make it on Monday", "change_cancel"),
    ("Do you take my insurance?", "faq"),
])
def test_understands_the_patients_own_words(model, call, text, expected):
    model.replies = [[(expected, text)]]
    after = take_turn(call, text)
    assert (after.intent, after.request_text) == (expected, text)
    assert after.pending_requests == []
    assert after.handoff_reason is None
    assert after.messages[1] == Message(role="patient", text=text)


def test_only_the_last_line_and_the_reply_are_sent_to_the_model(model, call):
    model.replies = [[], [("faq", "parking")]]
    take_turn(take_turn(call, "My name is Maya"), "parking")
    assert [m["content"] for m in model.asked[0][1:]] == [GREETING, "My name is Maya"]
    assert [m["content"] for m in model.asked[1][1:]] == [CLARIFY_NEED, "parking"]


# Buttons

@pytest.mark.parametrize("text, expected", BUTTONS.items())
def test_buttons_do_not_use_the_model(model, call, text, expected):
    after = take_turn(call, f" {text.upper()} ")
    assert after.intent == expected
    assert model.asked == []


def test_every_button_that_makes_a_request_is_known():
    labels = {choice.label.lower() for step in ("need", "question", "gone", "answer") for choice in CHOICES[step]}
    assert labels - {"ask a question", "that's all, thanks", "yes, thanks"} <= set(BUTTONS)


# Unclear messages

@pytest.mark.parametrize("reply", [[], [("unknown", "purple")]])
def test_an_unclear_message_gets_one_question(model, call, reply):
    model.replies = [reply]
    after = take_turn(call, "purple")
    assert after.intent == "unknown"
    assert after.messages[-1].text == CLARIFY_NEED
    assert after.handoff_reason is None


def test_a_second_unclear_message_goes_to_staff(model, call):
    model.replies = [[], []]
    after = take_turn(take_turn(call, "purple"), "still purple")
    assert after.handoff_reason == "repeated_unknown"
    assert [m.text for m in after.messages].count(CLARIFY_NEED) == 1


def test_a_clear_message_resets_the_count(model, call):
    model.replies = [[], [("faq", "Where do I park?")], []]
    after = call
    for text in ("purple", "parking", "purple"):
        after = take_turn(after, text)
    assert after.unclear_count == 1
    assert after.handoff_reason is None


def test_asking_for_a_person_is_a_handoff(call):
    assert take_turn(call, "Talk to a person").handoff_reason == "human_requested"


# Several requests at once

def test_two_requests_are_queued_and_handled_in_order(model, call):
    model.replies = [[("new_appointment", "book a check-up"), ("faq", "where do I park")]]
    first = take_turn(call, "I'd like to book a check-up and where do I park")
    assert (first.intent, first.request_text) == ("new_appointment", "book a check-up")
    assert first.pending_requests == [Request(intent="faq", text="where do I park")]
    second = first.model_copy(update=next_request(first))
    assert (second.intent, second.request_text) == ("faq", "where do I park")
    assert second.pending_requests == []


def test_unclear_parts_are_ignored_when_something_is_clear(model, call):
    model.replies = [[("unknown", "well, um"), ("faq", "opening hours")]]
    after = take_turn(call, "well, um, opening hours")
    assert (after.intent, after.pending_requests, after.unclear_count) == ("faq", [], 0)


# Failures

def test_a_model_failure_leaves_the_call_as_it_was(model, call):
    model.replies = [LLMError("main: APITimeoutError"), [("faq", "parking")]]
    before = call.model_copy(deep=True)
    with pytest.raises(LLMError):
        take_turn(call, "parking")
    assert call == before
    assert take_turn(call, "parking").intent == "faq"


def test_the_model_can_only_answer_with_known_intents():
    schema = FoundRequests.model_json_schema()
    request = schema["$defs"]["Request"]
    assert request["properties"]["intent"]["enum"] == ["new_appointment", "change_cancel", "faq", "medical", "human", "unknown"]
    assert request["additionalProperties"] is schema["additionalProperties"] is False
    assert request["required"] == ["intent", "text"]
    assert schema["required"] == ["emergency", "requests"]


# Emergencies the fixed patterns miss

@pytest.mark.parametrize("requests", [[], [Request(intent="new_appointment", text="can I bring him in")]])
def test_the_model_can_stop_the_call_for_an_emergency(monkeypatch, call, requests):
    text = "my newborn is floppy, can I bring him in"
    assert not is_emergency(text)
    monkeypatch.setattr(intent, "ask_json", lambda messages, answer: FoundRequests(emergency=True, requests=requests))
    after = take_turn(call, text)
    assert (after.messages[-1].text, after.messages[-1].note) == (EMERGENCY, EMERGENCY_NOTE)
    assert (after.handoff_reason, after.ended, after.pending_requests) == ("emergency", True, [])


def test_the_fixed_patterns_do_not_wait_for_the_model(model, call):
    assert take_turn(call, "I have chest pain").handoff_reason == "emergency"
    assert model.asked == []
