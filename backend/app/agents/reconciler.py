"""Reconciler agent: extracts state deltas from an approved episode and keeps
the rolling summary bounded (V1 prompt, ported).

New in V2: `fulfilled_directive_ids`. The reconciler sees the ACTIVE directives
(with ids) and reports which ones the episode has now carried out, so the
service can move them ACTIVE -> FULFILLED instead of letting them steer
forever (V1's Ep 12 repetition bug).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic_ai import Agent, ModelRetry, PromptedOutput
from pydantic_ai.settings import ModelSettings

from app.agents.base import BaseAgent
from app.agents.memory import (
    DirectiveLike,
    render_characters,
    render_directives,
    render_threads,
)
from app.agents.provider import AgentRole
from app.schemas.agents import ReconcilerOutput
from app.schemas.domain import CharacterCreate, PlotThreadCreate

RECONCILER_SYSTEM_PROMPT = """You are the State Reconciler for a serialized fiction platform.
Given an approved episode, extract every state change and compress the story
so far into a compact rolling summary. Be exhaustive about character status
changes (deaths, disappearances, relocations) and new/resolved plot threads —
downstream episodes depend entirely on your accuracy.

Also decide which ACTIVE human steering directives this episode has now carried
out. List a directive's id in `fulfilled_directive_ids` only when the event it
asked for clearly happened in this episode (e.g. "kill off X" and X died).
Never invent ids; use only the ids listed under ACTIVE DIRECTIVES."""


@dataclass
class ReconcilerInput:
    episode_content: str
    episode_num: int
    characters: Sequence[CharacterCreate]
    open_threads: Sequence[PlotThreadCreate]
    previous_rolling_summary: str
    active_directives: Sequence[DirectiveLike]


def build_reconciler_prompt(inp: ReconcilerInput, max_summary_words: int) -> str:
    return f"""=== EPISODE {inp.episode_num} (approved, verbatim) ===
{inp.episode_content}

=== CURRENT STORY BIBLE (before this episode) ===
{render_characters(inp.characters)}

=== CURRENT OPEN PLOT THREADS (before this episode) ===
{render_threads(inp.open_threads)}

=== ACTIVE DIRECTIVES (id and text) ===
{render_directives(inp.active_directives, with_ids=True)}

=== PREVIOUS ROLLING SUMMARY ===
{inp.previous_rolling_summary or "(none yet)"}

Extract state changes caused by this episode and produce an updated rolling
summary (<= {max_summary_words} words) that folds this episode in and
drops the oldest episode it displaces."""


class ReconcilerAgent(BaseAgent):
    role = AgentRole.RECONCILER

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._max_words = self.settings.rolling_summary_max_words
        self._agent: Agent[None, ReconcilerOutput] = Agent(
            self._model(),
            output_type=PromptedOutput(ReconcilerOutput),
            system_prompt=RECONCILER_SYSTEM_PROMPT,
            model_settings=ModelSettings(temperature=0.0, max_tokens=1500),
            retries={"output": 2},
        )

        @self._agent.output_validator
        def _check_summary_length(_ctx, output: ReconcilerOutput) -> ReconcilerOutput:
            words = len(output.updated_rolling_summary.split())
            if words > int(self._max_words * 1.25):
                raise ModelRetry(
                    f"updated_rolling_summary is {words} words; it must be at most "
                    f"{self._max_words}. Compress it."
                )
            return output

    async def reconcile(self, inp: ReconcilerInput) -> ReconcilerOutput:
        result = await self._run(self._agent, build_reconciler_prompt(inp, self._max_words))
        out: ReconcilerOutput = result.output

        # Never trust ids from the model: keep only ones that exist in the input state.
        active_ids = {d.id for d in inp.active_directives}
        open_keys = {t.key for t in inp.open_threads}
        out.fulfilled_directive_ids = list(dict.fromkeys(i for i in out.fulfilled_directive_ids if i in active_ids))
        out.resolved_thread_keys = list(dict.fromkeys(k for k in out.resolved_thread_keys if k in open_keys))
        words = out.updated_rolling_summary.split()
        if len(words) > self._max_words:  # keep the most recent history, drop the oldest
            out.updated_rolling_summary = " ".join(words[-self._max_words :])
        return out
