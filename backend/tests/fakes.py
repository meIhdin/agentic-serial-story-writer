"""In-process fake agents and helpers; no model, network or Ollama involved."""
from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.agents.critic import CriticInput
from app.agents.memory import WriterContext
from app.agents.planner import PlannerInput
from app.agents.reconciler import ReconcilerInput
from app.agents.registry import AgentSet
from app.config import Settings
from app.db.repositories import ArcBeatRepository, CharacterRepository, PlotThreadRepository, StoryRepository
from app.db.session import session_scope
from app.orchestrator.engine import WorkflowEngine
from app.schemas import (
    ArcBeatCreate,
    CharacterCreate,
    CharacterStatus,
    PlotThreadCreate,
    StoryCreate,
)
from app.schemas.agents import CriticVerdict, EpisodeDraftOutput, PlanBatch, PlannedThread, ReconcilerOutput


class SimulatedCrash(BaseException):
    """Stands in for a process dying mid-step (not an `Exception`, so nothing swallows it)."""


def words(n: int, prefix: str = "w") -> str:
    """n distinct words, so repetition checks between episodes never fire by accident."""
    return " ".join(f"{prefix}{i}" for i in range(n))


def draft(n: int = 10, prefix: str = "w") -> EpisodeDraftOutput:
    text = words(n, prefix)
    return EpisodeDraftOutput(content=text, word_count=n, cliffhanger=text.split()[-1])


@dataclass
class FakeWriter:
    script: list[Any] = field(default_factory=list)  # EpisodeDraftOutput | Exception | BaseException
    calls: list[tuple[str, str]] = field(default_factory=list)  # (kind, feedback)
    contexts: list[WriterContext] = field(default_factory=list)
    default: Callable[[int], EpisodeDraftOutput] = lambda ep: draft(10, f"e{ep}x")

    def _next(self, kind: str, feedback: str, ep: int, ctx: WriterContext) -> EpisodeDraftOutput:
        self.calls.append((kind, feedback))
        self.contexts.append(ctx)
        item = self.script.pop(0) if self.script else self.default(ep)
        if isinstance(item, BaseException):
            raise item
        return item

    async def write(self, ctx: WriterContext, episode_num: int) -> EpisodeDraftOutput:
        return self._next("write", "", episode_num, ctx)

    async def rewrite(self, ctx: WriterContext, episode_num: int, draft: str, feedback: str) -> EpisodeDraftOutput:
        return self._next("rewrite", feedback, episode_num, ctx)


@dataclass
class FakeCritic:
    script: list[Any] = field(default_factory=list)  # CriticVerdict | BaseException
    calls: int = 0

    async def review(self, inp: CriticInput) -> CriticVerdict:
        self.calls += 1
        item = self.script.pop(0) if self.script else CriticVerdict(passed=True, hook_ok=True)
        if isinstance(item, BaseException):
            raise item
        return item


@dataclass
class FakeReconciler:
    script: list[Any] = field(default_factory=list)  # ReconcilerOutput | BaseException
    inputs: list[ReconcilerInput] = field(default_factory=list)

    async def reconcile(self, inp: ReconcilerInput) -> ReconcilerOutput:
        self.inputs.append(inp)
        item = self.script.pop(0) if self.script else None
        if isinstance(item, BaseException):
            raise item
        return item or ReconcilerOutput(
            episode_summary=f"summary of {inp.episode_num}",
            updated_rolling_summary=f"rolling through {inp.episode_num}",
        )


@dataclass
class FakePlanner:
    crash_on_call: int | None = None
    inputs: list[PlannerInput] = field(default_factory=list)

    async def plan_batch(self, inp: PlannerInput) -> PlanBatch:
        self.inputs.append(inp)
        if self.crash_on_call == len(self.inputs):
            raise SimulatedCrash()
        beats = [
            ArcBeatCreate(episode_num=n, title=f"Beat {n}", core_conflict=f"conflict {n}", cliffhanger_hook=f"hook {n}")
            for n in range(inp.start_ep, inp.end_ep + 1)
        ]
        first = inp.start_ep == 1
        return PlanBatch(
            opening_characters=[CharacterCreate(name="Alex", role="protagonist")] if first else [],
            opening_threads=[PlannedThread(key="T1", description="main mystery", introduced_ep=1)] if first else [],
            beats=beats,
        )


@dataclass
class Rig:
    engine: WorkflowEngine
    writer: FakeWriter
    critic: FakeCritic
    reconciler: FakeReconciler
    planner: FakePlanner
    sleeps: list[float]


def make_rig(factory, settings: Settings, *, writer=None, critic=None, reconciler=None, planner=None) -> Rig:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    writer, critic = writer or FakeWriter(), critic or FakeCritic()
    reconciler, planner = reconciler or FakeReconciler(), planner or FakePlanner()
    engine = WorkflowEngine(
        factory,
        AgentSet(planner=planner, writer=writer, critic=critic, reconciler=reconciler),
        settings,
        sleep=fake_sleep,
        rng=random.Random(7),
    )
    return Rig(engine, writer, critic, reconciler, planner, sleeps)


def seed_story(factory, settings: Settings, *, arc_approved: bool = True) -> str:
    """A story with an outline, a small cast (one DEAD) and one open thread."""
    with session_scope(factory) as s:
        story = StoryRepository(s).create(StoryCreate(premise="A rider and a haunted building"))
        ArcBeatRepository(s).replace_all(
            story.id,
            [
                ArcBeatCreate(episode_num=n, title=f"Beat {n}", core_conflict=f"conflict {n}", cliffhanger_hook=f"hook {n}")
                for n in range(1, settings.total_episodes + 1)
            ],
        )
        CharacterRepository(s).upsert(story.id, CharacterCreate(name="Alex", role="protagonist"))
        CharacterRepository(s).upsert(
            story.id, CharacterCreate(name="Vikram", role="guard", status=CharacterStatus.DEAD)
        )
        PlotThreadRepository(s).upsert(story.id, PlotThreadCreate(key="T1", description="main mystery", introduced_ep=1))
        if arc_approved:
            StoryRepository(s).update_progress(story.id, arc_approved=True)
        return story.id
