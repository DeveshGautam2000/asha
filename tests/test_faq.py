import re
from pathlib import Path

import pytest

from agent import faq_rag, windows_runtime
from agent.config import get_settings
from agent.faq_rag import MIN_SCORE, likeness as real_likeness, nearest as real_nearest, sections
from agent.graph import start_call, take_turn
from agent.nodes import intent
from agent.nodes.faq import MEDICAL
from agent.nodes.wrap_up import plain
from agent.prompts import ANYTHING_ELSE, HANDOFF_NOTES

HANDOFF = "Connecting you to the front desk."

MODEL = Path.home() / ".cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx/model.onnx"


@pytest.fixture
def heard_as(monkeypatch):
    """Set how the model sorts the patient's message."""
    def set_intent(kind):
        def ask(messages, answer):
            text = messages[-1]["content"]
            return answer.model_validate({"emergency": False, "requests": [{"intent": kind, "text": text}]})

        monkeypatch.setattr(intent, "ask_json", ask)

    return set_intent


def ask(text):
    return take_turn(start_call("abc"), text)


# The files

def test_the_faq_files_cover_the_spec():
    files = {section.file for section in sections()}
    assert 6 <= len(files) <= 10
    assert {"parking.md", "hours.md", "what-to-bring.md", "insurance.md"} <= files


@pytest.mark.parametrize("section", sections(), ids=lambda section: section.questions[0])
def test_every_answer_is_short_enough_to_say(section):
    assert len(section.answer.split()) <= 30
    assert len(re.findall(r"[.?!](?:\s|$)", section.answer)) <= 2
    assert all(asked and not asked.startswith("Also") for asked in section.questions)
    assert not MEDICAL.search(plain(section.questions[0]))


def test_answers_match_the_design():
    answers = {section.answer for section in sections()}
    assert {
        "Parking is free in the garage next to the main entrance.",
        "We are open Monday to Friday, 8 AM to 5 PM.",
        "Bring a photo ID, your insurance card and a list of your medicines.",
        "We accept most major plans. Staff can check yours before the visit.",
    } <= answers


# In a call

@pytest.mark.parametrize("button, answer", [
    ("Where do I park?", "Parking is free in the garage next to the main entrance."),
    ("What should I bring?", "Bring a photo ID, your insurance card and a list of your medicines."),
])
def test_the_buttons_are_answered_without_the_model(button, answer):
    state = ask(button)
    assert [message.text for message in state.messages[-2:]] == [answer, ANYTHING_ELSE]


def test_the_file_is_named_in_the_log_but_not_to_the_patient(capsys):
    state = ask("Where do I park?")
    assert state.tool_calls[0].name == "search_faq"
    assert "parking.md" in state.tool_calls[0].result
    assert "parking.md" in capsys.readouterr().out
    assert not any("parking.md" in message.text for message in state.messages)


def test_an_unsure_match_goes_to_staff(heard_as):
    heard_as("faq")
    state = ask("do you sell gift cards")
    assert (state.handoff_reason, state.ended) == ("low_faq_confidence", True)
    assert (state.messages[-1].text, state.messages[-1].note) == (HANDOFF, HANDOFF_NOTES["low_faq_confidence"])


@pytest.mark.parametrize("score, handed_off", [(MIN_SCORE, False), (MIN_SCORE - 0.01, True)])
def test_the_cut_off(monkeypatch, score, handed_off):
    monkeypatch.setattr(faq_rag, "nearest", lambda question: (sections()[0], score))
    assert bool(ask("Where do I park?").handoff_reason) == handed_off


def test_a_broken_search_goes_to_staff(monkeypatch):
    def fail(question):
        raise OSError("no internet")

    monkeypatch.setattr(faq_rag, "nearest", fail)
    state = ask("Where do I park?")
    assert (state.handoff_reason, state.tool_calls[0].result) == ("low_faq_confidence", "Search unavailable")
    faq_rag.warm_up()  # doesn't raise either


# Medical questions

def test_medical_questions_go_to_staff(heard_as):
    heard_as("medical")
    state = ask("why does my knee click")
    assert (state.handoff_reason, state.messages[-1].note) == ("medical_question", HANDOFF_NOTES["medical_question"])
    assert [call.name for call in state.tool_calls] == ["handoff"]  # no search


@pytest.mark.parametrize("text", [
    "should I stop taking my blood pressure tablets", "how much paracetamol can I take", "can I take my medicine before the visit",
    "can I eat before my blood test", "is it normal for my knee to click", "are my symptoms serious", "how do I treat a burn",
    "can I drive after surgery", "is my rash contagious", "what are the side effects", "what\u2019s wrong with my back",
])
def test_medical_questions_sorted_as_general_ones_are_still_caught(heard_as, text):
    heard_as("faq")
    state = ask(text)
    assert state.handoff_reason == "medical_question"
    assert [call.name for call in state.tool_calls] == ["handoff"]  # no search


@pytest.mark.parametrize("text", [
    "what should I take with me", "should I take my insurance card", "How do I order a repeat prescription?",
])
def test_practical_questions_are_not_medical(text):
    assert not MEDICAL.search(plain(text))


# The real search model, if it has been downloaded. The tests never download it.

@pytest.fixture(scope="module")
def real_search(tmp_path_factory):
    if not MODEL.exists():
        pytest.skip("The search model is not on this computer yet")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CHROMA_PATH", str(tmp_path_factory.mktemp("chroma")))
        get_settings.cache_clear()
        faq_rag.load_index.cache_clear()
        yield real_nearest
    get_settings.cache_clear()
    faq_rag.load_index.cache_clear()


def test_the_real_search_finds_the_right_file(real_search):
    expected = {
        "is there somewhere to put my car": "parking.md", "what time do you shut": "hours.md",
        "are you open on new year's day": "hours.md", "what paperwork do I need": "what-to-bring.md",
        "can I use my credit card": "insurance.md", "is there an elevator": "access.md",
        "is there a cancellation fee": "changing-visits.md", "how do I see my test results": "results-and-records.md",
        "how long are appointments": "your-visit.md",
    }
    found = {question: real_search(question) for question in expected}
    assert {question: section.file for question, (section, _) in found.items()} == expected
    assert all(score >= MIN_SCORE for _, score in found.values())


def test_the_real_search_is_unsure_about_everything_else(real_search):
    for question in ("do you sell gift cards", "who is the president", "is Dr. Ortiz married", "tell me a joke", "do you do MRI scans", "how old is the clinic", "are you hiring", "purple"):
        assert real_search(question)[1] < MIN_SCORE, question


def test_no_question_is_listed_twice():
    asked = [plain(question) for section in sections() for question in section.questions]
    assert len(asked) == len(set(asked))


# The Windows workaround

def test_a_new_enough_windows_is_left_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(windows_runtime, "installed_version", lambda: (14, 40))
    assert windows_runtime.load_newer_runtime(tmp_path / "runtime") is False
    assert not (tmp_path / "runtime").exists()


def test_the_suggested_questions_all_find_their_answer(real_search):
    expected = {
        "Where do I park?": "parking.md", "When are you open?": "hours.md",
        "What should I bring?": "what-to-bring.md", "Do you take my insurance?": "insurance.md",
    }
    for question, file in expected.items():
        section, score = real_search(question)
        assert section.file == file and score >= MIN_SCORE, question


def test_the_real_search_uses_what_staff_wrote(real_search, monkeypatch):
    monkeypatch.setattr(faq_rag, "likeness", real_likeness)
    faq_rag.use_answers({"Do you give travel vaccines?": "Yes.", "Where do I park?": "Behind the clinic."})
    section, score = real_search("do you give vaccinations for travelling abroad")
    assert section.answer == "Yes." and score >= section.min_score
    section, score = real_search("Do you do flu jabs?")  # close, but a different question
    assert score < section.min_score
    assert real_search("where can I leave my car")[0].answer == "Behind the clinic."
