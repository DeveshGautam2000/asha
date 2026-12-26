"""Saying appointment times, and working out which offered time a patient means."""

import re
from datetime import datetime

MONTH = r"(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*"
WEEKDAY = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:s|nes|r|rs|ur)?(?:day)?s?\b")
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_OF_MONTH = re.compile(rf"\b(\d{{1,2}})(?:(?:st|nd|rd|th)\b| (?=(?:of )?{MONTH}\b))|\b{MONTH} (\d{{1,2}})\b(?!:)")
CLOCK = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))? ?(am|pm|a\.m|p\.m)?\b")
PLACES = [
    (re.compile(r"\b(?:first|earliest|soonest)\b"), 0),
    (re.compile(r"\bsecond\b"), 1),
    (re.compile(r"\bthird\b"), 2),
    (re.compile(r"\b(?:last|latest)\b"), -1),
]
# "Not Tuesday" names a time the patient doesn't want.
NEGATED = re.compile(r"\b(?:not|no|cannot|except|but|before|after)\b|n't\b|\b(?:cant|dont|wont)\b")
CORRECTION = re.compile(r"^(?:no|nope|actually|wait|sorry)\b[ ,.]*")


def clock(when: datetime) -> str:
    return f"{when.hour % 12 or 12}:{when:%M}"


def dated(when: datetime) -> str:
    """For the reply buttons."""
    return f"{when:%a} {when.day} {when:%b}, {clock(when)} {when:%p}"


def spoken(when: datetime) -> str:
    return f"{when:%a} {when.day} {when:%b} at {clock(when)} {when:%p}"


def full_day(when: datetime) -> str:
    return f"{when:%A} {when.day} {when:%B}"


def full(when: datetime) -> str:
    """For the Talk screen, where there is room for whole words."""
    return f"{full_day(when)} at {clock(when)} {when:%p}"


def full_date(when: datetime) -> str:
    return f"{when.day} {when:%B} {when.year}"


def length(minutes: int) -> str:
    known = {30: "half an hour", 60: "one hour", 90: "an hour and a half", 120: "two hours"}
    return known.get(minutes, f"{minutes} minutes")


def named_times(text: str, times: list[datetime]) -> list[int] | None:
    """Return the positions of the times the text could mean, or None if it doesn't clearly name one."""
    text = " ".join(text.lower().replace("\u2019", "'").split())
    while (shorter := CORRECTION.sub("", text)) != text:
        text = shorter
    if NEGATED.search(text):
        return None

    dates = {int(first or second) for first, second in DAY_OF_MONTH.findall(text)}
    rest = DAY_OF_MONTH.sub(" ", text)
    weekdays = {WEEKDAYS.index(name) for name in WEEKDAY.findall(rest)}
    clocks = [(int(hour), minute, half[:1]) for hour, minute, half in CLOCK.findall(rest)]
    morning, afternoon = "morning" in rest, "afternoon" in rest

    if not (dates or weekdays or clocks or morning or afternoon):
        for pattern, position in PLACES:
            if pattern.search(rest):
                return [range(len(times))[position]] if -len(times) <= position < len(times) else []
        return None

    def fits(when: datetime) -> bool:
        return (
            (not dates or when.day in dates)
            and (not weekdays or when.weekday() in weekdays)
            and (not clocks or any(same_time(when, *said) for said in clocks))
            and (morning == afternoon or (when.hour < 12) == morning)
        )

    return [position for position, when in enumerate(times) if fits(when)]


def same_time(when: datetime, hour: int, minute: str, half: str) -> bool:
    if half and (when.hour < 12) != (half == "a"):
        return False
    same_hour = hour == when.hour or hour == (when.hour % 12 or 12)
    return same_hour and (not minute or int(minute) == when.minute)
