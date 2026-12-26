"""Agent API: /api/talk and the app's pages."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Thread

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as AnyHTTPException

from agent.faq_rag import warm_up
from api import answers, desk, diary, history, pages, practice, staff, talk, visits

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    answers.load()
    # In the background, so the page is ready at once.
    Thread(target=warm_up, daemon=True).start()
    yield
    practice.stop()


app = FastAPI(title="Asha agent API", lifespan=lifespan)
app.middleware("http")(staff.only_staff)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(talk.router)
app.include_router(visits.router)
app.include_router(staff.router)
app.include_router(desk.router)
app.include_router(diary.router)
app.include_router(history.router)
app.include_router(answers.router)
app.include_router(practice.router)
app.include_router(pages.router)


@app.exception_handler(AnyHTTPException)
async def show_error(request: Request, error: AnyHTTPException) -> Response:
    """A page for people who follow a wrong link, and JSON for scripts."""
    wants_page = "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/")
    if error.status_code == 404 and wants_page:
        return pages.not_found()
    return await http_exception_handler(request, error)


@app.get("/pages/{name:path}", include_in_schema=False)
def hide_page_parts(name: str) -> None:
    raise HTTPException(404)  # unfinished pieces of HTML, not pages


class Files(StaticFiles):
    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        try:
            return super().lookup_path(path)
        except OSError:  # Windows refuses to look for names with characters such as < or ?
            return "", None


# Last, so it doesn't hide the routes above.
app.mount("/", Files(directory=UI_DIR), name="ui")
