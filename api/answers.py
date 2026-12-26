"""The Answers page: what Asha can say, and the questions it had no answer to.

`record` runs after every turn of a call. The rest is for signed-in staff: api/staff.py guards these addresses.
"""

import re
from collections import Counter
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from agent import faq_rag
from agent.faq_rag import CLOSE_SCORE
from agent.logs import log, mask_text
from agent.nodes.wrap_up import plain
from api import store
from api.calls import Call
from api.desk import now
from api.store import Answer, Unanswered

RECENT = timedelta(days=7)
MAX_WORDS = 30
MAX_SENTENCES = 2  # like everything Asha says
MAX_COMPARED = 200  # different questions, so a busy week can't make the page slow
SHORT_FORMS = re.compile(r"\b(?:dr|mr|mrs|ms|st|a\.m|p\.m|e\.g|i\.e)\.", re.I)


# ---------- During a call ----------

def record(call: Call) -> None:
    """Note a question Asha had no answer to, once."""
    with call.lock:
        state = call.state
        if state.handoff_reason != "low_faq_confidence" or not state.request_text:
            return
        # Dates and phone numbers are masked, as this stays after the call is forgotten.
        question = mask_text(" ".join(state.request_text.split()))[:200]
        try:
            with Session(store.get_engine()) as session:
                if not session.get(Unanswered, state.call_id):
                    session.add(Unanswered(call_id=state.call_id, question=question, asked_at=now()))
                    session.commit()
        except SQLAlchemyError as error:  # the patient is already on their way to staff
            log.error("question_not_saved", call_id=state.call_id, error=type(error).__name__)


def load() -> None:
    """Give the search everything staff have written."""
    with Session(store.get_engine()) as session:
        faq_rag.use_answers({row.question: row.answer for row in session.exec(select(Answer).order_by(col(Answer.id)))})


# ---------- For staff ----------

class Missing(BaseModel):
    question: str
    times: int


class Known(BaseModel):
    question: str
    answer: str


class Answers(BaseModel):
    missing: list[Missing]
    known: list[Known]


class NewAnswer(BaseModel):
    question: str
    answer: Annotated[str, StringConstraints(max_length=1000)]


class Saved(BaseModel):
    answer: str
    note: str


def group(asked: list[str]) -> list[Missing]:
    """Put different wordings of a question together, under the most common one. Leave out what Asha can answer by now."""
    times: Counter[str] = Counter()
    wording: dict[str, str] = {}
    for question in asked:
        times[wording.setdefault(plain(question), question)] += 1
    groups: list[Missing] = []
    for question, count in times.most_common(MAX_COMPARED):
        try:
            if faq_rag.can_answer(question):
                continue
            same = next((each for each in groups if faq_rag.likeness(question, each.question) >= CLOSE_SCORE), None)
        except Exception as error:  # the search isn't working, so only the same words count as the same question
            log.warning("questions_not_compared", error=type(error).__name__)
            same = None
        if same:
            same.times += count
        else:
            groups.append(Missing(question=question, times=count))
    return sorted(groups, key=lambda each: -each.times)


def known() -> list[Known]:
    """Staff's own questions first, the newest at the top."""
    found = faq_rag.sections()
    ours = [section for section in found if section.file == faq_rag.STAFF]
    others = [section for section in found if section.file != faq_rag.STAFF]
    return [Known(question=section.questions[0], answer=section.answer) for section in [*reversed(ours), *others]]


def problem_with(answer: str) -> str | None:
    words = len(answer.split())
    if not words:
        return "Write an answer first."
    if words > MAX_WORDS:
        return f"{words} words. Keep it to {MAX_WORDS} so people don't interrupt."
    if len(re.findall(r"[.?!]+(?=\s+\S)", SHORT_FORMS.sub("", answer))) >= MAX_SENTENCES:
        return "Keep it to two sentences, so it's easy to follow."
    return None


router = APIRouter(prefix="/api/staff/answers")


@router.get("")
def answers() -> Answers:
    with Session(store.get_engine()) as session:
        query = select(Unanswered.question).where(Unanswered.asked_at >= now() - RECENT)
        asked = session.exec(query.order_by(col(Unanswered.asked_at).desc())).all()
    return Answers(missing=group(asked), known=known())


@router.put("")
def save(new: NewAnswer) -> Saved:
    answer = " ".join(new.answer.split())
    if problem := problem_with(answer):
        raise HTTPException(422, problem)
    with Session(store.get_engine()) as session:
        asked = session.exec(select(Unanswered).where(Unanswered.question == new.question)).first()
        if not asked and new.question not in {each.question for each in known()}:
            raise HTTPException(404, "Nobody has asked that question.")
        row = session.exec(select(Answer).where(Answer.question == new.question)).first()
        row = row or Answer(question=new.question, answer=answer, updated_at=now())
        row.answer, row.updated_at = answer, now()
        session.add(row)
        session.commit()
    load()
    log.info("answer_saved")
    try:
        ready = faq_rag.can_answer(new.question)
    except Exception as error:
        log.error("answer_not_searchable", error=type(error).__name__)
        ready = False
    note = "Saved. Asha can say this from now on." if ready else "Saved, but Asha's search isn't working, so it can't be used yet."
    return Saved(answer=answer, note=note)
