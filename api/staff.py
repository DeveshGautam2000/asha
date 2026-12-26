"""Staff sign-in. This is demo security, not enough for a real clinic: see README.md.

`only_staff` guards every staff address, so a new page or API is private without having to remember it.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from math import ceil
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from agent.logs import log
from api import store
from api.passwords import NO_PASSWORD, matches

COOKIE = "asha_staff"
SESSION_SECONDS = 8 * 60 * 60  # one working day, however busy
MAX_TRIES = 5
WAIT_SECONDS = 60
SIGN_IN_PAGE, SIGN_IN_API = "/staff/sign-in", "/api/staff/sign-in"

WRONG = "That email and password don't match. Please try again."
WAIT = "Too many tries. Please wait 1 minute, then try again."
NOT_SET_UP = "Staff sign in isn't set up yet. Add STAFF_PASSWORD to the .env file, then restart Asha."
SIGN_IN_FIRST = "Please sign in."


@dataclass(frozen=True)
class StaffSession:
    staff_id: int
    name: str
    role: str
    ends: float


@dataclass
class Tries:
    """Wrong tries in a row, for everyone together, so changing the email or the browser doesn't give more."""

    failed: int = 0
    wait_until: float = 0


sessions: dict[str, StaffSession] = {}  # in memory, so a restart signs everyone out
tries = Tries()
lock = Lock()


def signed_in(request: Request) -> StaffSession | None:
    session = sessions.get(request.cookies.get(COOKIE))
    return session if session and monotonic() < session.ends else None


async def only_staff(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    path = request.url.path
    is_api = path == "/api/staff" or path.startswith("/api/staff/")
    is_page = path == "/staff" or path.startswith("/staff/")
    if not (is_api or is_page):
        return await call_next(request)
    if path not in (SIGN_IN_PAGE, SIGN_IN_API) and not signed_in(request):
        if is_api:
            return JSONResponse({"detail": SIGN_IN_FIRST}, 401, {"Cache-Control": "no-store"})
        return RedirectResponse(f"{SIGN_IN_PAGE}?next={quote(path)}", 303, {"Cache-Control": "no-store"})
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"  # so Back shows nothing after signing out
    return response


class SignIn(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


router = APIRouter(prefix="/api/staff")


@router.post("/sign-in", status_code=204)
def sign_in(given: SignIn, request: Request, response: Response) -> None:
    if not store.staff_can_sign_in():
        raise HTTPException(503, NOT_SET_UP)
    with lock:  # one at a time, so sending many at once doesn't give more tries
        now = monotonic()
        if now < tries.wait_until:
            raise HTTPException(429, WAIT, {"Retry-After": str(ceil(tries.wait_until - now))})
        person = store.find_staff(given.email)
        password_hash = person and person.password_hash
        if not matches(given.password, password_hash or NO_PASSWORD) or not password_hash:
            tries.failed += 1
            log.info("staff_sign_in", result="wrong", failed=tries.failed)
            if tries.failed >= MAX_TRIES:
                tries.failed, tries.wait_until = 0, monotonic() + WAIT_SECONDS
                raise HTTPException(429, WAIT, {"Retry-After": str(WAIT_SECONDS)})
            raise HTTPException(401, WRONG)
        tries.failed = 0
        for token in [token for token, session in sessions.items() if session.ends <= now]:
            del sessions[token]
        sessions.pop(request.cookies.get(COOKIE), None)
        token = token_urlsafe(32)
        sessions[token] = StaffSession(person.id, person.name, person.role, now + SESSION_SECONDS)
    response.set_cookie(
        COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="lax", secure=request.url.scheme == "https",
    )
    log.info("staff_sign_in", result="ok")


@router.post("/sign-out", status_code=204)
def sign_out(request: Request, response: Response) -> None:
    sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, httponly=True, samesite="lax")
    log.info("staff_sign_out")
