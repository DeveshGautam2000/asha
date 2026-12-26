import json

import pytest
import run_evals
from pydantic import ValidationError
from run_evals import MAX_WORDS, Scenario, load_scenarios, main, run_scenario

from agent import faq_rag, prompts, teams
from agent.config import get_settings
from agent.llm import LLMError
from agent.nodes import booking
from mock_epic import main as epic

SCENARIOS = {scenario.name: scenario for scenario in load_scenarios()}
BOOKING = "book a check-up"


def changed(name, **expect):
    """A scenario with a different expected result."""
    scenario = SCENARIOS[name]
    return scenario.model_copy(update={"expect": scenario.expect.model_copy(update=expect)})


@pytest.fixture(autouse=True)
def understands_paying_to_park(monkeypatch):
    """The tests' word-matching search can't link this wording to its answer. The real search can."""
    by_words = faq_rag.nearest
    same = {"do I have to pay to park there?": "Where do I park?"}
    monkeypatch.setattr(faq_rag, "nearest", lambda question: by_words(same.get(question, question)))


# The conversations

@pytest.mark.parametrize("name", SCENARIOS)
def test_every_conversation_passes_with_good_ai_replies(name):
    result = run_scenario(SCENARIOS[name], offline=True)
    assert result.status == "pass", result.problems


def test_the_conversations_cover_the_spec():
    assert len(SCENARIOS) >= 15
    paths = [scenario.expect.path for scenario in SCENARIOS.values()]
    assert {intent for path in paths for intent in path} == {
        "new_appointment", "change_cancel", "faq", "medical", "human", "unknown",
    }
    assert any(len(path) > 1 for path in paths)
    reasons = {scenario.expect.handoff for scenario in SCENARIOS.values()}
    assert reasons == {
        None, "verification_failed", "no_suitable_time", "low_faq_confidence", "emergency", "ehr_error",
        "medical_question", "human_requested", "repeated_unknown", "other_specialty",
    }


# It must notice when something is wrong

@pytest.mark.parametrize("name, wrong, problem", [
    (BOOKING, {"path": ["faq"]}, "path"),
    (BOOKING, {"added": []}, "added"),
    (BOOKING, {"added": ["Lisa Martinez, primary_care, 2027-01-05 10:00"]}, "added"),
    ("cancel a visit", {"removed": []}, "removed"),
    (BOOKING, {"handoff": "ehr_error"}, "handoff"),
    ("medical question", {"team": "the front desk"}, "team"),
    (BOOKING, {"anything_else": False}, "anything_else"),
    ("asks for a person", {"anything_else": True}, "anything_else"),
    (BOOKING, {"ended": False}, "ended"),
])
def test_a_different_ending_fails(name, wrong, problem):
    result = run_scenario(changed(name, **wrong), offline=True)
    assert result.status == "fail"
    assert [line.split(":")[0] for line in result.problems] == [problem]


def test_a_different_line_fails():
    scenario = SCENARIOS[BOOKING].model_copy(deep=True)
    scenario.turns[2].asha = "Hello"
    result = run_scenario(scenario, offline=True)
    assert (result.status, len(result.problems)) == ("fail", 1)


def test_notices_if_asha_books_the_wrong_time(monkeypatch):
    real = booking.book_appointment
    monkeypatch.setattr(booking, "book_appointment", lambda query, key: real(query.model_copy(update={"slot_id": query.slot_id + 1}), key))
    # The next time that day is taken, so Asha has to offer others.
    assert run_scenario(SCENARIOS[BOOKING], offline=True).status == "fail"


def test_notices_if_asha_says_it_booked_but_did_not(monkeypatch):
    monkeypatch.setattr(booking, "book_appointment", lambda query, key: 1)
    result = run_scenario(SCENARIOS[BOOKING], offline=True)
    assert any(line.startswith("added") for line in result.problems)


def test_a_call_that_ends_early_or_breaks_fails(monkeypatch):
    early = SCENARIOS["asks for a person"].model_copy(deep=True)
    early.turns.append(early.turns[0])
    assert "ended before turn 2" in run_scenario(early, offline=True).problems[0]

    def crash(*args):
        raise KeyError("broken")

    monkeypatch.setattr(booking, "book_appointment", crash)
    assert "KeyError" in run_scenario(SCENARIOS[BOOKING], offline=True).problems[0]


def test_an_unexpected_need_for_the_ai_fails_offline():
    scenario = SCENARIOS[BOOKING].model_copy(deep=True)
    scenario.turns[0].heard = None
    assert "needed the AI" in run_scenario(scenario, offline=True).problems[0]


def test_an_ai_that_does_not_answer_is_not_a_failure_of_asha(monkeypatch):
    def busy(*args):
        raise LLMError("busy")

    monkeypatch.setattr(run_evals, "ask_json", busy)
    assert run_scenario(SCENARIOS["medical question"], offline=False).status == "not run"
    assert run_scenario(SCENARIOS["asks for a person"], offline=False).status == "pass"


@pytest.mark.parametrize("broken", [
    {"turns": [True]}, {"turns": []}, {"turns": ["hi"], "expect": {"hand_off": "emergency"}},
    {"turns": ["hi"], "expect": {"handoff": "nonsense"}}, {"turns": ["hi"], "setup": {"no_time": True}},
])
def test_mistakes_in_the_file_are_errors(broken):
    with pytest.raises(ValidationError):
        Scenario.model_validate({"name": "x", "expect": {}, **broken})


def test_leaves_nothing_behind():
    before = dict(epic.app.dependency_overrides), get_settings().asha_today
    run_scenario(SCENARIOS[BOOKING], offline=True)
    assert (dict(epic.app.dependency_overrides), get_settings().asha_today) == before


# Short replies

@pytest.mark.parametrize("words, status", [(30, "pass"), (31, "fail")])
@pytest.mark.parametrize("line", ["GOODBYE", "HANDOFF_NOTES"])
def test_a_reply_over_thirty_words_fails(monkeypatch, line, words, status):
    if line == "GOODBYE":
        monkeypatch.setattr("agent.nodes.wrap_up.GOODBYE", " ".join(["bye"] * words))
        scenario = SCENARIOS["decides to keep the visit"]
    else:  # the note is counted together with the 6 words of "Connecting you to the front desk."
        monkeypatch.setitem(prompts.HANDOFF_NOTES, "repeated_unknown", " ".join(["sorry"] * (words - 6)))
        scenario = SCENARIOS["two unclear messages"]
    result = run_scenario(scenario, offline=True)
    assert (result.status, result.longest_reply) == (status, words)
    assert [problem.split(":")[0] for problem in result.problems] == (["too long"] if words > MAX_WORDS else [])


def test_the_greeting_is_checked_too(monkeypatch):
    monkeypatch.setattr("agent.nodes.greeting.GREETING", "hello " * 31)
    assert run_scenario(SCENARIOS["asks for a person"], offline=True).problems[0].startswith("too long: 31 words")


def test_replies_no_conversation_reaches_are_short_too():
    staff = [teams.FRONT_DESK, teams.NURSES, teams.REFERRALS, *(team for team, *_ in teams.SPECIALTY_TEAMS)]
    notes = [*prompts.HANDOFF_NOTES.values(), prompts.UNCONFIRMED_NOTE, prompts.NOT_VERIFIED_NOTE]
    replies = [f"{prompts.connecting_to(team)} {note}" for team in staff for note in notes]
    replies += [f"{section.answer} {prompts.ANYTHING_ELSE}" for section in faq_rag.sections()]
    assert [reply for reply in replies if len(reply.split()) > MAX_WORDS] == []


# The command

def test_prints_a_table_and_saves_json(tmp_path, capsys):
    assert main(["--offline", "--only", "EMERGENCY"], tmp_path) == 0
    output = capsys.readouterr().out
    assert "emergency while booking" in output and "2 of 2 passed, 0 failed, 0 not run" in output
    assert "Longest reply: 21 words" in output
    [file] = tmp_path.glob("*.json")
    report = json.loads(file.read_text(encoding="utf-8"))
    assert (report["mode"], report["passed"], report["total"]) == ("offline", 2, 2)
    assert report["results"][0]["longest_reply"] == 21
    assert report["results"][0]["transcript"][0].startswith("Asha: Hi, I'm Asha")


def test_a_failure_shows_why_and_changes_the_exit_code(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(run_evals, "load_scenarios", lambda: [changed(BOOKING, added=[])])
    assert main(["--offline"], tmp_path) == 1
    output = capsys.readouterr().out
    assert "FAIL" in output and "added: expected []" in output


def test_an_unknown_name_is_an_error(tmp_path, capsys):
    assert main(["--offline", "--only", "zebra"], tmp_path) == 1
    assert not list(tmp_path.iterdir())


# The judge

def test_the_judge_scores_every_conversation_in_one_request(tmp_path, capsys, monkeypatch):
    asked = []

    def score(messages, answer):
        asked.append(messages[1]["content"])
        return answer.model_validate({"scores": [
            {"number": 1, "politeness": 4, "brevity": 5}, {"number": 9, "politeness": 1, "brevity": 1},
        ]})

    monkeypatch.setattr(run_evals, "ask_json", score)
    assert main(["--offline", "--judge", "--only", "emergency"], tmp_path) == 0
    assert len(asked) == 1 and "Conversation 2" in asked[0]
    assert "Polite" in capsys.readouterr().out
    report = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert [result["scores"] for result in report["results"]] == [{"politeness": 4, "brevity": 5}, None]


def test_the_results_survive_a_judge_that_does_not_answer(tmp_path, capsys, monkeypatch):
    def busy(*args):
        raise LLMError("busy")

    monkeypatch.setattr(run_evals, "ask_json", busy)
    assert main(["--offline", "--judge", "--only", "emergency"], tmp_path) == 0
    assert "Not scored" in capsys.readouterr().out
