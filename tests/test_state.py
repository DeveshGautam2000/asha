import json

import pytest
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agent.state import Appointment, CallState, Message, Request, Slot

SLOT = Slot(id=38, start="2027-01-05T10:00", minutes=60, clinician="Dr. Lena Ortiz", clinician_id=1, specialty="primary_care")


def full_state() -> CallState:
    return CallState(
        call_id="abc",
        messages=[
            Message(role="asha", text="See you Tue 5 Jan at 10:00 AM.", note="You're booked."),
            Message(role="patient", text="Thanks, José 👍"),
        ],
        intent="change_cancel",
        request_text="move my visit",
        pending_requests=[Request(intent="faq", text="where do I park?")],
        unclear_count=1,
        awaiting="identity",
        given_name="Maya Fernandes",
        given_birthdate="1988-03-14",
        verified_patient_id=1,
        verification_attempts=1,
        specialty="primary_care",
        candidate_slots=[SLOT],
        chosen_slot=SLOT,
        target_appointment=Appointment(id=1, slot=SLOT),
        handoff_reason="ehr_error",
        ended=True,
    )


def test_holds_everything_the_spec_lists():
    assert set(CallState.model_fields) == {
        "call_id", "messages", "intent", "request_text", "pending_requests", "unclear_count", "awaiting", "given_name", "given_birthdate", "verified_patient_id", "patient_name", "patient_phone", "verification_attempts", "specialty",
        "visit_reason", "candidate_slots", "search_from", "picked_slot_id", "chosen_slot", "booking_key", "more_times", "seen_clinicians",
        "tool_calls", "upcoming", "target_appointment", "booked_visit", "done", "unconfirmed", "handoff_reason", "handoff_team", "handoff_summary", "alerts", "asked_anything_else", "ended",
    }


def test_a_new_call_knows_nothing():
    state = CallState(call_id="abc")
    assert state.model_dump(exclude_defaults=True) == {"call_id": "abc"}
    assert state.verified_patient_id is None
    assert state.ended is False


def test_calls_do_not_share_lists():
    first, second = CallState(call_id="a"), CallState(call_id="b")
    first.messages.append(Message(role="patient", text="Hello"))
    assert second.messages == []
    assert CallState(call_id="c").messages == []


@pytest.mark.parametrize("state", [CallState(call_id="abc"), full_state()])
def test_survives_a_round_trip_through_json(state):
    text = state.model_dump_json()
    assert CallState.model_validate_json(text) == state
    assert CallState.model_validate(json.loads(text)) == state


@pytest.mark.parametrize("change", [
    {"call_id": ""},
    {"intent": "book"},
    {"specialty": "cardiology"},
    {"handoff_reason": "bored"},
    {"verification_attempts": -1},
    {"messages": [{"role": "doctor", "text": "Hi"}]},
    {"verified": True},
])
def test_unknown_fields_and_values_are_rejected(change):
    with pytest.raises(ValidationError):
        CallState(**{"call_id": "abc", **change})


def test_changing_a_field_is_checked_too():
    state = CallState(call_id="abc")
    state.intent = "faq"
    with pytest.raises(ValidationError):
        state.intent = "weather"


def test_a_call_cannot_end_without_asking_if_anything_else_is_needed():
    with pytest.raises(ValidationError, match="anything else"):
        CallState(call_id="abc", ended=True)
    with pytest.raises(ValidationError, match="anything else"):
        CallState(call_id="abc").ended = True
    assert CallState(call_id="abc", ended=True, asked_anything_else=True).ended
    assert CallState(call_id="abc", ended=True, handoff_reason="emergency").ended


def test_langgraph_nodes_share_the_state():
    def understand(state: CallState) -> dict:
        assert state.messages[-1].text == "Book a visit"
        return {"intent": "new_appointment", "messages": [Message(role="asha", text="Which specialty?")]}

    def finish(state: CallState) -> dict:
        assert state.intent == "new_appointment"
        return {"chosen_slot": SLOT, "messages": [Message(role="asha", text="Goodbye.")],
                "asked_anything_else": True, "ended": True}

    graph = StateGraph(CallState)
    graph.add_node("understand", understand)
    graph.add_node("finish", finish)
    graph.add_edge(START, "understand")
    graph.add_edge("understand", "finish")
    graph.add_edge("finish", END)

    start = CallState(call_id="abc", messages=[Message(role="patient", text="Book a visit")])
    result = CallState.model_validate(graph.compile().invoke(start))
    assert [message.text for message in result.messages] == ["Book a visit", "Which specialty?", "Goodbye."]
    assert (result.intent, result.chosen_slot, result.ended) == ("new_appointment", SLOT, True)
    assert CallState.model_validate_json(result.model_dump_json()) == result
