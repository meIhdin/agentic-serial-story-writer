"""Domain contracts. `*Create` models are inputs; the unsuffixed models are
what repositories return (built from ORM rows, so services never see ORM)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.enums import (
    ApprovalDecision,
    CharacterStatus,
    DirectiveStatus,
    EpisodeStatus,
    EvaluatorKind,
    IssueSeverity,
    ThreadStatus,
    WorkflowKind,
    WorkflowState,
)


class _Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Story -------------------------------------------------------------------


class StoryCreate(BaseModel):
    id: str | None = None  # supplied only by importers needing stable ids
    premise: str = Field(min_length=1)
    title: str | None = None
    arc_approved: bool = False
    current_ep_index: int = Field(default=1, ge=1)
    rolling_summary: str = ""


class Story(_Read):
    id: str
    premise: str
    title: str | None
    arc_approved: bool
    current_ep_index: int = Field(ge=1, description="1-based index of the next episode to write")
    rolling_summary: str
    version: int
    created_at: datetime
    updated_at: datetime


# --- Arc / outline -----------------------------------------------------------


class ArcBeatCreate(BaseModel):
    episode_num: int = Field(ge=1)
    title: str
    core_conflict: str
    cliffhanger_hook: str
    act: int = Field(default=1, ge=1, le=4)


class ArcBeat(ArcBeatCreate, _Read):
    id: int
    story_id: str
    version: int


class Outline(BaseModel):
    """The full ordered arc for a story."""

    story_id: str
    beats: list[ArcBeat]


# --- Episode -----------------------------------------------------------------


class EpisodeCreate(BaseModel):
    episode_num: int = Field(ge=1)
    title: str
    content: str
    word_count: int | None = Field(default=None, ge=0)
    cliffhanger: str = ""
    summary: str = ""
    human_notes: str = ""
    status: EpisodeStatus = EpisodeStatus.DRAFT
    created_at: datetime | None = None  # preserved when importing history

    @model_validator(mode="after")
    def _default_word_count(self) -> EpisodeCreate:
        if self.word_count is None:
            self.word_count = len(self.content.split())
        return self


class Episode(_Read):
    id: int
    story_id: str
    episode_num: int = Field(ge=1)
    title: str
    content: str
    word_count: int = Field(ge=0)
    cliffhanger: str
    summary: str
    human_notes: str
    status: EpisodeStatus
    idempotency_key: str | None
    version: int
    created_at: datetime
    updated_at: datetime


# --- Character / plot thread -------------------------------------------------


class CharacterCreate(BaseModel):
    name: str
    role: str
    status: CharacterStatus = CharacterStatus.ALIVE
    last_known_location: str = "unknown"
    known_secrets: list[str] = Field(default_factory=list)
    relationships: dict[str, str] = Field(
        default_factory=dict, description="other character name -> relationship"
    )


class Character(CharacterCreate, _Read):
    id: int
    story_id: str
    version: int


class PlotThreadCreate(BaseModel):
    key: str = Field(description="story-scoped label such as 'T1'")
    description: str
    status: ThreadStatus = ThreadStatus.OPEN
    introduced_ep: int = Field(ge=1)
    resolved_ep: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _resolved_consistency(self) -> PlotThreadCreate:
        if self.status == ThreadStatus.OPEN and self.resolved_ep is not None:
            raise ValueError("an OPEN thread cannot have resolved_ep")
        return self


class PlotThread(PlotThreadCreate, _Read):
    id: int
    story_id: str
    version: int


# --- Directive ---------------------------------------------------------------


class DirectiveCreate(BaseModel):
    id: str | None = None
    text: str = Field(min_length=1)
    issued_at_ep: int = Field(ge=0)
    expires_after_ep: int | None = Field(
        default=None, ge=1, description="auto-expire once this episode is approved"
    )
    status: DirectiveStatus = DirectiveStatus.ACTIVE
    idempotency_key: str | None = None


class Directive(_Read):
    id: str
    story_id: str
    text: str
    issued_at_ep: int
    status: DirectiveStatus
    fulfilled_at_ep: int | None
    expires_after_ep: int | None
    idempotency_key: str | None
    version: int
    created_at: datetime
    updated_at: datetime


# --- Workflow / approvals / evaluations / audit -------------------------------


class WorkflowExecutionCreate(BaseModel):
    kind: WorkflowKind
    episode_num: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = None
    max_retries: int = Field(default=1, ge=0)

    @model_validator(mode="after")
    def _episode_required(self) -> WorkflowExecutionCreate:
        if self.kind == WorkflowKind.EPISODE and self.episode_num is None:
            raise ValueError("EPISODE workflows require episode_num")
        return self


class WorkflowExecution(_Read):
    id: str
    story_id: str
    kind: WorkflowKind
    episode_num: int | None
    state: WorkflowState
    retry_count: int
    max_retries: int
    last_error: str | None
    idempotency_key: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class ApprovalCreate(BaseModel):
    episode_num: int | None = Field(default=None, ge=1, description="None = arc approval")
    decision: ApprovalDecision
    feedback: str = ""
    actor: str = "human"
    workflow_id: str | None = None
    idempotency_key: str | None = None


class ApprovalHistory(_Read):
    id: int
    story_id: str
    episode_id: int | None
    episode_num: int | None
    workflow_id: str | None
    decision: ApprovalDecision
    feedback: str
    actor: str
    episode_version: int | None
    idempotency_key: str | None
    created_at: datetime


class EvaluationIssue(BaseModel):
    code: str  # e.g. WORD_COUNT, NO_CLIFFHANGER, DEAD_CHARACTER, REPETITION
    message: str
    severity: IssueSeverity = IssueSeverity.ERROR


class EvaluationCreate(BaseModel):
    episode_num: int = Field(ge=1)
    evaluator: EvaluatorKind
    passed: bool
    word_count: int | None = Field(default=None, ge=0)
    score: float | None = Field(default=None, ge=0, le=1)
    attempt: int = Field(default=0, ge=0)
    issues: list[EvaluationIssue] = Field(default_factory=list)
    workflow_id: str | None = None
    draft_id: int | None = None


class EvaluationResult(_Read):
    id: int
    story_id: str
    episode_num: int
    episode_id: int | None
    draft_id: int | None
    workflow_id: str | None
    evaluator: EvaluatorKind
    passed: bool
    word_count: int | None
    score: float | None
    attempt: int
    issues: list[EvaluationIssue]
    created_at: datetime


class EpisodeDraftCreate(BaseModel):
    workflow_id: str
    episode_num: int = Field(ge=1)
    title: str
    content: str = Field(min_length=1)
    cliffhanger: str = ""
    source: Literal["LLM", "HUMAN"] = "LLM"


class EpisodeDraft(_Read):
    id: int
    story_id: str
    workflow_id: str
    episode_num: int
    attempt: int
    title: str
    content: str
    word_count: int
    cliffhanger: str
    source: str
    created_at: datetime


class AuditEventCreate(BaseModel):
    story_id: str | None = None
    entity_type: str
    entity_id: str
    event_type: str
    actor: str = "system"
    payload: dict[str, Any] = Field(default_factory=dict)


class AuditEvent(_Read):
    id: int
    story_id: str | None
    entity_type: str
    entity_id: str
    event_type: str
    actor: str
    payload: dict[str, Any]
    created_at: datetime
