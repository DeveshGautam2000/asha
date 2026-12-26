"""Which staff team a patient is connected to."""

import re

FRONT_DESK = "the front desk"
NURSES = "the nursing team"
REFERRALS = "the specialist referrals team"

# For each team: words that name a specialty Asha can't book, then looser words that only help to pick the team.
SPECIALTY_TEAMS = [
    ("the dermatology team", r"dermatolog\w+|skin doctor", r"skin|rash|moles?|acne|eczema"),
    ("the cardiology team", r"cardiolog\w+|heart doctor", r"heart"),
    ("the dental team", r"dentists?|dental", r"tooth|teeth|gums?"),
    ("the eye care team", r"optician|ophthalmolog\w+|optometr\w+|eye doctor", r"eyes?|eyesight|vision|glasses"),
    ("the women's health team", r"gyna?ecolog\w+|ob ?gyn", r"pregnan\w+|periods?"),
    ("the children's team", r"pa?ediatric\w*", r"baby|toddler"),
    ("the neurology team", r"neurolog\w+", r"migraines?"),
    ("the mental health team", r"psychiatr\w+|psycholog\w+", r"anxiety|depress\w+|therap(?:y|ist)|counsell?\w+"),
    ("the urology team", r"urolog\w+", r"bladder"),
    ("the oncology team", r"oncolog\w+", r"cancer"),
    ("the ear, nose and throat team", r"ent", r"ears?|hearing|sinus\w*|tonsils?"),
    ("the physiotherapy team", r"physio\w*", r"(?!)"),
]
OTHER_SPECIALTY = re.compile(rf"\b(?:{'|'.join(named for _, named, _ in SPECIALTY_TEAMS)})\b")


def specialty_team(*texts: str) -> str:
    """The team for a specialty Asha can't book. The first text that names one wins."""
    for text in texts:
        for loose in (False, True):
            for team, named, related in SPECIALTY_TEAMS:
                if re.search(rf"\b(?:{related if loose else named})\b", text.lower()):
                    return team
    return REFERRALS
