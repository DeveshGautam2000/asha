import re

import pytest

from agent import teams
from agent.graph import start_call, take_turn
from agent.nodes import booking, intent
from agent.nodes.booking import OTHER_SPECIALTY

MAYA = "Maya Fernandes, 14 March 1988"
NOTHING = "Nothing has been changed or booked."


@pytest.fixture(autouse=True)
def model(epic, monkeypatch):
    """Canned replies: lists of (intent, text) for requests. With none left, the message is unclear."""
    replies = []

    def ask(messages, answer):
        found = replies.pop(0) if replies else []
        return answer.model_validate({"emergency": False, "requests": [{"intent": i, "text": t} for i, t in found]})

    monkeypatch.setattr(intent, "ask_json", ask)
    return replies


def talk(*turns):
    state = start_call("abc")
    for text in turns:
        state = take_turn(state, text)
    assert state.ended and state.handoff_reason
    return state


@pytest.mark.parametrize("turns, summary", [
    (["Talk to a person"], f"Caller not verified. Asked for a person. {NOTHING}"),
    (["Book a visit", "Talk to a person"], f"Caller not verified. Wanted to book a visit, then asked for a person. {NOTHING}"),
    (["Book a visit", MAYA, "Orthopedics", "Knee", "Talk to a person"],
     f"Verified patient, record 1. Wanted to book an orthopedics visit about: Knee, then asked for a person. {NOTHING}"),
    (["Change or cancel", MAYA, "Talk to a person"],
     f"Verified patient, record 1. Wanted to change or cancel their visit on Mon 4 Jan at 3:00 PM, then asked for a person. {NOTHING}"),
    (["Book a visit", "Maya", "I don't remember"], f"Caller not verified after 2 tries. Wanted to book a visit. {NOTHING}"),
    (["Book a visit", MAYA, "Something else"],
     f"Verified patient, record 1. Wants a specialty Asha can't book, sent to the specialist referrals team. {NOTHING}"),
    (["Book a visit", MAYA, "Primary care", "None of these", "None of these"],
     f"Verified patient, record 1. Wants to book a primary care visit, but none of the open times suited. {NOTHING}"),
    (["purple", "still purple"], f'Caller not verified. Asha couldn\'t understand what they need: "still purple". {NOTHING}'),
    (["I have chest pain!"],
     f'Caller not verified. Possible emergency, told to call the local emergency number: "I have chest pain". {NOTHING}'),
])
def test_the_summary_says_who_what_and_what_was_done(turns, summary):
    assert talk(*turns).handoff_summary == summary


def test_the_summary_lists_everything_already_done():
    state = talk(
        "Book a visit", MAYA, "Primary care", "Tue 10:00", "Yes", "Where do I park?",
        "Change or cancel", "Monday", "Cancel it", "Yes", "Change or cancel", "Move it", "Thu 9:00", "Yes", "Talk to a person",
    )
    assert state.handoff_summary == (
        "Verified patient, record 1. Asked for a person. Already done: booked Tue 5 Jan at 10:00 AM with Dr. Lena Ortiz; "
        "answered a general question; cancelled the visit on Mon 4 Jan at 3:00 PM; "
        "moved a visit to Thu 7 Jan at 9:00 AM with Dr. Lena Ortiz."
    )


def test_requests_still_waiting_are_passed_on(model):
    model.append([("human", "get me a person"), ("faq", "where do I park?"), ("change_cancel", "move my visit")])
    state = talk("get me a person, where do I park, and move my visit")
    assert state.handoff_summary.split(". ")[1] == 'Asked for a person: "get me a person"; also asked: where do I park; move my visit'
    assert state.pending_requests == []


@pytest.mark.parametrize("kind, text, team", [
    ("medical", "how do I treat a burn?", "the nursing team"),
    ("faq", "do you sell gift cards?", "the front desk"),
])
def test_questions_are_quoted_for_staff(model, kind, text, team):
    model.append([(kind, text)])
    state = talk(text)
    assert f': "{text.rstrip("?")}".' in state.handoff_summary
    assert state.handoff_team == team
    assert state.messages[-1].text == f"Connecting you to {team}."


def test_long_messages_are_shortened():
    assert len(talk("purple", "purple " * 200).handoff_summary) < 300


def test_the_summary_never_holds_the_identity_answers():
    for turns in (["Book a visit", MAYA, "Talk to a person"], ["Book a visit", "Maya Fernandes, 1/1/1990", "Maya Fernandes, 2/1/1990"]):
        summary = talk(*turns).handoff_summary
        assert not re.search(r"Maya|Fernandes|19\d\d", summary)


def test_the_agent_log_says_a_summary_was_made_but_not_what_it_says(capsys):
    state = talk("purple", "my secret worry")
    [call] = [call for call in state.tool_calls if call.name == "handoff"]
    assert call.result == "Summary ready for front desk"
    assert "secret worry" not in capsys.readouterr().out
    assert "secret worry" in state.handoff_summary


def test_calls_that_end_normally_have_no_summary():
    state = start_call("abc")
    for text in ("Where do I park?", "No, that's all"):
        state = take_turn(state, text)
    assert (state.ended, state.handoff_team, state.handoff_summary) == (True, None, None)


# Teams

@pytest.mark.parametrize("texts, team", [
    (["I need a dermatologist"], "the dermatology team"), (["Something else", "my skin is itchy"], "the dermatology team"),
    (["a heart doctor please"], "the cardiology team"), (["DENTIST"], "the dental team"), (["my eyes"], "the eye care team"),
    (["something else"], teams.REFERRALS), (["my appointment went badly"], teams.REFERRALS), ([""], teams.REFERRALS),
])
def test_the_team_fits_the_specialty(texts, team):
    assert teams.specialty_team(*texts) == team


def test_every_team_can_be_said_in_one_short_line():
    for team, *_ in teams.SPECIALTY_TEAMS:
        assert team.startswith("the ") and len(team.split()) <= 6


def test_loose_words_do_not_send_anyone_away():
    # "My heart rate" or "my baby" alone doesn't mean they asked for another specialty.
    assert not OTHER_SPECIALTY.search("a check-up for my skin, eyes and ears")
    assert booking.OTHER_SPECIALTY.search("an ent visit")
