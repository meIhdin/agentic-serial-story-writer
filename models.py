"""Pydantic data contracts shared across the planner, writer, critic, and
reconciler nodes, plus the CLI. These are the single source of truth for
what a "valid" story state looks like, and are used both for LLM structured
output parsing and for local JSON persistence.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class CharacterStatus(str, Enum):
    ALIVE = "ALIVE"
    DEAD = "DEAD"
    MISSING = "MISSING"


class ThreadStatus(str, Enum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class Character(BaseModel):
    name: str
    role: str = Field(description="e.g. protagonist, antagonist, ally, mentor")
    status: CharacterStatus = CharacterStatus.ALIVE
    last_known_location: str = "unknown"
    known_secrets: list[str] = Field(default_factory=list)
    relationships: dict[str, str] = Field(
        default_factory=dict,
        description="other character name -> relationship descriptor",
    )


class PlotThread(BaseModel):
    id: str
    description: str
    status: ThreadStatus = ThreadStatus.OPEN
    introduced_ep: int = Field(ge=1)
    resolved_ep: int | None = None


class ArcBeat(BaseModel):
    episode_num: int = Field(ge=1)
    title: str
    core_conflict: str
    cliffhanger_hook: str
    act: int = Field(ge=1, le=4, default=1)


class EpisodeRecord(BaseModel):
    episode_num: int = Field(ge=1)
    title: str
    content: str
    word_count: int = Field(ge=0)
    cliffhanger: str
    summary: str = ""
    human_notes: str = ""
    status: str = Field(
        default="APPROVED",
        description="APPROVED | DIRTY (flagged for review after an upstream edit)",
    )
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    @field_validator("word_count")
    @classmethod
    def _non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("word_count cannot be negative")
        return v


class HumanDirective(BaseModel):
    """A steering instruction from the human that must propagate forward
    into future episodes until explicitly cleared or superseded."""

    id: str
    text: str
    issued_at_ep: int = Field(ge=0)
    active: bool = True


class StoryBible(BaseModel):
    characters: dict[str, Character] = Field(default_factory=dict)

    def get_alive_characters(self) -> list[Character]:
        return [c for c in self.characters.values() if c.status == CharacterStatus.ALIVE]


class StoryState(BaseModel):
    premise: str
    arc_plan: list[ArcBeat] = Field(default_factory=list)
    story_bible: StoryBible = Field(default_factory=StoryBible)
    plot_threads: list[PlotThread] = Field(default_factory=list)
    completed_episodes: list[EpisodeRecord] = Field(default_factory=list)
    active_directives: list[HumanDirective] = Field(default_factory=list)
    current_ep_index: int = Field(
        default=1, ge=1, description="1-based index of the next episode to write"
    )
    rolling_summary: str = Field(
        default="",
        description="~250 word compressed summary of episodes (N-4..N-2)",
    )
    arc_approved: bool = False

    def get_open_threads(self) -> list[PlotThread]:
        return [t for t in self.plot_threads if t.status == ThreadStatus.OPEN]

    def get_active_directives(self) -> list[HumanDirective]:
        return [d for d in self.active_directives if d.active]

    def get_episode(self, episode_num: int) -> EpisodeRecord | None:
        for ep in self.completed_episodes:
            if ep.episode_num == episode_num:
                return ep
        return None

    def get_beat(self, episode_num: int) -> ArcBeat | None:
        for beat in self.arc_plan:
            if beat.episode_num == episode_num:
                return beat
        return None


# --- LLM structured-output contracts ---------------------------------------
# These are what the Planner/Critic/Reconciler nodes ask the LLM to return
# as JSON; kept separate from the persisted state models above.


class ArcPlanResponse(BaseModel):
    """Planner node output: the full macro arc plus the starting cast/threads."""

    opening_characters: list[Character] = Field(default_factory=list)
    opening_threads: list[PlotThread] = Field(default_factory=list)
    beats: list[ArcBeat] = Field(default_factory=list)


class CriticVerdict(BaseModel):
    """Critic node output: automated inconsistency/quality gate before a
    human ever sees the draft."""

    passed: bool
    word_count_ok: bool
    hook_ok: bool
    dead_character_violations: list[str] = Field(default_factory=list)
    contradiction_notes: list[str] = Field(default_factory=list)
    repetition_violations: list[str] = Field(
        default_factory=list,
        description="Scenes/lines that re-narrate the previous episode instead of advancing",
    )
    other_issues: list[str] = Field(default_factory=list)
    feedback: str = Field(
        default="", description="Actionable rewrite feedback if passed=False"
    )


class ReconcilerOutput(BaseModel):
    """Reconciler node output: state deltas extracted from the approved
    episode, plus the compressed rolling summary update."""

    character_updates: list[Character] = Field(default_factory=list)
    new_threads: list[PlotThread] = Field(default_factory=list)
    resolved_thread_ids: list[str] = Field(default_factory=list)
    episode_summary: str = Field(
        description="1-3 sentence summary of this single episode"
    )
    updated_rolling_summary: str = Field(
        description="<=250 word compressed summary spanning the rolling window"
    )
