"""HTTP request/response contracts for the FastAPI layer."""
from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from app.schemas.domain import (
    ApprovalHistory,
    Character,
    Directive,
    Episode,
    EvaluationResult,
    Outline,
    PlotThread,
    Story,
    WorkflowExecution,
)
from app.schemas.enums import ApprovalDecision


class StoryCreateRequest(BaseModel):
    premise: str = Field(min_length=1, max_length=2000)
    title: str | None = Field(default=None, max_length=200)


class StoryDetailResponse(BaseModel):
    story: Story
    characters: list[Character]
    open_threads: list[PlotThread]
    active_directives: list[Directive]


class ArcDecisionRequest(BaseModel):
    """Gate 1: approve the outline, or reject it with feedback to re-plan."""

    decision: ApprovalDecision
    feedback: str = ""
    idempotency_key: str | None = None

    @model_validator(mode="after")
    def _feedback_on_reject(self) -> ArcDecisionRequest:
        if self.decision == ApprovalDecision.REJECTED and not self.feedback.strip():
            raise ValueError("feedback is required when rejecting")
        return self


class GenerateEpisodeRequest(BaseModel):
    episode_num: int | None = Field(
        default=None, ge=1, description="defaults to the story's next episode"
    )
    idempotency_key: str = Field(min_length=8, max_length=128)


class ApproveEpisodeRequest(BaseModel):
    expected_version: int = Field(
        ge=1, description="version of the workflow awaiting approval (optimistic-lock guard)"
    )
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = ""


class RejectEpisodeRequest(BaseModel):
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=128)
    feedback: str = Field(min_length=1)
    create_directive: bool = Field(
        default=False, description="persist the feedback as a steering directive"
    )


class EditEpisodeRequest(BaseModel):
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=128)
    content: str = Field(min_length=1)


class DirectiveCreateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    expires_after_ep: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=128)


class EpisodeDetailResponse(BaseModel):
    episode: Episode
    evaluations: list[EvaluationResult]
    approvals: list[ApprovalHistory]


class OutlineResponse(Outline):
    pass


class WorkflowResponse(BaseModel):
    workflow: WorkflowExecution


class DirtyQueueResponse(BaseModel):
    story_id: str
    episode_nums: list[int]


class ErrorResponse(BaseModel):
    code: str = Field(description="e.g. VERSION_CONFLICT, INVALID_TRANSITION, NOT_FOUND")
    detail: str
