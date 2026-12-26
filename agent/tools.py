"""Typed tools for the patient record system. Nothing else in the agent talks to it."""

from datetime import date
from functools import lru_cache

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter

from agent.config import get_settings
from agent.logs import tool_call

TIMEOUT_SECONDS = 3


class EHRError(Exception):
    """The patient record system failed. The message never includes the web address, which can name the patient."""


class PatientQuery(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    name: str
    birthdate: date


class PatientMatch(BaseModel):
    """Only the id: the agent has no need for the patient's other details."""

    id: int


@lru_cache
def get_client() -> httpx.Client:
    return httpx.Client(base_url=get_settings().mock_epic_url, timeout=TIMEOUT_SECONDS)


def request(method: str, path: str, **details) -> httpx.Response:
    problem = None
    try:
        response = get_client().request(method, path, **details)
        if response.is_success:
            return response
        problem = str(response.status_code)
    except httpx.HTTPError as error:
        problem = type(error).__name__
    raise EHRError(f"{method} {path}: {problem}")


def find_patient(query: PatientQuery) -> PatientMatch | None:
    with tool_call("find_patient") as call:
        response = request("GET", "/Patient", params=query.model_dump(mode="json"))
        matches = TypeAdapter(list[PatientMatch]).validate_json(response.content)
        call.result = "1 match" if matches else "no match"
        return matches[0] if matches else None
