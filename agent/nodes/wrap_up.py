"""After a request is finished: anything else, or goodbye."""

import re

from agent.prompts import ANYTHING_ELSE, GOODBYE, NOT_BUILT_YET, WHAT_ELSE
from agent.state import CallState, Message

# The whole message must be made of these, so "no, I need to cancel" is still heard as a request.
CLOSING = re.compile(
    r"(?:(?:no|nope|nah|nothing|else|that's all|that is all|that's it|that's everything|i'm good|i'm fine|all good"
    r"|i'm done|thanks|thank you|thx|cheers|bye|goodbye|for now|today|very much|so much|ok|okay|great)\s*)+"
)
ONLY_POLITE = re.compile(r"(?:(?:ok|okay|great|today|else|for now)\s*)+")
YES = re.compile(r"(?:(?:yes|yeah|yep|yup|sure|please|i do|there is|ok|okay|one more thing|something else)\s*)+")


def plain(text: str) -> str:
    """Lower case, without punctuation."""
    return " ".join(re.sub(r"[^\w\s']", " ", text.lower().replace("\u2019", "'")).split())


def is_closing(text: str) -> bool:
    text = plain(text)
    return bool(CLOSING.fullmatch(text)) and not ONLY_POLITE.fullmatch(text)


def is_only_yes(text: str) -> bool:
    return bool(YES.fullmatch(plain(text)))


def not_built_yet(state: CallState) -> dict:
    """Stands in for the branches until Epic 3 adds them."""
    return {"messages": [Message(role="asha", text=NOT_BUILT_YET)]}


def ask_anything_else(state: CallState) -> dict:
    return {"asked_anything_else": True, "messages": [Message(role="asha", text=ANYTHING_ELSE)]}


def ask_what_else(state: CallState) -> dict:
    return {"messages": [Message(role="asha", text=WHAT_ELSE)]}


def say_goodbye(state: CallState) -> dict:
    # CallState refuses this unless ask_anything_else came first.
    return {"ended": True, "messages": [Message(role="asha", text=GOODBYE)]}
