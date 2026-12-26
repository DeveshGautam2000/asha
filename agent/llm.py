"""The language model, reached through OpenRouter's OpenAI-compatible API."""

import time
from functools import lru_cache

from openai import OpenAI, OpenAIError, RateLimitError
from pydantic import BaseModel, ValidationError

from agent.config import get_settings
from agent.logs import tool_call
from agent.state import CallState

TIMEOUT_SECONDS = 20  # for one model
TOTAL_SECONDS = 50  # for all of them together; the Talk screen gives up after 60


class LLMError(Exception):
    """No model gave a usable answer. The message never includes what the patient said."""


@lru_cache
def get_client() -> OpenAI:
    settings = get_settings()
    if settings.llm_api_key is None:
        raise LLMError("LLM_API_KEY is not set in .env")
    return OpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key.get_secret_value(),
        timeout=TIMEOUT_SECONDS,
        max_retries=0,  # we try the backup models instead
    )


def is_free(model: str) -> bool:
    return model.endswith((":free", "/free"))


def about_last_message(state: CallState, instructions: str) -> list[dict[str, str]]:
    """What to send the model: only the patient's last message, and Asha's line before it for context."""
    messages = [{"role": "system", "content": instructions}]
    if len(state.messages) > 1:
        messages.append({"role": "assistant", "content": state.messages[-2].text})
    messages.append({"role": "user", "content": state.messages[-1].text})
    return messages


def ask_json[T: BaseModel](messages: list[dict[str, str]], answer: type[T]) -> T:
    """Ask for a reply in the shape of `answer`.

    If the main model fails, each backup is tried in turn, then the main model once more.
    """
    settings = get_settings()
    if not settings.llm_model:
        raise LLMError("LLM_MODEL is not set in .env")
    # Thinking off is much faster, but some of the backups can't turn it off.
    main = (settings.llm_model, "none")
    backups = [(name.strip(), "low") for name in settings.llm_backup_models.split(",") if name.strip()]
    client = get_client()
    problems = []
    free_limit_reached = False
    deadline = time.monotonic() + TOTAL_SECONDS
    for model, effort in [main, *backups, main]:
        if free_limit_reached and is_free(model):
            continue
        time_left = deadline - time.monotonic()
        if time_left < 1:
            problems.append("out of time")
            break
        try:
            with tool_call(f"model {model}"):
                response = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    temperature=0,
                    timeout=min(TIMEOUT_SECONDS, time_left),
                    max_tokens=4000,  # free models often think first, which counts towards this
                    response_format={
                        "type": "json_schema",
                        "json_schema": {"name": answer.__name__, "strict": True, "schema": answer.model_json_schema()},
                    },
                    extra_body={
                        # Only use providers that really support response_format.
                        "provider": {"require_parameters": True},
                        "reasoning": {"effort": effort},
                    },
                )
                # OpenRouter can report a provider's failure as a reply without choices.
                content = response.choices[0].message.content if response.choices else None
                return answer.model_validate_json(content or "")
        except (OpenAIError, ValidationError) as error:
            problems.append(f"{model}: {type(error).__name__}")
            # All of OpenRouter's free models share one daily limit, so don't try the others.
            if isinstance(error, RateLimitError) and "free-models-per-day" in str(error):
                free_limit_reached = True
    # "from None" because the original error can quote the conversation.
    raise LLMError("; ".join(problems)) from None
