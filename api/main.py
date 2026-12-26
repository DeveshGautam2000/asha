"""Agent API: the /chat endpoints and the chat page."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api import canned
from api.schemas import ChatRequest, ChatResponse, ResetRequest

UI_DIR = Path(__file__).resolve().parent.parent / "ui"

app = FastAPI(title="Asha agent API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat/reset")
def reset(request: ResetRequest) -> ChatResponse:
    return canned.start(request.call_id)


@app.post("/chat")
def chat(request: ChatRequest) -> ChatResponse:
    # Scripted until the graph in agent/ can handle a whole call.
    return canned.reply(request.call_id, request.text, request.slot_id)


# Last, so it doesn't hide the routes above.
app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
