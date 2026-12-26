from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from agent.config import Settings
from agent.prompts import GREETING
from api.main import app as agent_app
from mock_epic.main import app as epic_app

ROOT = Path(__file__).resolve().parent.parent
agent = TestClient(agent_app)


def test_both_servers_report_healthy():
    assert agent.get("/health").json() == {"status": "ok"}
    assert TestClient(epic_app).get("/health").json() == {"status": "ok"}


def test_chat_page_and_its_files_are_served():
    page = agent.get("/talk")
    assert page.status_code == 200
    assert "<title>Asha</title>" in page.text
    for path in ("talk.css", "talk.js", "icons/icon.svg", "icons/favicon-32.png", "icons/apple-touch-icon.png"):
        assert agent.get(f"/{path}").status_code == 200, path


def test_reset_returns_greeting():
    body = agent.post("/chat/reset", json={"call_id": "abc"}).json()
    assert body["message"] == {"text": GREETING, "note": None}


def test_chat_response_has_the_agreed_shape():
    body = agent.post("/chat", json={"call_id": "abc", "text": "Book a visit", "slot_id": None}).json()
    assert set(body) == {"message", "quick_replies", "diary", "visit", "state", "tool_calls"}
    assert body["state"]["ended"] is False


def test_chat_rejects_empty_text():
    assert agent.post("/chat", json={"call_id": "abc", "text": ""}).status_code == 422


def test_env_example_lists_every_setting():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    names = {line.split("=")[0].lower() for line in lines if line and not line.startswith("#")}
    assert names == set(Settings.model_fields)


def test_env_example_loads_and_today_can_be_fixed(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    settings = Settings(_env_file=ROOT / ".env.example")
    assert settings.asha_today is None
    assert settings.llm_api_key is None
    monkeypatch.setenv("ASHA_TODAY", "2027-01-04")
    assert Settings(_env_file=None).today() == date(2027, 1, 4)
