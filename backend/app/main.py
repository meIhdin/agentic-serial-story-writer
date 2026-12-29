"""V2 FastAPI entrypoint. Run from `backend/`: `uvicorn app.main:app --reload`."""
from __future__ import annotations

from fastapi import FastAPI

from app.config import get_settings

app = FastAPI(title="Agentic Serial Story Writer", version="2.0.0-dev")


@app.get("/health")
def health() -> dict[str, str]:
    settings = get_settings()
    return {"status": "ok", "ollama_base_url": settings.ollama_base_url}
