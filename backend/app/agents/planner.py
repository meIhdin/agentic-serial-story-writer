"""Planner agent: designs the macro-arc in batches (V1 prompt, ported).

V1 asked a 120B model for all 200 beats in one JSON blob. A 7B local model
can't do that reliably, so the outline is produced in slices; each slice sees
the cast, open threads and the last few beats for continuity.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pydantic_ai import Agent, ModelRetry, PromptedOutput
from pydantic_ai.settings import ModelSettings

from app.agents.base import BaseAgent
from app.agents.memory import render_characters, render_threads
from app.agents.provider import AgentRole
from app.schemas.agents import PlanBatch
from app.schemas.domain import ArcBeatCreate, CharacterCreate, PlotThreadCreate

PLANNER_SYSTEM_PROMPT = """You are the Story Architect for a serialized fiction platform.
You design the complete macro-arc for a {total}-episode serial before a single
episode is written. You think in a classic four-act dramatic structure:
Act 1 (setup/inciting incident), Act 2A (rising complications), Act 2B (midpoint
reversal and escalation), Act 3 (crisis/darkest hour), Act 4 (climax and resolution).

Rules:
- The full serial has exactly {total} beats, one per episode, episode_num from 1 to {total}.
  You are asked for one contiguous slice of them at a time.
- Every beat must have a distinct core_conflict and a cliffhanger_hook that creates
  forward pull into the next episode.
- Introduce named characters and open plot threads that the beats can reference.
- No beat may resolve every open thread at once; stagger reveals across the full run.
- Assign each beat an act number 1-4 consistent with the structure above.
"""


def act_for(episode_num: int, total: int) -> int:
    """Position-based act (1-4), so act labels are consistent regardless of model quality."""
    return min(4, 1 + (episode_num - 1) * 4 // max(total, 1))


@dataclass
class PlannerInput:
    premise: str
    total_episodes: int
    start_ep: int
    end_ep: int
    characters: list[CharacterCreate] = field(default_factory=list)
    threads: list[PlotThreadCreate] = field(default_factory=list)
    previous_beats: list[ArcBeatCreate] = field(default_factory=list)  # most recent few
    feedback: str = ""  # human feedback on a rejected plan


def build_planner_prompt(inp: PlannerInput) -> str:
    count = inp.end_ep - inp.start_ep + 1
    parts = [
        f"Premise: {inp.premise}",
        f"Plan beats for episodes {inp.start_ep} to {inp.end_ep} of {inp.total_episodes} now: "
        f"exactly {count} beats, episode_num {inp.start_ep}..{inp.end_ep}, in order. "
        f"These episodes fall in act {act_for(inp.start_ep, inp.total_episodes)}"
        + (
            f" through act {act_for(inp.end_ep, inp.total_episodes)}."
            if act_for(inp.end_ep, inp.total_episodes) != act_for(inp.start_ep, inp.total_episodes)
            else "."
        ),
    ]
    if inp.start_ep == 1:
        parts.append(
            "Also return opening_characters (the starting cast) and opening_threads "
            "(the plot threads the beats rely on)."
        )
    else:
        parts.append(
            "Return empty opening_characters and opening_threads; reuse the existing cast "
            "and threads below."
        )
        parts.append("=== EXISTING CAST ===\n" + render_characters(inp.characters, compact=True))
        parts.append("=== PLOT THREADS ===\n" + render_threads(inp.threads))
    if inp.previous_beats:
        lines = [
            f"- ep{b.episode_num} {b.title}: {b.core_conflict} -> {b.cliffhanger_hook}"
            for b in inp.previous_beats
        ]
        parts.append("=== PREVIOUS BEATS (continue from here) ===\n" + "\n".join(lines))
    if inp.feedback:
        parts.append(f"=== HUMAN FEEDBACK ON THE PREVIOUS PLAN (must address) ===\n{inp.feedback}")
    return "\n\n".join(parts)


class PlannerAgent(BaseAgent):
    role = AgentRole.PLANNER

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._agent: Agent[tuple[int, int], PlanBatch] = Agent(
            self._model(),
            output_type=PromptedOutput(PlanBatch),
            deps_type=tuple[int, int],
            system_prompt=PLANNER_SYSTEM_PROMPT.format(total=self.settings.total_episodes),
            model_settings=ModelSettings(temperature=0.7, max_tokens=8000),
            retries={"output": 2},
        )

        @self._agent.output_validator
        def _check_numbering(ctx, output: PlanBatch) -> PlanBatch:
            start, end = ctx.deps
            got = [b.episode_num for b in output.beats]
            want = list(range(start, end + 1))
            if got != want:
                raise ModelRetry(
                    f"Return exactly {len(want)} beats numbered {start} to {end} in order; "
                    f"you returned episode numbers {got}."
                )
            return output

    async def plan_batch(self, inp: PlannerInput) -> PlanBatch:
        result = await self._run(
            self._agent, build_planner_prompt(inp), deps=(inp.start_ep, inp.end_ep)
        )
        batch: PlanBatch = result.output
        for beat in batch.beats:
            beat.act = act_for(beat.episode_num, inp.total_episodes)
        if inp.start_ep != 1:
            batch.opening_characters, batch.opening_threads = [], []
        return batch
