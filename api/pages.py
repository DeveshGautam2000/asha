"""The app's pages. Each one is its own content inside a shared patient header or staff menu.

The parts are plain HTML in ui/pages/, put together here, so there is no build step.
"""

from html import escape
from pathlib import Path
from string import Template

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from api.staff import StaffSession, signed_in

PARTS = Path(__file__).resolve().parent.parent / "ui" / "pages"
PATIENT_LINKS = {
    "larger": '<button class="link" id="text-size" type="button">Larger text</button>',
    "visits": '<a href="/visits">My visits</a>',
    "talk": '<a href="/talk">Talk to Asha</a>',
    "person": '<button class="btn btn-secondary btn-small" id="person" type="button">Talk to a person</button>',
    "sign-out": '<button class="link" id="sign-out" type="button" hidden>Sign out</button>',
    "call": '<a href="tel:5550142">Call 555-0142</a>',
}
STAFF_PAGES = {
    "/staff": "Front desk",
    "/staff/diary": "Diary",
    "/staff/calls": "Calls",
    "/staff/answers": "Answers",
    "/staff/tests": "Tests",
}
# The others say they aren't built yet.
BUILT = {"/staff": "desk", "/staff/diary": "diary", "/staff/calls": "calls", "/staff/answers": "answers"}


def part(file: str, /, **values: str) -> str:
    """Fill in one file. The values are HTML, so escape any text that isn't ours."""
    return Template((PARTS / f"{file}.html").read_text(encoding="utf-8")).substitute(values)


def patient_page(title: str, content: str, links: list[str], status: int = 200, footer: str = "") -> HTMLResponse:
    shown = "\n  ".join(PATIENT_LINKS[name] for name in links)
    head = part("head", title=escape(f"{title} - Asha"))
    return HTMLResponse(part("patient", head=head, links=shown, content=content, footer=footer), status)


def staff_page(path: str, content: str, person: StaffSession) -> HTMLResponse:
    links = [
        f'<a href="{url}"{" aria-current=\"page\"" if url == path else ""}>{name}</a>'
        for url, name in STAFF_PAGES.items()
    ]
    links.append(f'<span class="who-is-in">{escape(f"{person.name}, {person.role}")}</span>')
    links.append('<button class="link" id="sign-out" type="button">Sign out</button>')
    head = part("head", title=escape(f"{STAFF_PAGES[path]} - Asha"))
    return HTMLResponse(part("staff", head=head, links="\n  ".join(links), content=content))


def not_found() -> HTMLResponse:
    return patient_page("Page not found", part("not-found"), ["talk", "call"], 404)


router = APIRouter(include_in_schema=False)


@router.get("/")
def home() -> HTMLResponse:
    content = part("home", arrow=part("arrow").strip())
    return patient_page("Book your clinic visit", content, ["visits", "call"], footer=part("footer"))


@router.get("/visits")
def visits() -> HTMLResponse:
    return patient_page("My visits", part("visits"), ["talk", "sign-out"])


@router.get("/staff/sign-in")
def staff_sign_in(request: Request, next: str = "/staff") -> Response:
    if next not in STAFF_PAGES:  # never send anyone to an address made up by someone else
        next = "/staff"
    if signed_in(request):
        return RedirectResponse(next, 303)
    return HTMLResponse(part("sign-in", head=part("head", title="Staff sign in - Asha"), next=next))


@router.get("/talk")
def talk() -> HTMLResponse:
    return patient_page("Talk to Asha", part("talk"), ["larger", "visits", "person"])


def add_staff_page(path: str, name: str) -> None:
    @router.get(path)
    def show(request: Request) -> Response:
        if not (person := signed_in(request)):  # ended since the check in api/staff.py
            return RedirectResponse("/staff/sign-in", 303)
        return staff_page(path, part(BUILT[path]) if path in BUILT else part("not-built", name=escape(name)), person)


for path, name in STAFF_PAGES.items():
    add_staff_page(path, name)
