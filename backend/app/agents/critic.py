"""Critic agent: the semantic checks code can't do (V1 prompt, ported).

V1's critic also counted words. Word count and verbatim repetition are now
decided deterministically in `app.evals.guards` *before* this agent runs, so
those duties are removed from the prompt (fewer instructions for a 3B model).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic_ai import Agent, PromptedOutput
from pydantic_ai.settings import ModelSettings

from app.agents.base import BaseAgent
from app.agents.memory import render_characters, render_threads
from app.agents.provider import AgentRole
from app.schemas.agents import CriticVerdict
from app.schemas.domain import ArcBeatCreate, CharacterCreate, PlotThreadCreate

CRITIC_SYSTEM_PROMPT = """You are the Inconsistency Guard for a serialized fiction platform.
You verify a drafted episode against the Story Bible, Open Plot Threads, and the
previous episode BEFORE a human ever reads it. You are strict and literal-minded.
(Word count and exact text overlap have already been checked by code; do not check them.)

Check for:
1. Cliffhanger: does it end on a genuine unresolved hook, not a resolved/calm beat?
2. Dead/missing character violations: does any character marked DEAD or MISSING
   appear acting as if alive/present (outside flashback/vision/memory)?
3. Contradictions: does the draft contradict any character's known location,
   relationship, or secret, or contradict an open thread's established facts?
4. Repetition vs. the previous episode: compare the draft against the previous
   episode text provided below. Fail if the draft re-narrates the same scene,
   event, dialogue, or beat that already happened in the previous episode
   (e.g. replaying a death, reveal, or arrival that already occurred), instead
   of advancing the story forward from its cliffhanger. Quote the overlapping
   passages in `repetition_violations` if you find any.

Be conservative: only fail on clear, specific violations you can name."""


@dataclass
class CriticInput:
    draft: str
    beat: ArcBeatCreate
    characters: Sequence[CharacterCreate]
    open_threads: Sequence[PlotThreadCreate]
    previous_episode_text: str = ""


def build_critic_prompt(inp: CriticInput) -> str:
    return f"""=== EPISODE DRAFT (Episode {inp.beat.episode_num}) ===
{inp.draft}

=== PREVIOUS EPISODE (verbatim, for repetition comparison) ===
{inp.previous_episode_text or "(this is the first episode)"}

=== STORY BIBLE (characters) ===
{render_characters(inp.characters)}

=== OPEN PLOT THREADS ===
{render_threads(inp.open_threads)}

=== REQUIRED BEAT ===
Core conflict: {inp.beat.core_conflict}
Required cliffhanger direction: {inp.beat.cliffhanger_hook}"""


class CriticAgent(BaseAgent):
    role = AgentRole.CRITIC

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._agent: Agent[None, CriticVerdict] = Agent(
            self._model(),
            output_type=PromptedOutput(CriticVerdict),
            system_prompt=CRITIC_SYSTEM_PROMPT,
            model_settings=ModelSettings(temperature=0.0, max_tokens=800),
            retries={"output": 2},
        )

    async def review(self, inp: CriticInput) -> CriticVerdict:
        result = await self._run(self._agent, build_critic_prompt(inp))
        verdict: CriticVerdict = result.output
        # A passing verdict that also lists concrete violations is self-contradictory.
        verdict.passed = (
            verdict.passed
            and verdict.hook_ok
            and not verdict.dead_character_violations
            and not verdict.repetition_violations
        )
        return verdict
