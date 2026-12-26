"""Typed tools for the patient record system. Nothing else in the agent talks to it."""

from datetime import date
from functools import lru_cache

import httpx
from pydantic import BaseModel, TypeAdapter

from agent.config import get_settings

TIMEOUT_SECONDS = 3


class PatientQuery(BaseModel):
    name: str
    birthdate: date


class PatientMatch(BaseModel):
    """Only the id: the agent has no need for the patient's other details."""

    id: int


@lru_cache
def get_client() -> httpx.Client:
    return httpx.Client(base_url=get_settings().mock_epic_url, timeout=TIMEOUT_SECONDS)


def find_patient(query: PatientQuery) -> PatientMatch | None:
    response = get_client().get("/Patient", params=query.model_dump(mode="json"))
    response.raise_for_status()
    matches = TypeAdapter(list[PatientMatch]).validate_json(response.content)
    return matches[0] if matches else None
