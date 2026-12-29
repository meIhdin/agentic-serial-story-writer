"""Story, export, and Gate 1 (arc / outline) endpoints."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, Response, status
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_service, get_session_factory, get_workflow_engine
from app.api.errors import raise_if_provider_failed
from app.db.repositories import (
    ArcBeatRepository,
    CharacterRepository,
    DirectiveRepository,
    EpisodeRepository,
    PlotThreadRepository,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import session_scope
from app.orchestrator.engine import WorkflowEngine
from app.schemas.api import (
    ArcDecisionRequest,
    ArcDecisionResponse,
    OutlineResponse,
    PlanArcRequest,
    StoryCreateRequest,
    StoryDetailResponse,
    WorkflowResponse,
)
from app.schemas.domain import Story
from app.schemas.enums import ApprovalDecision, DirectiveStatus, ThreadStatus
from app.services.errors import PreconditionError
from app.services.workflow_service import WorkflowService

router = APIRouter(prefix="/api/stories", tags=["stories"])


@router.post("", response_model=Story, status_code=status.HTTP_201_CREATED)
def create_story(
    req: StoryCreateRequest,
    svc: WorkflowService = Depends(get_service),
) -> Story:
    return svc.create_story(req.premise, title=req.title)


@router.get("", response_model=list[Story])
def list_stories(factory: sessionmaker[Session] = Depends(get_session_factory)) -> list[Story]:
    with session_scope(factory) as s:
        return StoryRepository(s).list()


@router.get("/{story_id}", response_model=StoryDetailResponse)
def get_story(
    story_id: str,
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> StoryDetailResponse:
    with session_scope(factory) as s:
        story = StoryRepository(s).get(story_id)
        return StoryDetailResponse(
            story=story,
            characters=CharacterRepository(s).list(story_id),
            open_threads=PlotThreadRepository(s).list(story_id, ThreadStatus.OPEN),
            active_directives=DirectiveRepository(s).list(story_id, DirectiveStatus.ACTIVE),
        )


@router.get("/{story_id}/export")
def export_story_markdown(
    story_id: str,
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> Response:
    with session_scope(factory) as s:
        story = StoryRepository(s).get(story_id)
        episodes = EpisodeRepository(s).list(story_id)

    title = story.title or "Serial Story"
    lines = [f"# {title}", "", f"**Premise:** {story.premise}", ""]
    for ep in episodes:
        lines.extend(
            [
                f"## Episode {ep.episode_num}: {ep.title}",
                "",
                ep.content.strip(),
                "",
            ]
        )
    markdown = "\n".join(lines).rstrip() + "\n"
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="story-{story_id}.md"'},
    )


@router.post("/{story_id}/plan", response_model=WorkflowResponse)
async def plan_story_arc(
    story_id: str,
    req: PlanArcRequest | None = Body(default=None),
    svc: WorkflowService = Depends(get_service),
    engine: WorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowResponse:
    key = (req.idempotency_key if req and req.idempotency_key else None) or uuid.uuid4().hex
    wf, _ = svc.start_arc_planning(story_id, key)
    wf = await engine.run(wf.id)
    raise_if_provider_failed(wf)
    return WorkflowResponse(workflow=wf)


@router.get("/{story_id}/outline", response_model=OutlineResponse)
def get_outline(
    story_id: str,
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> OutlineResponse:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        beats = ArcBeatRepository(s).list(story_id)
        return OutlineResponse(story_id=story_id, beats=beats)


@router.post("/{story_id}/arc/decision", response_model=ArcDecisionResponse)
async def decide_arc(
    story_id: str,
    req: ArcDecisionRequest,
    svc: WorkflowService = Depends(get_service),
    engine: WorkflowEngine = Depends(get_workflow_engine),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> ArcDecisionResponse:
    with session_scope(factory) as s:
        StoryRepository(s).get(story_id)
        active_wf = WorkflowRepository(s).find_active_arc(story_id)

    if req.decision == ApprovalDecision.EDITED:
        assert req.episode_num is not None
        with session_scope(factory) as s:
            beat = ArcBeatRepository(s).update(
                story_id,
                req.episode_num,
                expected_version=req.expected_version,
                title=req.title,
                core_conflict=req.core_conflict,
                cliffhanger_hook=req.cliffhanger_hook,
            )
        return ArcDecisionResponse(workflow=active_wf, beat=beat)

    if active_wf is None:
        raise PreconditionError(f"No active arc workflow found for story {story_id}.")

    key = req.idempotency_key or uuid.uuid4().hex
    if req.decision == ApprovalDecision.APPROVED:
        res = svc.approve_arc(active_wf.id, key, expected_version=req.expected_version)
    else:
        res = svc.reject_arc(
            active_wf.id, req.feedback, key, expected_version=req.expected_version
        )
    wf = await engine.run(res.workflow.id)
    raise_if_provider_failed(wf)
    return ArcDecisionResponse(workflow=wf)
