"""Turning a call that went wrong into a draft practice conversation, for someone to review.

Drafts are never run. After a review, their contents move to evals/scenarios.yaml. They may hold what a patient typed,
so the folder isn't committed.
"""

import json
import re
from pathlib import Path

from agent.prompts import ANYTHING_ELSE
from api.screens import NOT_EMERGENCY
from api.store import CallRecord, CallTurn

DRAFTS = Path(__file__).resolve().parent.parent / "evals" / "drafts"
CHANGED_WHO = "Change who the visit is for"
ONLY_BUTTONS = {"Back", CHANGED_WHO, "Change the clinic", NOT_EMERGENCY.label}
# The sample patient stands in for the real one.
STAND_IN = "Maya Fernandes"
RIGHT, WRONG = f"{STAND_IN}, 14 March 1988", f"{STAND_IN}, 15 March 1988"

HEADER = """\
# DRAFT, never run as it is. Staff said Asha didn't handle this call well.
# To use it, correct it and move it to evals/scenarios.yaml:
# - "expect" is what happened. Change it to what should have happened, with any visits under "added" and "removed".
# - The name and date of birth are the sample patient's. Check that no real details are left in what was said.
# - Practice conversations start on Monday 4 January 2027, so check any dates.
# - Anything typed freely needs "heard", as in the other conversations, to work without the AI.
"""


def write(row: CallRecord, turns: list[CallTurn]) -> Path:
    """Write the draft, unless there is one already: someone may have worked on it."""
    DRAFTS.mkdir(parents=True, exist_ok=True)
    path = DRAFTS / f"{row.started_at:%Y-%m-%d}_{re.sub(r'[^a-z0-9]', '', row.id)[:12]}.yaml"
    try:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(draft(row, turns))
    except FileExistsError:
        pass
    return path


def draft(row: CallRecord, turns: list[CallTurn]) -> str:
    lines = [HEADER.rstrip()]
    said = [turn.text for turn in turns if turn.speaker == "patient"]
    if ONLY_BUTTONS & set(said):
        lines.append("# - Going back and changing an answer only work on the page, so rewrite the turns marked below.")
    if row.identity == "confirmed" and "Name and date of birth given" not in said:
        lines.append("# - They came from My visits, already signed in. Add the turn where Asha asks who they are.")
    lines += [f"- name: {quoted(f'DRAFT {row.id}')}", '  should: "Write here what Asha should have done"', "  turns:"]
    identity = [number for number, text in enumerate(said) if text == "Name and date of birth given"]
    for number, text in enumerate(said):
        if number in identity:
            # Only the last answer can have been the right one.
            text = RIGHT if row.identity == "confirmed" and number == identity[-1] else WRONG
        note = "  # only works on the page" if text in ONLY_BUTTONS else ""
        lines.append(f"    - {quoted(without_name(text, row.name))}{note}")
    lines += [
        "  expect:",
        f"    path: {json.dumps(row.path)}",
        f"    handoff: {row.handoff_reason or 'null'}",
        f"    anything_else: {json.dumps(any(ANYTHING_ELSE in turn.text for turn in turns if turn.speaker == 'asha'))}",
        f"    ended: {json.dumps(row.ended_at is not None)}",
    ]
    return "\n".join(lines) + "\n"


def quoted(text: str) -> str:
    """JSON text in quotes is also YAML."""
    return json.dumps(text, ensure_ascii=False)


def without_name(text: str, name: str | None) -> str:
    if not name or text in (RIGHT, WRONG):
        return text
    text = re.sub(re.escape(name), STAND_IN, text, flags=re.I)
    for part, stand_in in zip((name.split()[0], name.split()[-1]), STAND_IN.split()):
        text = re.sub(rf"\b{re.escape(part)}\b", stand_in, text, flags=re.I)
    return text
