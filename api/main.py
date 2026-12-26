"""Agent API: the /chat endpoints and the chat page."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api.schemas import ChatRequest, ChatResponse, Message, ResetRequest

UI_DIR = Path(__file__).resolve().parent.parent / "ui"
GREETING = "Hi, I'm Asha, the clinic's automated assistant. How can I help today?"

app = FastAPI(title="Asha agent API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat/reset")
def reset(request: ResetRequest) -> ChatResponse:
    return ChatResponse(message=Message(text=GREETING))


@app.post("/chat")
def chat(request: ChatRequest) -> ChatResponse:
    # Placeholder until the conversation stories (US-2.1 onwards).
    return ChatResponse(message=Message(text="I can't book visits yet. I'm still being built."))


# Last, so it doesn't hide the routes above.
app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
