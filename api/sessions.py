"""Which patient has been verified in each browser. Kept in memory, so a restart asks again.

The cookie holds only a random token, which page scripts can't read.
"""

from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from fastapi import Request, Response

from agent.state import Appointment

COOKIE = "asha_patient"
MAX_IDLE_SECONDS = 30 * 60  # people share computers
MAX_SESSIONS = 500


@dataclass
class PatientSession:
    patient_id: int | None = None
    name: str | None = None
    phone: str | None = None
    failed_tries: int = 0
    cancelled: dict[int, Appointment] = field(default_factory=dict)  # in this session, so they can be undone
    last_used: float = field(default_factory=monotonic)


sessions: dict[str, PatientSession] = {}
lock = Lock()


def find(request: Request) -> PatientSession | None:
    """The browser's session, unless it has been left alone too long."""
    token = request.cookies.get(COOKIE)
    with lock:
        session = sessions.get(token)
        if session and monotonic() - session.last_used > MAX_IDLE_SECONDS:
            session = sessions.pop(token) and None
        if session:
            session.last_used = monotonic()
        return session


def replace(request: Request, response: Response, session: PatientSession) -> PatientSession:
    """Start a new session with a new token, and forget the old one."""
    token = token_urlsafe(32)
    with lock:
        sessions.pop(request.cookies.get(COOKIE), None)
        while len(sessions) >= MAX_SESSIONS:
            del sessions[min(sessions, key=lambda key: sessions[key].last_used)]
        sessions[token] = session
    # No end date, so it goes when the browser closes. "strict" stops other sites from using it.
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return session


def sign_out(request: Request, response: Response) -> None:
    with lock:
        sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, httponly=True, samesite="strict")
