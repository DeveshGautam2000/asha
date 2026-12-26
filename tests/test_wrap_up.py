import pytest
from pydantic import ValidationError

from agent import tools
from agent.graph import build_graph, start_call, take_turn
from agent.nodes import intent
from agent.nodes.wrap_up import say_goodbye
from agent.prompts import ANYTHING_ELSE, CLARIFY_NEED, GOODBYE, WHAT_ELSE
from agent.state import CallState, Message

HANDOFF = "Connecting you to the front desk."

MAYA = "Maya Fernandes, 14 March 1988"


def branch(text, **update):
    return lambda state: {"messages": [Message(role="asha", text=text)], **update}


GRAPH = build_graph({"new_appointment": branch("Booked."), "change_cancel": branch("Moved."), "faq": branch("Free parking.")})


@pytest.fixture(autouse=True)
def model(client, monkeypatch):
    """Canned model replies, as lists of intents. Fails if the model is asked more often than expected."""
    monkeypatch.setattr(tools, "get_client", lambda: client)
    replies = []

    def ask(messages, answer):
        assert replies, f"The model was asked about {messages[-1]['content']!r}"
        return answer.model_validate({"emergency": False, "requests": [{"intent": i, "text": i} for i in replies.pop(0)]})

    monkeypatch.setattr(intent, "ask_json", ask)
    return replies


def talk(*turns, state=None, graph=GRAPH):
    state = state or start_call("abc")
    for text in turns:
        state = take_turn(state, text, graph)
    return state


def last_lines(state):
    """What Asha said since the patient last spoke."""
    lines = []
    for message in reversed(state.messages):
        if message.role == "patient":
            break
        lines.insert(0, message.text)
    return lines


@pytest.mark.parametrize("turns, result", [
    (["Where do I park?"], "Free parking."),
    (["Book a visit", MAYA], "Booked."),
    (["Change or cancel", MAYA], "Moved."),
])
def test_every_branch_ends_by_asking_if_anything_else_is_needed(turns, result):
    state = talk(*turns)
    assert last_lines(state) == [result, ANYTHING_ELSE]
    assert state.asked_anything_else
    assert not state.ended


@pytest.mark.parametrize("text", [
    "No, that's all", "no", "Nope", "No thanks!", "nothing else, thank you", "That\u2019s it.", "I'm good, thanks",
    "ok thanks, bye", "Thank you very much",
])
def test_no_says_goodbye_and_ends_the_call(text):
    state = talk("Where do I park?", text)
    assert last_lines(state) == [GOODBYE]
    assert state.ended


@pytest.mark.parametrize("text", ["Yes", "yes please", "Yeah, one more thing", "Sure"])
def test_only_yes_asks_what_they_need(text):
    state = talk("Where do I park?", text)
    assert last_lines(state) == [WHAT_ELSE]
    assert not state.ended


@pytest.mark.parametrize("text, found", [
    ("Yes, I want to book a visit", "new_appointment"),
    ("No, I need to cancel my visit", "change_cancel"),
    ("ok what are your hours", "faq"),
])
def test_a_new_request_goes_back_to_working_out_the_need(model, text, found):
    model.append([found])
    state = talk("Where do I park?", text)
    assert state.intent == found
    assert not state.ended


def test_several_requests_in_one_call_verify_only_once():
    state = talk("Book a visit", MAYA, "Where do I park?", "Change or cancel")
    assert last_lines(state) == ["Moved.", ANYTHING_ELSE]
    assert [message.text for message in state.messages].count(ANYTHING_ELSE) == 3
    assert talk("no", state=state).ended


def test_waiting_requests_are_handled_before_asking(model):
    model.append(["new_appointment", "faq"])
    state = talk("book, and where do I park?", MAYA)
    assert last_lines(state) == ["Booked.", "Free parking.", ANYTHING_ELSE]


def test_changing_their_mind_after_yes(model):
    assert talk("Where do I park?", "yes", "no, nothing").ended


def test_no_after_an_unclear_reply_still_ends_the_call(model):
    model.append([])
    state = talk("Where do I park?", "purple")
    assert last_lines(state) == [CLARIFY_NEED]
    assert talk("no thanks", state=state).ended


def test_no_or_bye_at_the_start_does_not_end_the_call(model):
    model.append([])
    state = talk("no")
    assert last_lines(state) == [CLARIFY_NEED]
    assert not state.ended


def test_the_question_must_be_asked_again_for_each_request():
    asked = talk("Where do I park?")
    waiting = talk("Book a visit", state=asked)
    assert asked.asked_anything_else and not waiting.asked_anything_else


def test_goodbye_is_impossible_without_asking_first():
    state = CallState(call_id="abc")
    with pytest.raises(ValidationError):
        CallState.model_validate({**state.model_dump(), **say_goodbye(state)})
    skips = build_graph({"new_appointment": branch("x"), "change_cancel": branch("x"), "faq": branch("Bye.", ended=True, awaiting="identity")})
    with pytest.raises(ValidationError, match="anything else"):
        talk("Where do I park?", graph=skips)


def test_a_branch_can_hand_off_or_ask_the_patient_something():
    hands_off = build_graph({"new_appointment": branch("x"), "change_cancel": branch("x"), "faq": branch("Staff.", handoff_reason="low_faq_confidence")})
    assert last_lines(talk("Where do I park?", graph=hands_off)) == ["Staff.", HANDOFF]
    asks = build_graph({"new_appointment": branch("x"), "change_cancel": branch("x"), "faq": branch("Which one?", awaiting="identity")})
    assert last_lines(talk("Where do I park?", graph=asks)) == ["Which one?"]


def test_nothing_happens_after_the_call_ends():
    state = talk("Where do I park?", "no")
    assert talk("Book a visit", state=state) == state
