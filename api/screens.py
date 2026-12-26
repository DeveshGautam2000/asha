"""Turns a call into one step of the Talk screen.

Asha's words in agent/prompts.py are written for a conversation, and staff read them later. The screen shows one
question at a time with buttons, so it has its own wording here, from design/Talk.dc.html.
"""

from collections.abc import Iterator

from pydantic import BaseModel

from agent import prompts
from agent.safety import is_emergency
from agent.state import Appointment, CallState, Message, Slot
from agent.times import clock, full, full_day
from api.schemas import Choice, Day, OpenTime, Said, Step, VisitSoFar

STEP_NUMBERS = {"id": 1, "clinic": 2, "time": 3, "confirm": 4}
CLINICS = {"primary_care": "primary care", "orthopedics": "orthopedics"}

BOOK = Choice(id="book", label="Book a visit", hint="See open times and choose one")
PERSON = Choice(id="person", label="Talk to a person")
NOT_EMERGENCY = Choice(id="not-emergency", label="This isn't an emergency, go back")
# Every label can also be typed, and is understood without the model.
CHOICES: dict[str, list[Choice]] = {
    "need": [
        BOOK,
        Choice(id="change", label="Change or cancel a visit", hint="Find it, then move it or cancel it"),
        Choice(id="question", label="Ask a question", hint="Parking, opening hours, insurance"),
    ],
    "question": [
        Choice(id="parking", label="Where do I park?"),
        Choice(id="hours", label="When are you open?"),
        Choice(id="bring", label="What should I bring?"),
        Choice(id="insurance", label="Do you take my insurance?"),
    ],
    "specialty": [
        Choice(id="primary_care", label="Primary care", hint="Check-ups, new symptoms, prescriptions"),
        Choice(id="orthopedics", label="Orthopedics", hint="Bones, joints, back and sports injuries"),
        Choice(id="other", label="Something else", hint="The front desk will help you"),
    ],
    "visit_reason": [
        Choice(id="knee", label="Knee"), Choice(id="back", label="Back"), Choice(id="shoulder", label="Shoulder"),
        Choice(id="elsewhere", label="Somewhere else"),
    ],
    "change": [
        Choice(id="move", label="Move it", hint="Choose another time"),
        Choice(id="cancel", label="Cancel it", hint="I'll ask you to confirm first"),
        Choice(id="keep", label="Keep it as it is"),
    ],
    "confirm_cancel": [Choice(id="yes", label="Yes, cancel it"), Choice(id="no", label="No, keep it")],
    "book_instead": [BOOK],
    "done": [Choice(id="more", label="I need something else")],
    "gone": [Choice(id="book", label="Book another visit"), Choice(id="finish", label="That's all, thanks")],
    "answer": [Choice(id="yes", label="Yes, thanks"), Choice(id="no", label="No, talk to a person")],
}
NO_TIMES = Choice(id="none", label="None of these work")

LOST = "Sorry, I lost our place. Please start again."
CANT_READ = (
    "Sorry, I can't read that right now. Please pick a button, or call 555-0142. "
    "In an emergency, call your local emergency number."
)
NOT_CAUGHT = "Sorry, I didn't catch that."


class Screen(BaseModel):
    step: Step
    line: str
    help: str | None = None
    error: str | None = None
    done: str | None = None
    choices: list[Choice] = []
    days: list[Day] = []


# ---------- What was said ----------

def just_said(state: CallState) -> list[Message]:
    """Everything Asha said since the patient last spoke."""
    said = []
    for message in reversed(state.messages):
        if message.role == "patient":
            break
        said.insert(0, message)
    return said


def words(messages: list[Message]) -> str:
    return " ".join(part for message in messages for part in (message.text, message.note) if part)


def joined(*parts: str | None) -> str | None:
    return " ".join(part for part in parts if part) or None


def problem(state: CallState) -> str | None:
    """Why Asha is asking the same thing again."""
    text = just_said(state)[-1].text
    if text == prompts.IDENTITY_NOT_FOUND:
        return "I couldn't find a match. Please check your name and date of birth."
    if text == prompts.IDENTITY_INCOMPLETE:
        if state.given_name:
            return "Please enter your date of birth, for example 14 March 1988."
        if state.given_birthdate:
            return "Please enter your first and last name."
        return "Please enter your full name and your date of birth."
    if text in (prompts.TIME_TAKEN, prompts.TIME_TAKEN_ONE_LEFT):
        return "Sorry, someone just took that time."
    if text == prompts.NOT_OPEN:
        return "Sorry, that time isn't open."
    if text == prompts.WHICH_TIME and not state.unclear_count:
        return "More than one time fits. Please pick one."
    return NOT_CAUGHT if state.unclear_count else None


# ---------- Each step ----------

def with_doctor(slot: Slot) -> str:
    return f"{full(slot.start)} with {slot.clinician}."


def visit_choice(visit: Appointment) -> Choice:
    slot = visit.slot
    return Choice(id=f"slot-{slot.id}", label=full(slot.start), hint=f"{slot.clinician}, {CLINICS[slot.specialty]}")


def by_day(slots: list[Slot]) -> list[Day]:
    days: dict[str, list[OpenTime]] = {}
    for slot in slots:
        label = f"{clock(slot.start)} {slot.start:%p}"
        days.setdefault(full_day(slot.start), []).append(OpenTime(id=f"slot-{slot.id}", label=label))
    return [Day(label=label, slots=times) for label, times in days.items()]


def time_choices(state: CallState) -> list[Choice]:
    more = {"later": "See later times", "other_doctor": "See another doctor's times"}
    later = [Choice(id="later", label=more[state.more_times])] if state.more_times else []
    return [*later, NO_TIMES]


def ask_step(state: CallState) -> Screen:
    """The question Asha is waiting to hear the answer to."""
    target = state.target_appointment
    choices = CHOICES.get(state.awaiting, [])
    match state.awaiting:
        case "identity":
            return Screen(
                step="id", line="First, who is the visit for?",
                help="We ask so that nobody else can see or change your visits.",
            )
        case "specialty":
            return Screen(
                step="clinic", line="Which clinic do you need?", choices=choices,
                help="Not sure? Choose primary care and they will guide you.",
            )
        case "visit_reason":
            return Screen(
                step="clinic", line="Where is the problem?", choices=choices, help="For example, your knee or your back.",
            )
        case "time":
            slots = state.candidate_slots
            length = " Each visit is one hour." if {slot.minutes for slot in slots} == {60} else ""
            return Screen(
                step="time", line="Which time suits you?", days=by_day(slots), choices=time_choices(state),
                help=f"{slots[0].clinician} has {'these times' if len(slots) > 1 else 'this time'} open.{length}",
            )
        case "confirm":
            slot = state.chosen_slot
            question, yes = ("Move your visit here?", "move") if target else ("Shall I book it?", "book")
            return Screen(
                step="confirm", line=f"{full(slot.start)}. {question}",
                help=f"{slot.clinician}, {CLINICS[slot.specialty]}. Nothing is {yes}{'d' if target else 'ed'} until you say yes.",
                choices=[Choice(id="yes", label=f"Yes, {yes} it"), Choice(id="no", label="Choose another time")],
            )
        case "which_visit":
            return Screen(
                step="manage", line="Which visit do you want to change?",
                choices=[visit_choice(visit) for visit in state.upcoming],
            )
        case "change":
            return Screen(
                step="manage", line="Is this the visit you want to change?", help=with_doctor(target.slot), choices=choices,
            )
        case "confirm_cancel":
            return Screen(
                step="cancel", line=f"Cancel your visit on {full(target.slot.start)}?", choices=choices,
                help="Someone else will be able to take this time.",
            )
        case "book_instead":
            return Screen(
                step="manage", line="You have no upcoming visits", help="Would you like to book one?", choices=choices,
            )
    raise ValueError(f"No screen for {state.awaiting}")


def finished_step(said: list[Message]) -> tuple[Message | None, list[Message]]:
    """What Asha just finished, a booking before an answer, and whatever else she said."""
    def importance(message: Message) -> int:
        if message.note in (prompts.BOOKED, prompts.MOVED) or message.text == prompts.CANCELLED:
            return 0
        return 2 if message.text in (prompts.NOTHING_BOOKED, prompts.VISIT_STAYS) else 1

    if not said:
        return None, []
    main = min(said, key=importance)
    return main, [message for message in said if message is not main]


def after_a_request(state: CallState, said: list[Message]) -> Screen:
    """Asha has finished something, and asked if anything else is needed."""
    main, others = finished_step(said)
    extra = words(others)
    if main and main.note in (prompts.BOOKED, prompts.MOVED):
        slot = state.booked_visit.slot
        return Screen(
            step="done", line=f"See you {full(slot.start)}", help=joined(f"With {slot.clinician}.", extra),
            done=main.note.rstrip("."), choices=CHOICES["done"],
        )
    if main and main.text == prompts.CANCELLED:
        return Screen(
            step="gone", line="Your visit is cancelled", choices=CHOICES["gone"], done="Cancelled",
            help=joined(extra, "You can book again whenever you are ready."),
        )
    if main and main.text not in (prompts.NOTHING_BOOKED, prompts.VISIT_STAYS):
        return Screen(
            step="answer", line=main.text, help=joined(extra, "Did that answer your question?"), choices=CHOICES["answer"],
        )
    return Screen(step="need", line=prompts.WHAT_ELSE, help=joined(main and main.text, extra), choices=CHOICES["need"])


def ending(state: CallState) -> Screen:
    if state.handoff_reason == "emergency":
        return Screen(
            step="sos", line="Call your local emergency number now",
            help="What you described may be an emergency. I have stopped the booking and told the front desk.",
            choices=[NOT_EMERGENCY],
        )
    if state.handoff_reason:
        return Screen(
            step="staff", line=f"I'm connecting you to {state.handoff_team}",
            help=joined("Please stay here.", just_said(state)[-1].note),
        )
    return Screen(step="need", line=prompts.GOODBYE)


def screen(state: CallState) -> Screen:
    *earlier, last = just_said(state)
    if state.ended:
        shown = ending(state)
    elif state.awaiting:
        shown = ask_step(state)
    elif last.text == prompts.ANYTHING_ELSE:
        return after_a_request(state, earlier)
    elif last.text == prompts.ASK_QUESTION:
        shown = Screen(step="ask", line=last.text, choices=CHOICES["question"])
    else:
        started = state.asked_anything_else
        shown = Screen(
            step="need", line=prompts.WHAT_ELSE if started else "Hello, I'm Asha. What do you need today?",
            help="Choose one, or type it in your own words below.", choices=CHOICES["need"],
        )
    if not state.ended:
        shown.error = problem(state)
    if earlier and shown.step != "sos":  # such as an answer to a question, before the next step
        shown.help = joined(words(earlier), shown.help)
    return shown


# ---------- The panel ----------

def visit_so_far(state: CallState) -> VisitSoFar:
    """What Asha has understood about the visit being booked, moved or cancelled."""
    visit = VisitSoFar(who=state.patient_name)
    slot = when = None
    if state.awaiting in ("visit_reason", "time", "confirm"):
        visit.clinic = CLINICS[state.specialty].capitalize()
        when = state.chosen_slot
        slot = when or next(iter(state.candidate_slots), None)
    elif state.awaiting in ("change", "confirm_cancel"):
        slot = when = state.target_appointment.slot
    elif not state.ended and screen(state).step == "done":
        slot = when = state.booked_visit.slot
    if slot:
        visit.clinic, visit.doctor = CLINICS[slot.specialty].capitalize(), slot.clinician
    visit.when = full(when.start) if when else None

    if state.patient_name and state.awaiting in ("specialty", "visit_reason", "time", "confirm"):
        visit.can_change.append("who")
    if state.awaiting in ("time", "confirm") and not state.target_appointment:
        visit.can_change.append("clinic")
    if state.awaiting == "confirm":
        visit.can_change.append("when")
    return visit


ASKS_WHO = (prompts.ASK_IDENTITY, prompts.IDENTITY_INCOMPLETE, prompts.IDENTITY_NOT_FOUND)
NOT_DETAILS = ("Back", PERSON.label)


def conversation(state: CallState) -> list[Said]:
    """Everything said, without the name and date of birth the patient gave."""
    return [
        Said(
            who="Asha" if message.role == "asha" else "You",
            text="Name and date of birth given" if is_identity else words([message]),
        )
        for message, is_identity in with_identity(state)
    ]


def with_identity(state: CallState) -> Iterator[tuple[Message, bool]]:
    """Each message, and whether it answers the identity question."""
    asked = ""
    for message in state.messages:
        if message.role == "asha":
            asked = message.text
        gives_details = message.role == "patient" and asked in ASKS_WHO
        yield message, gives_details and message.text not in NOT_DETAILS and not is_emergency(message.text)


# ---------- What was chosen ----------

def chosen(state: CallState, choice: str) -> tuple[str, int | None] | None:
    """What the patient says by choosing this, and the time it stands for. None if it isn't on offer now."""
    if state.ended:
        return None
    for slot in [*state.candidate_slots, *(visit.slot for visit in state.upcoming)]:
        if choice == f"slot-{slot.id}" and state.awaiting in ("time", "which_visit"):
            return full(slot.start), slot.id
    on_offer = {option.id: option.label for option in [PERSON, *screen(state).choices]}
    return (on_offer[choice], None) if choice in on_offer else None
