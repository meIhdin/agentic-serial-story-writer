"""The four agents as one injectable bundle, plus the interfaces the
orchestrator depends on (so tests can substitute fakes with zero LLM calls)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.agents.critic import CriticAgent, CriticInput
from app.agents.memory import WriterContext
from app.agents.planner import PlannerAgent, PlannerInput
from app.agents.provider import OllamaProvider
from app.agents.reconciler import ReconcilerAgent, ReconcilerInput
from app.agents.writer import WriterAgent
from app.config import Settings
from app.schemas.agents import CriticVerdict, EpisodeDraftOutput, PlanBatch, ReconcilerOutput


class PlannerLike(Protocol):
    async def plan_batch(self, inp: PlannerInput) -> PlanBatch: ...


class WriterLike(Protocol):
    async def write(self, ctx: WriterContext, episode_num: int) -> EpisodeDraftOutput: ...

    async def rewrite(
        self, ctx: WriterContext, episode_num: int, draft: str, feedback: str
    ) -> EpisodeDraftOutput: ...


class CriticLike(Protocol):
    async def review(self, inp: CriticInput) -> CriticVerdict: ...


class ReconcilerLike(Protocol):
    async def reconcile(self, inp: ReconcilerInput) -> ReconcilerOutput: ...


@dataclass
class AgentSet:
    planner: PlannerLike
    writer: WriterLike
    critic: CriticLike
    reconciler: ReconcilerLike

    @classmethod
    def from_ollama(
        cls, settings: Settings | None = None, provider: OllamaProvider | None = None
    ) -> AgentSet:
        provider = provider or OllamaProvider(settings)
        kwargs = {"provider": provider, "settings": provider.settings}
        return cls(
            planner=PlannerAgent(**kwargs),
            writer=WriterAgent(**kwargs),
            critic=CriticAgent(**kwargs),
            reconciler=ReconcilerAgent(**kwargs),
        )
