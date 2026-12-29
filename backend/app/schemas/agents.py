"""Structured-output contracts for the four LLM agents (ported from V1 `models.py`).

These are what the model is asked to return; they are deliberately separate
from the persisted domain schemas. Ids the model sees (thread keys, directive
ids) are validated against real state by the service layer, never trusted.
"""
from __future__ import annotations

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.schemas.domain import ArcBeatCreate, CharacterCreate


class PlannedThread(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key: str = Field(
        validation_alias=AliasChoices("key", "id"),
        description="short label such as 'T1', unique within the story",
    )
    description: str
    introduced_ep: int = Field(ge=1)


class PlanBatch(BaseModel):
    """Planner output for one slice of the outline. The opening cast and
    threads are only produced with the first batch (empty lists afterwards)."""

    opening_characters: list[CharacterCreate] = Field(default_factory=list)
    opening_threads: list[PlannedThread] = Field(default_factory=list)
    beats: list[ArcBeatCreate]


class CriticVerdict(BaseModel):
    """LLM critic output: the semantic checks code cannot do."""

    passed: bool
    hook_ok: bool = Field(description="ends on a genuine unresolved cliffhanger")
    dead_character_violations: list[str] = Field(default_factory=list)
    contradiction_notes: list[str] = Field(default_factory=list)
    repetition_violations: list[str] = Field(
        default_factory=list,
        description="scenes/lines that re-narrate the previous episode instead of advancing",
    )
    other_issues: list[str] = Field(default_factory=list)
    feedback: str = Field(default="", description="actionable rewrite feedback if passed=false")

    def issue_messages(self) -> list[str]:
        return (
            self.dead_character_violations
            + self.contradiction_notes
            + self.repetition_violations
            + self.other_issues
        )


class ReconcilerOutput(BaseModel):
    """State deltas extracted from an approved episode plus the compressed summary."""

    character_updates: list[CharacterCreate] = Field(default_factory=list)
    new_threads: list[PlannedThread] = Field(default_factory=list)
    resolved_thread_keys: list[str] = Field(
        default_factory=list, description="keys of OPEN threads this episode resolved"
    )
    fulfilled_directive_ids: list[str] = Field(
        default_factory=list,
        description="ids of ACTIVE directives whose requested event happened in this episode",
    )
    episode_summary: str = Field(description="1-3 sentence summary of this single episode")
    updated_rolling_summary: str = Field(
        description="compressed summary of the story so far, within the word limit"
    )


class EpisodeDraftOutput(BaseModel):
    """Writer result: prose plus facts derived deterministically from it."""

    content: str = Field(min_length=1)
    word_count: int = Field(ge=0)
    cliffhanger: str = ""
