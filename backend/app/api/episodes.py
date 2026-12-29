"""Episode & Gate 2 (HITL) endpoints."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_service, get_session_factory, get_workflow_engine
from app.api.errors import raise_if_provider_failed
from app.db.repositories import (
    ApprovalRepository,
    DraftRepository,
    EpisodeRepository,
    EvaluationRepository,
    NotFoundError,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import session_scope
from app.orchestrator.engine import WorkflowEngine
from app.schemas.api import (
    ApproveEpisodeRequest,
    EditEpisodeRequest,
    EpisodeDetailResponse,
    EpisodeEditResponse,
    GenerateEpisodeRequest,
    RejectEpisodeRequest,
    WorkflowResponse,
)
from app.schemas.domain import Episode
from app.schemas.enums import EpisodeStatus, WorkflowKind, WorkflowState
from app.services.errors import PreconditionError
from app.services.workflow_service import WorkflowService

router = APIRouter(prefix="/api/stories/{story_id}/episodes", tags=["episodes"])


def _find_episode_workflow(
    factory: sessionmaker[Session], story_id: str, episode_num: int, idempotency_key: str | None = None
):
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        workflows = WorkflowRepository(s)
        active = workflows.find_active_episode(story_id, episode_num)
        if active is not None:
            return active
        if idempotency_key:
            # Allow idempotent replays even after the workflow transitioned to COMPLETED.
            approvals = ApprovalRepository(s).find_by_key(story_id, idempotency_key)
            if approvals is not None and approvals.workflow_id:
                return workflows.get(approvals.workflow_id)
        for wf in reversed(workflows.list(story_id, episode_num=episode_num)):
            if wf.kind == WorkflowKind.EPISODE:
                return wf
    return None


@router.get("", response_model=list[Episode])
def list_episodes(
    story_id: str,
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> list[Episode]:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        return EpisodeRepository(s).list(story_id)


@router.get("/{episode_num}", response_model=EpisodeDetailResponse)
def get_episode_detail(
    story_id: str,
    episode_num: int,
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> EpisodeDetailResponse:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        episode = EpisodeRepository(s).find(story_id, episode_num)
        if episode is None:
            # Expose the latest in-review draft so the UI can preview before approval.
            active = WorkflowRepository(s).find_active_episode(story_id, episode_num)
            draft = DraftRepository(s).latest(active.id) if active else None
            if draft is None:
                raise NotFoundError(f"episode {episode_num} not found for story {story_id}")
            episode = Episode(
                id=draft.id,
                story_id=story_id,
                episode_num=episode_num,
                title=draft.title,
                content=draft.content,
                word_count=draft.word_count,
                cliffhanger=draft.cliffhanger,
                summary="",
                human_notes="",
                status=EpisodeStatus.DRAFT,
                idempotency_key=None,
                version=1,
                created_at=draft.created_at,
                updated_at=draft.created_at,
            )
        evaluations = EvaluationRepository(s).list_for_episode(story_id, episode_num)
        approvals = ApprovalRepository(s).list(story_id, episode_num=episode_num)
        return EpisodeDetailResponse(
            episode=episode,
            evaluations=evaluations,
            approvals=approvals,
        )


@router.post("/{episode_num}/generate", response_model=WorkflowResponse)
async def generate_episode(
    story_id: str,
    episode_num: int,
    req: GenerateEpisodeRequest | None = Body(default=None),
    svc: WorkflowService = Depends(get_service),
    engine: WorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowResponse:
    key = req.idempotency_key if req else uuid.uuid4().hex
    wf, _ = svc.start_episode(story_id, key, episode_num=episode_num)
    wf = await engine.run(wf.id)
    raise_if_provider_failed(wf)
    return WorkflowResponse(workflow=wf)


@router.post("/{episode_num}/approve", response_model=WorkflowResponse)
async def approve_episode(
    story_id: str,
    episode_num: int,
    req: ApproveEpisodeRequest,
    svc: WorkflowService = Depends(get_service),
    engine: WorkflowEngine = Depends(get_workflow_engine),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> WorkflowResponse:
    wf = _find_episode_workflow(factory, story_id, episode_num, req.idempotency_key)
    if wf is None:
        raise PreconditionError(f"No episode workflow found for episode {episode_num}.")
    res = svc.approve_episode(
        wf.id,
        req.idempotency_key,
        expected_version=req.expected_version,
        notes=req.notes,
    )
    updated = await engine.run(res.workflow.id)
    raise_if_provider_failed(updated)
    return WorkflowResponse(workflow=updated)


@router.post("/{episode_num}/reject", response_model=WorkflowResponse)
async def reject_episode(
    story_id: str,
    episode_num: int,
    req: RejectEpisodeRequest,
    svc: WorkflowService = Depends(get_service),
    engine: WorkflowEngine = Depends(get_workflow_engine),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> WorkflowResponse:
    wf = _find_episode_workflow(factory, story_id, episode_num, req.idempotency_key)
    if wf is None:
        raise PreconditionError(f"No episode workflow found for episode {episode_num}.")
    res = svc.reject_episode(
        wf.id,
        req.feedback,
        req.idempotency_key,
        expected_version=req.expected_version,
        create_directive=req.create_directive,
    )
    updated = await engine.run(res.workflow.id)
    raise_if_provider_failed(updated)
    return WorkflowResponse(workflow=updated)


@router.put("/{episode_num}", response_model=EpisodeEditResponse)
async def edit_episode(
    story_id: str,
    episode_num: int,
    req: EditEpisodeRequest,
    svc: WorkflowService = Depends(get_service),
    engine: WorkflowEngine = Depends(get_workflow_engine),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> EpisodeEditResponse:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        active = WorkflowRepository(s).find_active_episode(story_id, episode_num)

    if active is not None and active.state == WorkflowState.AWAITING_APPROVAL:
        res = svc.edit_and_approve(
            active.id,
            req.content,
            req.idempotency_key,
            expected_version=req.expected_version,
        )
        wf = await engine.run(res.workflow.id)
        raise_if_provider_failed(wf)
        with session_scope(factory) as s:
            episode = EpisodeRepository(s).get(story_id, episode_num)
        return EpisodeEditResponse(episode=episode, dirty_episodes=res.dirty_episodes, workflow=wf)

    retro = svc.edit_approved_episode(
        story_id,
        episode_num,
        req.content,
        req.expected_version,
        req.idempotency_key,
    )
    return EpisodeEditResponse(
        episode=retro.episode,
        dirty_episodes=retro.dirty_episodes,
        workflow=retro.reconcile_workflow,
    )
