"""Answering general questions, only ever with the clinic's own words."""

import re

from agent.faq_rag import search_faq
from agent.nodes.wrap_up import plain
from agent.state import CallState, Message

# A second guard, for medical questions the model sorted as general ones. Asha never answers these.
MEDICAL = re.compile(
    r"\b(?:should i (?:take|stop|start|use|be worried|worry|go to)(?! (?:with|my (?:id|insurance|card)|anything|a photo))"
    r"|(?:can|may|could) i (?:still )?(?:take|mix|eat|drink|drive|exercise)|how (?:much|many|often) \w+ (?:can|should|do) i take"
    r"|dos(?:e|es|age)|side effects?|symptoms?|is (?:it|this|that) (?:safe|normal|serious|infected|broken)|contagious"
    r"|diagnos\w+|what causes|what(?:'s| is) wrong with|how (?:do|can|should) i treat|treatments? for|cure"
    r"|painkillers?|ibuprofen|paracetamol|tylenol|aspirin|antibiotics?|surgery)\b"
)


def answer_question(state: CallState) -> dict:
    question = state.request_text or ""
    if MEDICAL.search(plain(question)):
        return {"handoff_reason": "medical_question"}
    answer = search_faq(question)
    if answer is None:
        return {"handoff_reason": "low_faq_confidence"}
    return {"done": [*state.done, "answered a general question"], "messages": [Message(role="asha", text=answer)]}
