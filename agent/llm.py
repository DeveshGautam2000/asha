"""The language model, reached through OpenRouter's OpenAI-compatible API."""

from functools import lru_cache

from openai import OpenAI, OpenAIError
from pydantic import BaseModel, ValidationError

from agent.config import get_settings

TIMEOUT_SECONDS = 20  # per model; the chat page gives up after 60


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
        max_retries=0,  # we try the backup model instead
    )


def ask_json[T: BaseModel](messages: list[dict[str, str]], answer: type[T]) -> T:
    """Ask for a reply in the shape of `answer`, trying the backup model if the main one fails."""
    settings = get_settings()
    # Thinking off is much faster. The backup may be a model that can't turn it off.
    choices = ((settings.llm_model, "none"), (settings.llm_backup_model, "low"))
    models = [(model, effort) for model, effort in choices if model]
    if not models:
        raise LLMError("LLM_MODEL is not set in .env")
    client = get_client()
    problems = []
    for model, effort in models:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=0,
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
    # "from None" because the original error can quote the conversation.
    raise LLMError("; ".join(problems)) from None
