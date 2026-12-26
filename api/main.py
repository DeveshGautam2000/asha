"""Agent API: the /chat endpoints and the chat page."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Thread

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from agent.faq_rag import warm_up
from agent.llm import LLMError
from agent.tools import EHRError
from api import calls
from api.schemas import ChatRequest, ChatResponse, ResetRequest
from api.view import show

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
    try:
        state = calls.reply(request.call_id, request.text, slot_id)
    except (LLMError, EHRError):
        raise HTTPException(503, "Asha can't answer right now") from None  # already logged
    return show(state)


# Last, so it doesn't hide the routes above.
app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
