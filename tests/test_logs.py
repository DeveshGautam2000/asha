import json
import logging
from datetime import date, timedelta

import httpx
import pytest

from agent import logs, tools
from agent.graph import start_call, take_turn
from agent.llm import LLMError
from agent.nodes import intent

MAYA = "Maya Fernandes, 14 March 1988"
PRIVATE = ["maya", "fernandes", "1988", "14 march", "14/03", "555-0100", "5550100"]


@pytest.fixture(autouse=True)
def connect(client, monkeypatch):
    monkeypatch.setattr(tools, "get_client", lambda: client)


def talk(*turns):
    state = start_call("call-1")
    for text in turns:
        state = take_turn(state, text)
    return state


def lines(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def assert_private(text):
    leaked = [detail for detail in PRIVATE if detail in text.lower()]
    assert not leaked, f"{leaked} in {text}"


# What is logged

def test_every_turn_logs_one_line(capsys):
    talk("Book a visit", MAYA)
    greeting, booking, identity = lines(capsys)
    assert greeting["nodes"] == ["greet"]
    assert booking["nodes"] == ["understand", "next_request", "ask_identity"]
    assert identity["nodes"] == ["check_identity", "new_appointment", "ask_anything_else"]
    for line in (greeting, booking, identity):
        assert (line["event"], line["level"], line["call_id"]) == ("turn", "info", "call-1")
        assert isinstance(line["latency_ms"], int)
        assert line["timestamp"]
    assert identity["intent"] == "new_appointment"
    [call] = identity["tool_calls"]
    assert (call["tool"], call["result"]) == ("find_patient", "1 match")
    assert isinstance(call["latency_ms"], int)


def test_handoffs_are_logged(capsys):
    talk("I have chest pain")
    last = lines(capsys)[-1]
    assert (last["nodes"], last["handoff_reason"], last["ended"]) == (["stop_for_emergency"], "emergency", True)


def test_a_failed_turn_is_logged_without_the_error_message(capsys, monkeypatch):
    def fail(messages, answer):
        raise LLMError(f"something about {MAYA}")

    monkeypatch.setattr(intent, "ask_json", fail)
    with pytest.raises(LLMError):
        talk(f"I'm {MAYA} and I'd like some help")
    output = capsys.readouterr().out
    last = json.loads(output.splitlines()[-1])
    assert (last["event"], last["level"], last["error"]) == ("turn_failed", "error", "LLMError")
    assert last["nodes"] == ["understand"]
    assert_private(output)


# What is not

@pytest.mark.parametrize("turns", [
    ["Book a visit", MAYA, "No, that's all"],
    ["Book a visit", "maya fernandes", "14/03/1988"],
    ["Book a visit", "Maya Fernandes, 1 January 1990", "Maya"],
    ["Change or cancel", "it's Maya", "call me on 555-0100, 14.03.88"],
    [f"Hi, it's {MAYA}, 555-0100. I have chest pain"],
])
def test_no_patient_details_reach_any_log(capsys, caplog, turns):
    with caplog.at_level(logging.DEBUG):
        talk(*turns)
    captured = capsys.readouterr()
    assert len(captured.out.splitlines()) == len(turns) + 1
    assert_private(captured.out + captured.err)
    assert_private("".join(record.getMessage() for record in caplog.records if record.name.startswith(("httpx", "httpcore", "openai", "agent"))))


def test_an_outage_does_not_leak_the_patients_address(engine, client_for, monkeypatch, capsys):
    broken = client_for(engine, error_rate=1)
    monkeypatch.setattr(tools, "get_client", lambda: broken)
    with pytest.raises(tools.EHRError) as error:
        talk("Book a visit", MAYA)
    assert_private(str(error.value))
    output = capsys.readouterr().out
    assert_private(output)
    assert json.loads(output.splitlines()[-1])["tool_calls"][0]["result"] == "EHRError"


def test_a_lost_connection_does_not_leak_either(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError(f"no route to {request.url}")

    offline = httpx.Client(base_url="http://epic.test", transport=httpx.MockTransport(refuse))
    monkeypatch.setattr(tools, "get_client", lambda: offline)
    with pytest.raises(tools.EHRError) as error:
        tools.find_patient(tools.PatientQuery(name="Maya Fernandes", birthdate="1988-03-14"))
    assert str(error.value) == "GET /Patient: ConnectError"
    assert error.value.__cause__ is None and error.value.__context__ is None


# The second guard, for anything logged by mistake

@pytest.mark.parametrize("value", [
    "born 14 March 1988", "DOB 14/03/1988", "1988-03-14", "March 14, 1988",
    "call 555-0100", "call 5550100", "+1 (212) 555-0100", "phone=555-0100",
    "GET http://epic/Patient?name=Maya+Fernandes&birthdate=1988-03-14",
])
def test_details_inside_text_are_masked(capsys, value):
    logs.log.info("oops", detail=value, nested={"list": [value]}, error=ValueError(value))
    output = capsys.readouterr().out
    assert logs.HIDDEN in output
    assert_private(output)


def test_private_fields_are_masked_whatever_they_hold(capsys):
    logs.log.info("oops", name="Maya", state={"messages": ["Maya"], "given_name": "Maya", "phone": "555-0100"})
    assert_private(capsys.readouterr().out)


def test_a_name_the_patient_just_gave_is_masked_anywhere(capsys):
    state = start_call("call-1")
    with logs.log_turn(state, {"Maya Fernandes", "Maya", "Fernandes"}):
        logs.log.warning("oops", detail="no slot for MAYA, or Ms Fernandes")
    assert_private(capsys.readouterr().out)


def test_useful_values_are_left_alone(capsys):
    visit = f"{date.today() + timedelta(days=5)}T10:00"
    logs.log.info("ok", slot=visit, count=3, flag=True, nothing=None, call_id="3f2b8c1e-5550-4100-9abc-1234567890ab")
    [line] = lines(capsys)
    assert (line["slot"], line["count"], line["flag"], line["nothing"]) == (visit, 3, True, None)
    assert line["call_id"] == "3f2b8c1e-5550-4100-9abc-1234567890ab"
