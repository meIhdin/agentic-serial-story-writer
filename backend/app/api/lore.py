"""Memory, directives, workflows, and evaluations endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_service, get_session_factory
from app.db.repositories import (
    CharacterRepository,
    DirectiveRepository,
    EvaluationRepository,
    PlotThreadRepository,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import session_scope
from app.schemas.api import DirectiveCreateRequest, MemoryResponse
from app.schemas.domain import Directive, EvaluationResult, WorkflowExecution
from app.schemas.enums import ThreadStatus
from app.services.workflow_service import WorkflowService

router = APIRouter(prefix="/api/stories/{story_id}", tags=["memory-and-runs"])


@router.get("/memory", response_model=MemoryResponse)
def get_story_memory(
    story_id: str,
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> MemoryResponse:
    with session_scope(factory) as s:
        story = StoryRepository(s).get(story_id)
        all_threads = PlotThreadRepository(s).list(story_id)
        return MemoryResponse(
            story_id=story_id,
            rolling_summary=story.rolling_summary,
            characters=CharacterRepository(s).list(story_id),
            open_threads=[t for t in all_threads if t.status == ThreadStatus.OPEN],
            all_threads=all_threads,
            directives=DirectiveRepository(s).list(story_id),
        )


@router.post("/directives", response_model=Directive, status_code=status.HTTP_201_CREATED)
def create_directive(
    story_id: str,
    req: DirectiveCreateRequest,
    svc: WorkflowService = Depends(get_service),
) -> Directive:
    directive, _ = svc.create_directive(
        story_id,
        req.text,
        expires_after_ep=req.expires_after_ep,
        idempotency_key=req.idempotency_key,
    )
    return directive


@router.get("/workflows", response_model=list[WorkflowExecution])
def list_workflows(
    story_id: str,
    episode_num: int | None = Query(default=None, ge=1),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> list[WorkflowExecution]:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        return WorkflowRepository(s).list(story_id, episode_num=episode_num)


@router.get("/evaluations", response_model=list[EvaluationResult])
def list_evaluations(
    story_id: str,
    episode_num: int | None = Query(default=None, ge=1),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> list[EvaluationResult]:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        repo = EvaluationRepository(s)
        if episode_num is not None:
            return repo.list_for_episode(story_id, episode_num)
        return repo.list_for_story(story_id)
