"""Agent API: the /chat endpoints and the chat page."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Thread
from time import perf_counter

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from agent.faq_rag import warm_up
from agent.llm import LLMError
from api import calls
from api.schemas import ChatRequest, ChatResponse, ResetRequest
from api.view import show, show_unread

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # In the background, so the page is ready at once.
    Thread(target=warm_up, daemon=True).start()
    yield


app = FastAPI(title="Asha agent API", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat/reset")
def reset(request: ResetRequest) -> ChatResponse:
    return show(calls.start(request.call_id))


@app.post("/chat")
def chat(request: ChatRequest) -> ChatResponse:
    slot_id = int(request.slot_id) if request.slot_id else None
    started = perf_counter()
    try:
        return show(calls.reply(request.call_id, request.text, slot_id))
    except LLMError:  # already logged
        return show_unread(calls.current(request.call_id), round((perf_counter() - started) * 1000))


# Last, so it doesn't hide the routes above.
app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
