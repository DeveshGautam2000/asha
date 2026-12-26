import json

import httpx
import pytest
from openai import OpenAI
from pydantic import BaseModel, ConfigDict

from agent import llm
from agent.config import Settings


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    colour: str


GOOD = '{"colour": "blue"}'
MESSAGES = [{"role": "user", "content": "secret words"}]


def completion(content):
    choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
    return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [choice]})


@pytest.fixture
def openrouter(monkeypatch):
    """A pretend OpenRouter. Give it replies in order; it records the requests."""

    class Fake:
        replies: list = []
        requests: list = []

        def handle(self, request):
            self.requests.append(json.loads(request.content))
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    fake = Fake()
    fake.replies, fake.requests = [], []
    client = OpenAI(
        base_url="http://openrouter.test/v1", api_key="test", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(fake.handle)),
    )
    monkeypatch.setattr(llm, "get_client", lambda: client)
    use_settings(monkeypatch, llm_model="main", llm_backup_model="backup")
    return fake


def use_settings(monkeypatch, **values):
    settings = Settings(_env_file=None, **{"llm_model": None, "llm_backup_model": None, "llm_api_key": None, **values})
    monkeypatch.setattr(llm, "get_settings", lambda: settings)


def test_asks_for_json_in_the_right_shape(openrouter):
    openrouter.replies = [completion(GOOD)]
    assert llm.ask_json(MESSAGES, Answer) == Answer(colour="blue")
    [request] = openrouter.requests
    assert request["model"] == "main"
    assert request["messages"] == MESSAGES
    assert request["response_format"]["json_schema"]["strict"] is True
    schema = request["response_format"]["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["colour"]
    assert request["provider"] == {"require_parameters": True}
    assert request["reasoning"] == {"effort": "none"}


@pytest.mark.parametrize("failure", [
    httpx.Response(429, json={"error": {"message": "limit"}}),
    httpx.Response(503, text="down"),
    httpx.Response(200, json={"error": {"message": "provider failed"}}),
    httpx.ReadTimeout("slow"),
    httpx.ConnectError("offline"),
    completion("It is blue."),
    completion('{"color": "blue"}'),
    completion(None),
], ids=["limit", "server-error", "no-choices", "timeout", "offline", "not-json", "wrong-shape", "empty"])
def test_the_backup_model_is_tried_when_the_main_one_fails(openrouter, failure):
    openrouter.replies = [failure, completion(GOOD)]
    assert llm.ask_json(MESSAGES, Answer) == Answer(colour="blue")
    assert [(r["model"], r["reasoning"]["effort"]) for r in openrouter.requests] == [("main", "none"), ("backup", "low")]


def test_when_both_fail_the_error_does_not_repeat_the_conversation(openrouter):
    openrouter.replies = [completion("secret words"), httpx.Response(429, json={"error": {"message": "secret words"}})]
    with pytest.raises(llm.LLMError) as error:
        llm.ask_json(MESSAGES, Answer)
    assert str(error.value) == "main: ValidationError; backup: RateLimitError"
    assert error.value.__suppress_context__


def test_works_without_a_backup_model(openrouter, monkeypatch):
    use_settings(monkeypatch, llm_model="main")
    openrouter.replies = [httpx.Response(503, text="down")]
    with pytest.raises(llm.LLMError):
        llm.ask_json(MESSAGES, Answer)
    assert len(openrouter.requests) == 1


def test_a_missing_model_is_explained(monkeypatch):
    use_settings(monkeypatch)
    with pytest.raises(llm.LLMError, match="LLM_MODEL is not set"):
        llm.ask_json(MESSAGES, Answer)
