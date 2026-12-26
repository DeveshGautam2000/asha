"""Reading a name and date of birth out of what the patient typed.

Done in code rather than by the model, so these details aren't sent to a hosted service here.
"""

import re
from datetime import date

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
YEAR = r"(?P<year>\d{4}|\d{2})\b"
DAY = r"\b(?P<day>\d{1,2})(?:st|nd|rd|th)?"
MONTH_NAME = r"\b(?P<month>[a-z]{3,9})\b\.?"
DATE_FORMATS = [
    re.compile(r"\b(?P<year>\d{4})[-/.](?P<month>\d{1,2})[-/.](?P<day>\d{1,2})\b"),  # 1988-03-14
    re.compile(rf"{DAY}(?:\s+of)?[\s/.-]+{MONTH_NAME},?[\s/.-]*{YEAR}", re.I),  # 14 March 1988
    re.compile(rf"{MONTH_NAME}\s*{DAY},?\s+{YEAR}", re.I),  # March 14, 1988
    re.compile(rf"{DAY}\s*[/. -]\s*(?P<month>\d{{1,2}})\s*[/. -]\s*{YEAR}"),  # 14/03/1988
]

# Words around a name, as in "Hi, my name is ... and I was born on ..."
FILLER = set(
    "a actually and am birth birthdate birthday born date dob full hello hey hi i i'm im is it it's its me my name name's "
    "no of ok okay on oops sorry sure the thanks this was yes".split()
)
# Words that mean this isn't a name, as in "I don't remember"
NOT_A_NAME = set(
    "can can't cannot do don't dont forget forgot have how know need not remember that what when where who why "
    "won't you your".split()
)


def to_date(year: str, month: str, day: str, today: date) -> date | None:
    if month.isdigit():
        month_number = int(month)
    else:
        name = "sep" if month.lower() == "sept" else month.lower()
        month_number = next((i for i, full in enumerate(MONTHS, 1) if full.startswith(name)), 0)
    full_year = int(year)
    if len(year) == 2:
        full_year += 2000 if full_year <= today.year % 100 else 1900
    try:
        found = date(full_year, month_number, int(day))
    except ValueError:
        return None
    return found if date(1900, 1, 1) <= found <= today else None


def find_birthdate(text: str, today: date) -> tuple[date | None, str]:
    """Return the date, and the text without it. 03/04/1988 is read as 3 April, day first."""
    for pattern in DATE_FORMATS:
        for match in pattern.finditer(text):
            year, month, day = match["year"], match["month"], match["day"]
            found = to_date(year, month, day, today)
            if found is None and month.isdigit():
                found = to_date(year, day, month, today)  # 03/14/1988 can only be month first
            if found:
                return found, f"{text[: match.start()]} , {text[match.end() :]}"
    return None, text


def find_name(text: str) -> str | None:
    """Return a full name (at least two words), or None."""
    words = re.findall(r"[^\W\d_]+(?:['.-][^\W\d_]+)*", text.replace("\u2019", "'"))
    if any(word.lower() in NOT_A_NAME for word in words):
        return None
    name = [word for word in words if word.lower() not in FILLER]
    return " ".join(name) if 2 <= len(name) <= 5 else None


def read_details(text: str, today: date) -> tuple[str | None, date | None]:
    birthdate, rest = find_birthdate(text, today)
    if birthdate is None:  # so in "Maya, soon" the second part isn't taken for a surname
        return next((name for part in text.split(",") if (name := find_name(part))), None), None
    return find_name(rest), birthdate
