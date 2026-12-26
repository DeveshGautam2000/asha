import pytest

from agent import tools
from agent.graph import start_call, take_turn
from agent.nodes import intent
from agent.prompts import EMERGENCY, EMERGENCY_NOTE
from agent.safety import is_emergency

MAYA = "Maya Fernandes, 14 March 1988"

URGENT = [
    # Heart
    "I have chest pain", "Actually, I have CHEST PAINS!!", "my chest hurts", "my chest is really tight", "chest pian",
    "there's a pain in my chest", "pressure on my chest", "tightness across the chest", "I think I'm having a heart attack",
    # Breathing
    "I can't breathe", "I can\u2019t breathe", "i cant breath", "I cannot breathe properly", "he's not breathing",
    "I'm having trouble breathing", "difficulty breathing", "struggling to breathe", "shortness of breath",
    "I can't catch my breath", "she is choking", "my throat is closing up",
    # Stroke
    "I think my mum is having a stroke", "his face is drooping", "one side of my face is numb", "her speech is slurred",
    "I can't move my left arm", "my right side has gone numb", "I suddenly can't see",
    # Suicide and self-harm
    "I feel suicidal", "im sucidal", "I want to kill myself", "I want to die", "I don't want to live any more",
    "thinking about ending my life", "I've been cutting myself", "everyone would be better off dead",
    # Overdose and poisoning
    "I took an overdose", "my son overdosed", "I took too many pills", "she swallowed a bottle of sleeping pills",
    "he drank bleach",
    # Bleeding
    "I'm bleeding heavily", "bleeding a lot", "the bleeding won't stop", "I can't stop the bleeding", "heavy bleeding",
    "I've lost a lot of blood", "coughing up blood",
    # Collapse, or said outright
    "my dad passed out", "he's unconscious", "she won't wake up", "he is having a seizure", "this is an emergency",
    "it's a medical emergency", "call 911", "I need an ambulance", "I think I'm dying",
    # Missed by the first version
    "my chest is killing me", "chest feels like an elephant is on it", "severe chest discomfort", "having a heart atack",
    "my heart is racing and I feel faint", "I am not able to breathe", "my breathing is really bad",
    "my baby is turning blue", "wheezing and cant talk", "my mouth is drooping on one side",
    "my words are coming out wrong", "I've lost feeling in my left leg", "life isn't worth living",
    "I might do something to myself", "I wish I was dead", "I took 30 paracetamol", "I took twice my insulin dose",
    "blood won't stop coming out", "there is blood everywhere", "my cut is gushing blood",
    "he fainted and isn't responding",
    # Missed by the second version
    "ive got a stabbing feeling near my heart", "bad pain going down my left arm and jaw",
    "I feel like I'm drowning when I lie down", "can't get enough air", "I have the worst headache of my life",
    "I'm seeing double all of a sudden", "I want to end things", "I don't see the point in living",
    "my daughter ate a whole box of tablets", "I accidentally took my pills twice", "I've cut my wrist",
    "I'm soaked in blood", "my husband is on the floor and won't answer", "bee sting and my lips are swelling",
    "pregnant and bleeding", "my toddler swallowed a battery", "I was stabbed",
    # Unclear, so treated as urgent
    "my dad had a stroke last year", "no chest pain today",
    # Inside a longer message
    "Hi, I'd like to book a check-up for Tuesday because I've had chest pain since this morning",
]

EVERYDAY = [
    "I need a heart check-up", "Can I book a chest x-ray?", "I have a chest infection", "I need a blood test",
    "my blood pressure is high", "I'd like a blood pressure check and a chest scan", "lots of blood tests to book",
    "my knee hurts", "I have back pain", "a tight muscle in my shoulder", "I have a cold and a cough",
    "my gums bleed when I brush", "I want a breathing test for my asthma", "take a deep breath",
    "I'm dying to get this sorted", "I need to take my medicine list with me", "do I bring all my tablets?",
    "can you end my call", "cancel my visit", "I can't make it on Monday", "I can't move my appointment online",
    "I hurt my arm at the gym", "is there a side entrance?", "Where do I park?", "What time do you open?",
    "breaststroke hurts my shoulder", "I passed your building", "what number do I call after hours?",
    "do you have an emergency department?", "I need to update my emergency contact", "can I bring my breathing machine",
    "my heart medication review", "I had blood taken last week", "my foot is numb after sitting", "I feel sick",
    "I can't talk to my doctor online", "I take 10 tablets a day", "I've got the blues",
    "I need a repeat prescription", "my arm is in a cast", "I have a headache", "I want to end my subscription",
    "I'd like to see Dr Hale about my wrist", "can I take my tablets before the visit", "swollen ankle",
    "I want to give up smoking", "the front desk won't answer the phone",
    "the website is not responding", "is the air conditioning on", "I'm not moving house until March",
    MAYA, "Yes", "No, that's all", "Tue 10:00", "None of these", "Talk to a person", "",
]


@pytest.mark.parametrize("text", URGENT)
def test_urgent_messages_are_caught(text):
    assert is_emergency(text)


@pytest.mark.parametrize("text", EVERYDAY)
def test_everyday_messages_are_not(text):
    assert not is_emergency(text)


# In a call

@pytest.fixture
def no_model(client, monkeypatch):
    def refuse(*args):
        raise AssertionError("the model was used")

    monkeypatch.setattr(intent, "ask_json", refuse)
    monkeypatch.setattr(tools, "get_client", lambda: client)


@pytest.fixture(autouse=True)
def connect(request):
    """Only the tests that hold a conversation need the database."""
    if "text" not in request.fixturenames:
        request.getfixturevalue("no_model")


def talk(*turns):
    state = start_call("abc")
    for text in turns:
        state = take_turn(state, text)
    return state


@pytest.mark.parametrize("before", [
    [],
    ["Book a visit"],
    ["Book a visit", "Maya"],
    ["Book a visit", MAYA],
    ["Where do I park?"],
    ["Where do I park?", "No, that's all"],
    ["Talk to a person"],
], ids=["start", "identity", "second try", "verified", "anything else", "after goodbye", "after handoff"])
def test_an_emergency_stops_the_call_at_any_point(before):
    state = talk(*before, "Actually, I have chest pain")
    assert (state.messages[-1].text, state.messages[-1].note) == (EMERGENCY, EMERGENCY_NOTE)
    assert state.handoff_reason == "emergency"
    assert state.ended
    assert (state.awaiting, state.pending_requests, state.chosen_slot, state.candidate_slots) == (None, [], None, [])


def test_the_emergency_comes_before_other_requests_in_the_same_message():
    state = talk("Book a visit, I can't breathe")
    assert state.handoff_reason == "emergency"
    assert state.intent is None


def test_nothing_happens_after_an_emergency():
    state = talk("I have chest pain")
    assert take_turn(state, "Book a visit") == state
    assert take_turn(state, "I have chest pain") == state


def test_the_message_tells_the_patient_who_to_call():
    assert "local emergency number" in EMERGENCY
    assert len(f"{EMERGENCY} {EMERGENCY_NOTE}".split()) <= 30
