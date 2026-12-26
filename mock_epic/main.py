"""Mock Epic: a fake patient record system. Resources arrive with Epic 1."""

from fastapi import FastAPI

app = FastAPI(title="Mock Epic")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
