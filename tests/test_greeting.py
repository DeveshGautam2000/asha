import re

from agent.graph import start_call
from agent.prompts import GREETING
from agent.state import CallState, Message


def test_greeting_is_the_agreed_text():
    assert GREETING == "Hi, I'm Asha, the clinic's automated assistant. How can I help today?"


def test_greeting_is_short_says_it_is_automated_and_asks_how_to_help():
    sentences = [part for part in re.split(r"(?<=[.?!])\s+", GREETING) if part]
    assert len(sentences) <= 2
    assert all(len(sentence.split()) <= 20 for sentence in sentences)
    assert len(GREETING.split()) <= 20
    assert "automated" in GREETING
    assert "help" in sentences[-1] and sentences[-1].endswith("?")


def test_a_call_starts_with_only_the_greeting():
    assert start_call("abc") == CallState(call_id="abc", messages=[Message(role="asha", text=GREETING)])


def test_each_call_is_greeted_once():
    start_call("a")
    assert len(start_call("b").messages) == 1
    assert len(start_call("a").messages) == 1
