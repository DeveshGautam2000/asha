import pytest

from agent import tools
from agent.graph import start_call, take_turn
from agent.nodes import identity, intent
from agent.prompts import ASK_IDENTITY, IDENTITY_INCOMPLETE, IDENTITY_NOT_FOUND
from mock_epic.seed import fake_patients

MAYA = "Maya Fernandes, 14 March 1988"


@pytest.fixture
def lookups(epic, monkeypatch):
    """Connect the agent to the test database, and record each lookup."""
    seen = []

    def find_patient(query):
        seen.append(query)
        return tools.find_patient(query)

    monkeypatch.setattr(identity, "find_patient", find_patient)
    return seen


def talk(*turns, state=None):
    state = state or start_call("abc")
    for text in turns:
        state = take_turn(state, text)
    return state


@pytest.mark.parametrize("button", ["Book a visit", "Change or cancel"])
def test_asks_who_the_patient_is_before_anything_about_visits(lookups, button):
    state = talk(button)
    assert state.messages[-1].text == ASK_IDENTITY
    assert state.awaiting == "identity"
    assert lookups == []


def test_questions_do_not_need_identity(lookups):
    state = talk("Where do I park?")
    assert state.awaiting is None
    assert state.asked_anything_else
    assert all(message.text != ASK_IDENTITY for message in state.messages)


def test_a_match_verifies_the_patient(lookups):
    state = talk("Book a visit", MAYA)
    assert state.verified_patient_id == 1
    assert state.intent == "new_appointment"
    assert state.verification_attempts == 0
    assert (state.awaiting, state.given_name, state.given_birthdate) == ("specialty", None, None)


def test_name_and_date_can_come_in_two_messages(lookups):
    state = talk("Book a visit", "Maya Fernandes")
    assert state.messages[-1].text == IDENTITY_INCOMPLETE
    assert talk("14/03/1988", state=state).verified_patient_id == 1
    assert len(lookups) == 1


def test_a_wrong_date_can_be_corrected(lookups):
    state = talk("Book a visit", "Maya Fernandes, 15 March 1988", "sorry, 14 March 1988")
    assert state.verified_patient_id == 1


def test_failed_verification_matches_the_sample_conversation(lookups):
    state = talk("Book a visit", "Maya")
    assert state.messages[-1].text == IDENTITY_INCOMPLETE
    assert state.handoff_reason is None
    state = talk("I don't remember", state=state)
    assert state.handoff_reason == "verification_failed"
    assert state.verification_attempts == 2
    assert state.verified_patient_id is None
    assert lookups == []


def test_two_wrong_matches_go_to_staff(lookups):
    state = talk("Book a visit", "Maya Fernandes, 1 January 1990", "Maya Fernandes, 2 January 1990")
    assert state.handoff_reason == "verification_failed"
    assert (state.verified_patient_id, state.awaiting, state.given_name, state.given_birthdate) == (None,) * 4
    assert len(lookups) == 2


def test_never_reveals_whether_a_patient_exists(lookups):
    known = talk("Book a visit", "Maya Fernandes, 1 January 1990").messages[-1]
    unknown = talk("Book a visit", "Nobody Here, 1 January 1990").messages[-1]
    assert known == unknown
    assert known.text == IDENTITY_NOT_FOUND


def test_asha_never_repeats_patient_details(lookups):
    state = talk("Book a visit", "Maya Fernandes, 15 March 1988", MAYA)
    said = " ".join(message.text for message in state.messages if message.role == "asha")
    phone = fake_patients()[0].phone
    assert not any(detail in said for detail in ("Maya", "Fernandes", "1988", phone))


def test_the_agent_only_receives_the_patients_id_name_and_phone(client, monkeypatch):
    monkeypatch.setattr(tools, "get_client", lambda: client)
    match = tools.find_patient(tools.PatientQuery(name="Maya Fernandes", birthdate="1988-03-14"))
    assert match.model_dump() == {"id": 1, "name": "Maya Fernandes", "phone": "555-0100"}  # the phone is for staff


def test_a_verified_patient_is_not_asked_again(lookups):
    state = talk("Book a visit", MAYA, "never mind", "Change or cancel")
    assert state.intent == "change_cancel"
    assert state.verified_patient_id == 1
    assert [message.text for message in state.messages].count(ASK_IDENTITY) == 1
    assert len(lookups) == 1


def test_details_are_not_sent_to_the_model(lookups, monkeypatch):
    def refuse(*args):
        raise AssertionError("the model was used")

    monkeypatch.setattr(intent, "ask_json", refuse)
    assert talk("Book a visit", MAYA).verified_patient_id == 1


@pytest.mark.parametrize("text", ["Talk to a person", "can I just speak to someone"])
def test_can_ask_for_a_person_instead(lookups, text):
    state = talk("Book a visit", text)
    assert state.handoff_reason == "human_requested"
    assert state.verification_attempts == 0


def test_other_requests_stay_queued_while_checking(lookups, monkeypatch):
    found = {"emergency": False, "requests": [{"intent": "change_cancel", "text": "move"}, {"intent": "faq", "text": "parking"}]}
    monkeypatch.setattr(intent, "ask_json", lambda messages, answer: answer.model_validate(found))
    state = talk("move my visit, and parking?")
    assert [request.intent for request in state.pending_requests] == ["faq"]
    state = talk(MAYA, state=state)
    assert [request.intent for request in state.pending_requests] == ["faq"]
    state = talk("never mind", state=state)
    assert (state.verified_patient_id, state.intent, state.pending_requests) == (1, "faq", [])


def test_an_outage_does_not_count_as_a_failed_attempt(engine, client_for, monkeypatch):
    broken = client_for(engine, error_rate=1)
    monkeypatch.setattr(tools, "get_client", lambda: broken)
    state = talk("Book a visit")
    after = take_turn(state, MAYA)
    assert (after.verification_attempts, after.verified_patient_id, after.handoff_reason) == (0, None, "ehr_error")
