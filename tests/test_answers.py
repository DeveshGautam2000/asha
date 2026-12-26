"""The Answers page (B-2)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from agent import faq_rag
from agent.nodes import intent
from api import answers, calls, desk, sessions
from api.main import UI_DIR, app
from api.store import Answer, Unanswered
from tests.conftest import STAFF

VACCINES = "Do you give travel vaccines?"
ENTRANCE = "Is there a private entrance?"
YES = "Yes, on Tuesdays. Ask at the front desk."


@pytest.fixture(autouse=True)
def start_clean(monkeypatch):
    calls.calls.clear()
    sessions.sessions.clear()

    def ask(messages, answer):
        return answer.model_validate({"emergency": False, "requests": [{"intent": "faq", "text": messages[-1]["content"]}]})

    monkeypatch.setattr(intent, "ask_json", ask)
    yield
    calls.calls.clear()


@pytest.fixture
def clock(monkeypatch):
    time = [desk.now()]
    monkeypatch.setattr(answers, "now", lambda: time[0])

    def wait(**span):
        time[0] += timedelta(**span)

    return wait


@pytest.fixture
def nadia(epic, staff_store, clock):
    browser = TestClient(app)
    assert browser.post("/api/staff/sign-in", json=STAFF).status_code == 204
    return browser


def ask(question):
    """A patient asks this in a new call."""
    browser = TestClient(app)
    first = browser.post("/api/talk", json={}).json()
    return browser.post("/api/talk", json={"call_id": first["call_id"], "turn": first["turn"], "text": question}).json()


def said(reply):
    return " ".join(line["text"] for line in reply["said"] if line["who"] == "Asha")


def shown(nadia):
    response = nadia.get("/api/staff/answers")
    assert response.status_code == 200, response.text
    return response.json()


def missing(nadia):
    return [(each["question"], each["times"]) for each in shown(nadia)["missing"]]


def save(nadia, question, answer):
    return nadia.put("/api/staff/answers", json={"question": question, "answer": answer})


# Questions without an answer (AC1)

def test_questions_are_grouped_and_counted_most_asked_first(nadia):
    for question in (ENTRANCE, VACCINES, "do you give travel vaccines", "Do you give any travel vaccines?"):
        assert ask(question)["step"] == "staff"
    assert missing(nadia) == [(VACCINES.removesuffix("?").lower(), 3), (ENTRANCE, 1)]


def test_only_the_last_seven_days_count(nadia, clock):
    ask(VACCINES)
    clock(days=6)
    ask(VACCINES)
    assert missing(nadia) == [(VACCINES, 2)]
    clock(days=2)
    assert missing(nadia) == [(VACCINES, 1)]
    clock(days=6)
    assert missing(nadia) == []


def test_answered_and_medical_questions_are_not_listed(nadia):
    ask("Where do I park?")
    ask("Can I take ibuprofen?")
    assert missing(nadia) == []


def test_a_question_sent_twice_counts_once(nadia):
    reply = ask(VACCINES)
    again = {"call_id": reply["call_id"], "turn": 1, "text": VACCINES}
    TestClient(app).post("/api/talk", json=again)
    assert missing(nadia) == [(VACCINES, 1)]


def test_dates_and_phone_numbers_are_masked(nadia, staff_store):
    ask("Do you give travel vaccines? I was born 14 March 1988, call 555-0100")
    with Session(staff_store) as session:
        [question] = session.exec(select(Unanswered.question)).all()
    assert "vaccines" in question and "1988" not in question and "0100" not in question


def test_a_failed_save_does_not_stop_the_patient(nadia, monkeypatch):
    def fail(*args):
        raise OperationalError("insert", {}, Exception("locked"))

    monkeypatch.setattr(answers, "Unanswered", fail)
    monkeypatch.setattr(answers.Session, "get", fail)
    monkeypatch.setattr("api.history.save", lambda call: None)
    assert ask(VACCINES)["step"] == "staff"


def test_without_the_search_only_the_same_words_are_grouped(nadia, monkeypatch):
    for question in (VACCINES, VACCINES, "Do you give any travel vaccines?"):
        ask(question)

    def broken(*args):
        raise OSError("no model")

    monkeypatch.setattr(faq_rag, "nearest", broken)
    assert missing(nadia) == [(VACCINES, 2), ("Do you give any travel vaccines?", 1)]


# Saving (AC2)

def test_asha_uses_a_saved_answer_straight_away(nadia):
    ask(VACCINES)
    reply = save(nadia, VACCINES, f"  {YES}\n")
    assert reply.json() == {"answer": YES, "note": "Saved. Asha can say this from now on."}
    assert YES in said(ask(VACCINES))
    page = shown(nadia)
    assert page["missing"] == [] and page["known"][0] == {"question": VACCINES, "answer": YES}


@pytest.mark.parametrize(("answer", "problem"), [
    ("  ", "Write an answer first."),
    ("word " * 31, "31 words. Keep it to 30 so people don't interrupt."),
    ("One. Two. Three.", "Keep it to two sentences, so it's easy to follow."),
])
def test_answers_asha_could_not_say_are_refused(nadia, answer, problem):
    ask(VACCINES)
    reply = save(nadia, VACCINES, answer)
    assert (reply.status_code, reply.json()["detail"]) == (422, problem)
    assert ask(VACCINES)["step"] == "staff"


@pytest.mark.parametrize("answer", ["word " * 30, "Ask Dr. Ortiz. St. Mary's is open from 8 a.m. today.", "Yes! It costs 4.50."])
def test_answers_that_fit(answer):
    assert answers.problem_with(answer) is None


def test_only_questions_that_were_asked_can_be_answered(nadia):
    assert save(nadia, "Who is the president?", YES).status_code == 404


def test_a_similar_question_needs_a_close_match(monkeypatch):
    faq_rag.use_answers({VACCINES: YES})
    section = faq_rag.sections()[-1]
    for score, found in ((0.64, None), (0.65, YES)):
        monkeypatch.setattr(faq_rag, "nearest", lambda question: (section, score))
        assert faq_rag.search_faq("Do you do flu jabs?") == found


def test_a_saved_answer_that_cannot_be_searched_says_so(nadia, monkeypatch):
    ask(VACCINES)

    def broken(*args):
        raise OSError("no model")

    monkeypatch.setattr(faq_rag, "nearest", broken)
    assert "search isn't working" in save(nadia, VACCINES, YES).json()["note"]


# Editing (AC3)

def test_known_answers_can_be_edited_more_than_once(nadia, staff_store):
    for answer in ("Parking is free behind the clinic.", "Parking costs two dollars."):
        assert save(nadia, "Where do I park?", answer).status_code == 200
        assert answer in said(ask("Where do I park?"))
    assert answer in said(ask("Where can I leave my car?"))  # the other wordings get it too
    with Session(staff_store) as session:
        assert len(session.exec(select(Answer)).all()) == 1
    assert len(shown(nadia)["known"]) == len(faq_rag.file_sections())


def test_answers_survive_a_restart(nadia):
    save(nadia, "Where do I park?", YES)
    faq_rag.use_answers({})
    answers.load()
    assert YES in said(ask("Where do I park?"))


def test_the_files_are_not_touched(nadia):
    before = faq_rag.file_sections()
    save(nadia, "Where do I park?", YES)
    faq_rag.file_sections.cache_clear()
    assert faq_rag.file_sections() == before


# Privacy and the page

def test_only_staff_can_read_or_change_answers(nadia):
    visitor = TestClient(app)
    assert visitor.get("/api/staff/answers").status_code == 401
    assert save(visitor, "Where do I park?", YES).status_code == 401


def test_logs_have_no_questions_or_answers(nadia, capsys):
    ask(VACCINES)
    save(nadia, VACCINES, YES)
    written = "".join(capsys.readouterr())
    assert "answer_saved" in written
    assert "vaccines" not in written and "Tuesdays" not in written


def test_the_page(nadia):
    page = nadia.get("/staff/answers").text
    assert "isn't built" not in page and 'src="/answers.js"' in page
    assert "Sample figures" not in page
    assert "innerHTML" not in (UI_DIR / "answers.js").read_text(encoding="utf-8")
