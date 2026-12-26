"""Scripted replies, so the chat page can be tried before the real agent exists.

Temporary: the graph in agent/ takes over story by story. The greeting already comes from there.
It uses the sample week and never calls mock Epic.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from agent.graph import start_call
from agent.prompts import (
    ANYTHING_ELSE,
    ASK_IDENTITY,
    CLARIFY_NEED,
    EMERGENCY,
    EMERGENCY_NOTE,
    GOODBYE,
    IDENTITY_INCOMPLETE,
    WHAT_ELSE,
)
from agent.safety import is_emergency
from api.schemas import CallProgress, ChatResponse, Diary, DiaryBlock, Message, QuickReply, ToolCall
from mock_epic.seed import BUSY, CLINICIANS, FREE

SAMPLE_MONDAY = date(2027, 1, 4)
MAX_CALLS = 500

PERSON = re.compile(r"\b(person|human|staff|someone|representative)\b")
CHANGE = re.compile(r"cancel|change|move|reschedul")
BOOK = re.compile(r"book|appointment|check|visit|see a doctor")
YES = re.compile(r"(yes|yeah|yep|ok|okay|sure|please|confirm)\b")
NO = re.compile(r"(no|nope|wait|nothing|that.?s all)\b")
FAQ = [
    (re.compile(r"\bpark"), "Parking is free in the garage next to the main entrance."),
    (re.compile(r"\bhours?\b|\bopen\b|\bclose"), "We are open Monday to Friday, 8 AM to 5 PM."),
    (re.compile(r"\bbring\b"), "Bring a photo ID, your insurance card and a list of your medicines."),
    (re.compile(r"\binsur"), "We accept most major plans. Staff can check yours before the visit."),
]
CHOICES = {
    "need": ["Book a visit", "Change or cancel", "Where do I park?", "Talk to a person"],
    "identity": ["Maya Fernandes, 14 March 1988", "Talk to a person"],
    "specialty": ["Primary care", "Orthopedics", "Something else"],
    "change_visit": ["Move it", "Cancel it"],
    "confirm": ["Yes", "No"],
    "anything_else": ["No, that's all", "Book a visit", "Change or cancel", "What should I bring?"],
}
# Made-up results and timings from the design, for the agent log. Nothing is really called.
SAMPLE_CALLS = {
    "find_patient": ("1 match", 142),
    "list_appointments": ("1 upcoming", 133),
    "search_slots": ("3 open times", 197),
    "search_faq": ("1 answer found", 88),
    "book_appointment": ("Confirmed", 231),
    "reschedule": ("Confirmed", 231),
    "cancel_appointment": ("Cancelled, time freed", 176),
    "handoff": ("Summary sent to front desk", 61),
    "emergency_check": ("Matched, sent to staff", 2),
}
COUNTS = {1: "one time", 2: "two times", 3: "three times"}


def clock(when: datetime) -> str:
    return f"{when.hour % 12 or 12}:{when:%M}"


def short(when: datetime) -> str:
    return f"{when:%a} {clock(when)}"


def spoken(when: datetime) -> str:
    return f"{when:%a} {when.day} {when:%b} at {clock(when)} {when:%p}"


@dataclass(frozen=True)
class Visit:
    specialty: str
    start: datetime


@dataclass
class Call:
    step: str = "need"
    path: str = "none"
    verified: bool = False
    failed_checks: int = 0
    unclear: int = 0
    emergency: bool = False
    specialty: str | None = None
    week: int = 0
    action: str = "book"  # or "move" or "cancel"
    chosen: datetime | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)  # since Asha's last reply
    visits: list[Visit] = field(
        default_factory=lambda: [Visit("primary_care", datetime.combine(SAMPLE_MONDAY, time(15)))]
    )

    def used(self, tool: str, result: str | None = None) -> None:
        usual, latency_ms = SAMPLE_CALLS[tool]
        self.tool_calls.append(ToolCall(name=tool, result=result or usual, latency_ms=latency_ms))

    def times(self, pattern: dict) -> list[tuple[datetime, int]]:
        """Return (start, minutes) for each time in this week's pattern, earliest first."""
        monday = datetime.combine(SAMPLE_MONDAY + timedelta(weeks=self.week), time())
        return sorted(
            (monday + timedelta(days=day, hours=hour), int(length * 60))
            for day, times in enumerate(pattern[self.specialty])
            for hour, length in times
        )

    def open_times(self) -> list[datetime]:
        mine = {visit.start for visit in self.visits if visit.specialty == self.specialty}
        return [start for start, _ in self.times(FREE) if start not in mine]

    def diary(self) -> Diary | None:
        if self.specialty is None:
            return None
        blocks = {}
        for start, minutes in self.times(BUSY):
            blocks[start] = (minutes, "taken")
        sample = datetime.combine(SAMPLE_MONDAY, time(15))
        if self.specialty == "primary_care":
            blocks.pop(sample, None)  # Maya's own visit, added below unless she cancelled it
        if self.step == "choose_time":
            blocks |= {start: (60, "open") for start in self.open_times()}
        if self.chosen:
            blocks[self.chosen] = (60, "held")
        monday = SAMPLE_MONDAY + timedelta(weeks=self.week)
        for visit in self.visits:
            if visit.specialty == self.specialty and monday <= visit.start.date() < monday + timedelta(days=7):
                blocks[visit.start] = (60, "mine" if self.verified else "taken")
        return Diary(
            clinician=CLINICIANS[self.specialty],
            specialty=self.specialty,
            week_start=monday.isoformat(),
            blocks=[
                DiaryBlock(
                    start=start.isoformat(timespec="minutes"),
                    minutes=minutes,
                    status=status,
                    slot_id=start.isoformat(timespec="minutes") if status == "open" else None,
                )
                for start, (minutes, status) in sorted(blocks.items())
            ],
        )

    def say(self, text: str, note: str | None = None) -> ChatResponse:
        if self.step == "choose_time":
            replies = [
                QuickReply(label=short(start), slot_id=start.isoformat(timespec="minutes"))
                for start in self.open_times()
            ]
            replies.append(QuickReply(label="None of these"))
        else:
            replies = [QuickReply(label=label) for label in CHOICES.get(self.step, [])]
        tool_calls, self.tool_calls = self.tool_calls, []
        return ChatResponse(
            message=Message(text=text, note=note),
            quick_replies=replies,
            diary=self.diary(),
            state=CallProgress(
                path=self.path,
                step=self.step,
                identity="verified" if self.verified else "failed_once" if self.failed_checks else "not_verified",
                emergency=self.emergency,
                ended=self.step in ("staff", "ended"),
            ),
            tool_calls=tool_calls,
        )

    def hand_off(self, note: str, team: str = "the front desk") -> ChatResponse:
        self.step, self.path, self.chosen = "staff", "human", None
        self.used("handoff", f"Summary sent to {team.removeprefix('the ')}")
        return self.say(f"Connecting you to {team}.", note)

    def offer_times(self, when: str = "") -> ChatResponse:
        self.step, self.chosen = "choose_time", None
        count = len(self.open_times())
        self.used("search_slots", f"{count} open time{'' if count == 1 else 's'}")
        if not count:
            return self.hand_off("I can't find an open time, so a person will help.")
        doctor = f"Dr. {CLINICIANS[self.specialty].split()[-1]}"
        return self.say(f"{doctor} has {COUNTS[count]} open{when}. Which suits you?")

    def start_task(self) -> ChatResponse:
        """Go to the first step after identity."""
        self.chosen, self.week = None, 0
        if self.path == "new_appointment":
            self.step, self.action = "specialty", "book"
            return self.say("Is this for primary care or orthopedics?")
        self.used("list_appointments", f"{len(self.visits)} upcoming" if self.visits else "None found")
        if not self.visits:
            self.step = "anything_else"
            return self.say("You have no upcoming visits. Would you like to book one?")
        visit = self.visits[-1]
        self.step, self.specialty = "change_visit", visit.specialty
        self.week = (visit.start.date() - SAMPLE_MONDAY).days // 7
        return self.say(f"You have {spoken(visit.start)}. Move it or cancel it?")

    def answer(self, raw: str, slot_id: str | None) -> ChatResponse:
        text = " ".join(raw.lower().split())
        if is_emergency(raw):
            self.step, self.path, self.chosen, self.emergency = "staff", "human", None, True
            self.used("emergency_check")
            return self.say(EMERGENCY, EMERGENCY_NOTE)
        if self.step in ("staff", "ended"):
            return self.say("This call has ended.")
        if PERSON.search(text):
            if self.verified:
                return self.hand_off("They will see what you've told me, so you won't need to repeat it.")
            return self.hand_off("They will see what you've told me and check who you are.")
        return getattr(self, f"at_{self.step}")(text, slot_id)

    def at_need(self, text: str, slot_id: str | None) -> ChatResponse:
        if CHANGE.search(text) or BOOK.search(text):
            self.unclear = 0
            self.path = "change_cancel" if CHANGE.search(text) else "new_appointment"
            if self.verified:
                return self.start_task()
            self.step = "identity"
            return self.say(ASK_IDENTITY)
        for pattern, answer in FAQ:
            if pattern.search(text):
                self.unclear, self.step, self.path = 0, "anything_else", "faq"
                self.used("search_faq")
                return self.say(answer, ANYTHING_ELSE)
        self.unclear += 1
        if self.unclear > 1:
            return self.hand_off("I'm not sure I can help with that, but they can.")
        self.step, self.path = "need", "none"
        return self.say(CLARIFY_NEED)

    def at_anything_else(self, text: str, slot_id: str | None) -> ChatResponse:
        if NO.match(text):
            self.step = "ended"
            return self.say(GOODBYE)
        if YES.fullmatch(text):
            self.step, self.path = "need", "none"
            return self.say(WHAT_ELSE)
        return self.at_need(text, slot_id)

    def at_identity(self, text: str, slot_id: str | None) -> ChatResponse:
        if "maya fernandes" in text and "1988" in text:
            self.verified = True
            self.used("find_patient")
            return self.start_task()
        self.failed_checks += 1
        self.used("find_patient", "No match")
        if self.failed_checks > 1:
            return self.hand_off("I couldn't confirm who you are, so a person will help.")
        return self.say(IDENTITY_INCOMPLETE)

    def at_specialty(self, text: str, slot_id: str | None) -> ChatResponse:
        if re.search(r"ortho|bone|knee|joint|back", text):
            self.specialty = "orthopedics"
        elif re.search(r"primary|check|general|family", text):
            self.specialty = "primary_care"
        else:
            return self.hand_off("I can't book that specialty myself.", "the right team")
        return self.offer_times()

    def at_choose_time(self, text: str, slot_id: str | None) -> ChatResponse:
        open_times = self.open_times()
        picked = next((t for t in open_times if t.isoformat(timespec="minutes") == slot_id), None)
        if picked is None:
            matches = [t for t in open_times if clock(t) in text] or [
                t for t in open_times if f"{t:%a}".lower() in text
            ]
            picked = matches[0] if len(matches) == 1 else None
        if picked is None and re.search(r"\b(none|neither|other|later)\b", text):
            if self.week:
                return self.hand_off("They can look further ahead in the diary.")
            self.week = 1
            return self.offer_times(" the week after")
        if picked is None:
            return self.say("Which of the open times would you like?")
        self.step, self.chosen = "confirm", picked
        return self.say(f"{spoken(picked)}. Shall I {'move you there' if self.action == 'move' else 'book it'}?")

    def at_change_visit(self, text: str, slot_id: str | None) -> ChatResponse:
        if "cancel" in text:
            self.step, self.action = "confirm", "cancel"
            return self.say(f"Cancel {spoken(self.visits[-1].start)}?")
        if CHANGE.search(text):
            self.action = "move"
            return self.offer_times()
        return self.say("Move it or cancel it?")

    def at_confirm(self, text: str, slot_id: str | None) -> ChatResponse:
        if NO.match(text):
            if self.action != "cancel":
                return self.offer_times()
            self.step = "anything_else"
            return self.say("Okay, your visit stays as it is.", ANYTHING_ELSE)
        if not YES.match(text):
            return self.say("Is that a yes or a no?")
        self.step = "anything_else"
        self.used({"book": "book_appointment", "move": "reschedule", "cancel": "cancel_appointment"}[self.action])
        if self.action != "book":
            self.visits.pop()
        if self.action == "cancel":
            return self.say("Your visit is cancelled.", ANYTHING_ELSE)
        self.visits.append(Visit(self.specialty, self.chosen))
        done = "Your visit is moved." if self.action == "move" else "You're booked."
        text = f"See you {spoken(self.chosen)}."
        self.chosen = None
        return self.say(text, f"{done} {ANYTHING_ELSE}")


calls: dict[str, Call] = {}


def start(call_id: str) -> ChatResponse:
    calls.pop(call_id, None)
    while len(calls) >= MAX_CALLS:
        del calls[next(iter(calls))]
    calls[call_id] = Call()
    return calls[call_id].say(start_call(call_id).messages[-1].text)


def reply(call_id: str, text: str, slot_id: str | None) -> ChatResponse:
    if call_id not in calls:
        start(call_id)
    return calls[call_id].answer(text, slot_id)
