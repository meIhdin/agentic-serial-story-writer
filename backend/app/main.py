"""V2 FastAPI entrypoint. Run from `backend/`: `uvicorn app.main:app --reload`."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.agents.provider import OllamaProvider
from app.agents.registry import AgentSet
from app.api import episodes_router, lore_router, models_router, stories_router
from app.api.deps import build_container
from app.api.errors import register_exception_handlers
from app.config import Settings
from app.observability.tracing import setup_tracing


def create_app(
    *,
    settings: Settings | None = None,
    db_engine: Engine | None = None,
    session_factory: sessionmaker[Session] | None = None,
    provider: OllamaProvider | None = None,
    agents: AgentSet | None = None,
    enable_tracing: bool = True,
) -> FastAPI:
    app = FastAPI(title="Agentic Serial Story Writer", version="2.0.0-dev")
    container = build_container(
        settings=settings,
        db_engine=db_engine,
        session_factory=session_factory,
        provider=provider,
        agents=agents,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.include_router(stories_router)
    app.include_router(episodes_router)
    app.include_router(lore_router)
    app.include_router(models_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "ollama_base_url": container.settings.ollama_base_url}

    if enable_tracing:
        setup_tracing(app=app, engine=container.db_engine, settings=container.settings)

    return app


app = create_app()
