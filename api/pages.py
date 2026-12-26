"""The app's pages. Each one is its own content inside a shared patient header or staff menu.

The parts are plain HTML in ui/pages/, put together here, so there is no build step.
"""

from html import escape
from pathlib import Path
from string import Template

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

PARTS = Path(__file__).resolve().parent.parent / "ui" / "pages"
PATIENT_LINKS = {
    "talk": '<a href="/talk">Talk to Asha</a>',
    "call": '<a href="tel:5550142">Call 555-0142</a>',
}
STAFF_PAGES = {
    "/staff": "Front desk",
    "/staff/diary": "Diary",
    "/staff/calls": "Calls",
    "/staff/answers": "Answers",
    "/staff/tests": "Tests",
}


def part(file: str, /, **values: str) -> str:
    """Fill in one file. The values are HTML, so escape any text that isn't ours."""
    return Template((PARTS / f"{file}.html").read_text(encoding="utf-8")).substitute(values)


def patient_page(title: str, content: str, links: list[str], status: int = 200) -> HTMLResponse:
    shown = "\n  ".join(PATIENT_LINKS[name] for name in links)
    head = part("head", title=escape(f"{title} - Asha"))
    return HTMLResponse(part("patient", head=head, links=shown, content=content), status)


def staff_page(path: str, content: str) -> HTMLResponse:
    links = [
        f'<a href="{url}"{" aria-current=\"page\"" if url == path else ""}>{name}</a>'
        for url, name in STAFF_PAGES.items()
    ]
    links.append('<a class="sign-out" href="/">Sign out</a>')  # A-8 makes this end a real session
    head = part("head", title=escape(f"{STAFF_PAGES[path]} - Asha"))
    return HTMLResponse(part("staff", head=head, links="\n  ".join(links), content=content))


def not_found() -> HTMLResponse:
    return patient_page("Page not found", part("not-found"), ["talk", "call"], 404)


router = APIRouter(include_in_schema=False)


@router.get("/")
def home() -> RedirectResponse:
    return RedirectResponse("/talk")  # until A-2 adds the home page


@router.get("/talk")
def talk() -> HTMLResponse:
    """The version 1 chat page, until A-3 replaces it."""
    return HTMLResponse((PARTS.parent / "talk.html").read_text(encoding="utf-8"))


def add_staff_page(path: str, name: str) -> None:
    @router.get(path)
    def show() -> HTMLResponse:
        return staff_page(path, part("not-built", name=escape(name)))


for path, name in STAFF_PAGES.items():
    add_staff_page(path, name)
