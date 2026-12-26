"""Passing the call to staff, with a short summary so the patient doesn't have to repeat themselves."""

from agent.logs import tool_call
from agent.nodes.intent import BUTTONS
from agent.prompts import EMERGENCY, EMERGENCY_NOTE, HANDOFF_NOTES, NOT_VERIFIED_NOTE, UNCONFIRMED_NOTE, connecting_to
from agent.state import Alert, CallState, Message
from agent.teams import FRONT_DESK, NURSES, specialty_team
from agent.times import spoken

MAX_QUOTE = 160
SPECIALTIES = {"primary_care": "a primary care visit", "orthopedics": "an orthopedics visit", None: "a visit"}


def choose_team(state: CallState) -> str:
    if state.handoff_reason == "medical_question":
        return NURSES
    if state.handoff_reason == "other_specialty":
        return specialty_team(last_said(state), state.request_text or "")
    return FRONT_DESK


def last_said(state: CallState) -> str:
    return next((message.text for message in reversed(state.messages) if message.role == "patient"), "")


def quote(text: str | None) -> str:
    """The patient's words, unless they only pressed a button."""
    text = " ".join((text or "").split())
    if not text or text.lower() in BUTTONS:
        return ""
    return f': "{text[:MAX_QUOTE].rstrip(" .!?")}"'


def goal(state: CallState) -> str:
    """What the patient was in the middle of, if anything."""
    if state.intent == "new_appointment":
        about = f" about: {state.visit_reason.strip(' .!?')}" if state.visit_reason else ""
        return f"book {SPECIALTIES[state.specialty]}{about}"
    if state.intent == "change_cancel":
        visit = state.target_appointment
        return f"change or cancel their visit on {spoken(visit.slot.start)}" if visit else "change or cancel a visit"
    return ""


def need(state: CallState, team: str) -> str:
    doing, asked = goal(state), quote(state.request_text)
    match state.handoff_reason:
        case "emergency":
            text = f"Possible emergency, told to call the local emergency number{quote(last_said(state))}"
        case "human_requested":
            text = f"Wanted to {doing}, then asked for a person" if doing else f"Asked for a person{asked}"
        case "other_specialty":
            said = quote(last_said(state)) if "something else" not in last_said(state).lower() else ""
            text = f"Wants a specialty Asha can't book, sent to {team}{said or asked}"
        case "verification_failed":
            text = f"Wanted to {doing}{asked}"
        case "ehr_error":
            text = f"Wanted to {doing}, but the record system stopped answering"
        case "no_suitable_time":
            text = f"Wants to {doing}, but none of the open times suited"
        case "low_faq_confidence":
            text = f"Asked something Asha couldn't answer{asked}"
        case "medical_question":
            text = f"Asked for medical advice{asked}"
        case _:
            text = f"Asha couldn't understand what they need{quote(last_said(state))}"
    waiting = [request.text.strip(" .!?") for request in state.pending_requests if request.intent != "human"]
    if waiting:
        text += f"; also asked: {'; '.join(waiting)}"
    return f"{text}."


def summarise(state: CallState, team: str) -> str:
    """Three sentences for staff: who, what they want, and what was already done. Never logged."""
    if state.verified_patient_id is not None:
        who = f"Verified patient, record {state.verified_patient_id}."
    elif state.handoff_reason == "verification_failed":
        who = f"Caller not verified after {state.verification_attempts} tries."
    else:
        who = "Caller not verified."
    done = f"Already done: {'; '.join(state.done)}" if state.done else "Nothing has been changed or booked"
    if state.unconfirmed:
        check = f"lease check the diary, as {state.unconfirmed} may or may not have gone through"
        done = f"{done}; p{check}" if state.done else f"P{check}"
    earlier = "".join(
        f" Earlier in this call: possible emergency{quote(alert.said)}, {alert.team} was alerted." for alert in state.alerts
    )
    return f"{who} {need(state, team)} {done}.{earlier}"


def end_with_staff(state: CallState, team: str) -> dict:
    with tool_call("handoff") as call:
        summary = summarise(state, team)
        call.result = f"Summary ready for {team.removeprefix('the ')}"
    return {
        "ended": True, "awaiting": None, "pending_requests": [], "candidate_slots": [], "chosen_slot": None,
        "handoff_team": team, "handoff_summary": summary,
    }


def hand_off(state: CallState) -> dict:
    """End the call. An earlier step has already set `handoff_reason`."""
    team = choose_team(state)
    note = HANDOFF_NOTES.get(state.handoff_reason)
    if state.handoff_reason == "human_requested" and state.verified_patient_id is None:
        note = NOT_VERIFIED_NOTE
    if state.unconfirmed:
        note = UNCONFIRMED_NOTE
    message = Message(role="asha", text=connecting_to(team), note=note)
    return {**end_with_staff(state, team), "messages": [message]}


def stop_for_emergency(state: CallState) -> dict:
    """Drop everything and send the patient to emergency services."""
    state = state.model_copy(update={"handoff_reason": "emergency"})
    message = Message(role="asha", text=EMERGENCY, note=EMERGENCY_NOTE)
    ending = end_with_staff(state, FRONT_DESK)
    alert = Alert(team=FRONT_DESK, summary=ending["handoff_summary"], said=last_said(state))
    return {**ending, "handoff_reason": "emergency", "alerts": [*state.alerts, alert], "messages": [message]}
