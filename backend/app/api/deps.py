"""Application container and FastAPI dependency helpers."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.agents.provider import OllamaProvider
from app.agents.registry import AgentSet
from app.config import Settings, get_settings
from app.db.session import make_engine, make_session_factory
from app.orchestrator.engine import WorkflowEngine
from app.services.workflow_service import WorkflowService


@dataclass
class AppContainer:
    settings: Settings
    db_engine: Engine
    session_factory: sessionmaker[Session]
    provider: OllamaProvider
    service: WorkflowService
    workflow_engine: WorkflowEngine


def build_container(
    *,
    settings: Settings | None = None,
    db_engine: Engine | None = None,
    session_factory: sessionmaker[Session] | None = None,
    provider: OllamaProvider | None = None,
    agents: AgentSet | None = None,
) -> AppContainer:
    cfg = settings or get_settings()
    engine = db_engine or make_engine(cfg.database_url)
    factory = session_factory or make_session_factory(engine)
    ollama = provider or OllamaProvider(cfg)
    agent_set = agents or AgentSet.from_ollama(cfg, ollama)
    service = WorkflowService(factory, cfg)
    wf_engine = WorkflowEngine(factory, agent_set, cfg)
    return AppContainer(
        settings=cfg,
        db_engine=engine,
        session_factory=factory,
        provider=ollama,
        service=service,
        workflow_engine=wf_engine,
    )


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_service(request: Request) -> WorkflowService:
    return get_container(request).service


def get_workflow_engine(request: Request) -> WorkflowEngine:
    return get_container(request).workflow_engine


def get_session_factory(request: Request) -> sessionmaker[Session]:
    return get_container(request).session_factory


def get_provider(request: Request) -> OllamaProvider:
    return get_container(request).provider


def get_settings_dep(request: Request) -> Settings:
    return get_container(request).settings
