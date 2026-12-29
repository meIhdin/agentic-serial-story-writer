"""Writer agent: one episode of prose per call (V1 prompt, ported)."""
from __future__ import annotations

import re

from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings

from app.agents.base import BaseAgent
from app.agents.memory import WriterContext
from app.agents.provider import AgentRole, LLMOutputError
from app.schemas.agents import EpisodeDraftOutput

WRITER_SYSTEM_PROMPT = """You are the Episode Writer for a serialized fiction platform.
You write ONE episode at a time using only the layered context you are given —
never invent facts that contradict the Story Bible or Open Plot Threads.

Hard rules:
- Length: {min_words}-{max_words} words. Not shorter, not longer.
- The episode MUST end on a cliffhanger: a sharp, unresolved hook in the final
  1-3 sentences that creates urgency to read the next episode.
- Never show a character marked DEAD or MISSING acting normally as if alive
  and present, unless the scene is explicitly a flashback/vision/memory.
- Honor every active Human Steering Directive — it overrides the original
  arc beat's tone/pacing if they conflict. If a directive's event (e.g. a
  death, a reveal, an arrival) already happened in the previous episode or
  the rolling summary, treat it as DONE: do not re-stage or re-narrate it
  again, only reference its aftermath in passing if relevant.
- NEVER re-narrate, recap, or reprise scenes, dialogue, or events from the
  previous episode. Do not re-describe something that already happened as if
  it is happening for the first time. Open by advancing immediately from the
  previous episode's cliffhanger into new action -- assume the reader just
  read it and remembers it.
- High narrative momentum: concrete sensory detail, scene-level action and
  dialogue, no generic filler or restating prior episodes' events verbatim.
- Output ONLY the episode prose. No title header, no JSON, no author notes.
"""

_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n|\n```\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?…—])\s+")


def build_writer_prompt(ctx: WriterContext, episode_num: int) -> str:
    return f"{ctx.prompt_body}\n\nWrite episode {episode_num} now, honoring all constraints above."


def build_rewrite_prompt(
    ctx: WriterContext, episode_num: int, draft: str, feedback: str, min_words: int, max_words: int
) -> str:
    """V1's corrective turn, folded into one prompt (single-turn works better on small models)."""
    return (
        f"{ctx.prompt_body}\n\n=== REJECTED DRAFT OF EPISODE {episode_num} ===\n{draft}\n\n"
        "The previous draft was rejected. Rewrite the FULL episode fixing these issues, still "
        f"{min_words}-{max_words} words and still ending on a cliffhanger. Output only the "
        f"revised prose.\n\nFeedback:\n{feedback}"
    )


def extract_cliffhanger(text: str) -> str:
    sentences = [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]
    return sentences[-1] if sentences else ""


def clean_prose(raw: str) -> str:
    return _FENCE.sub("", raw.strip()).strip()


class WriterAgent(BaseAgent):
    role = AgentRole.WRITER

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        s = self.settings
        self._agent: Agent[None, str] = Agent(
            self._model(),
            output_type=str,
            system_prompt=WRITER_SYSTEM_PROMPT.format(
                min_words=s.episode_min_words, max_words=s.episode_max_words
            ),
            model_settings=ModelSettings(temperature=0.9, max_tokens=1800),
        )

    async def write(self, ctx: WriterContext, episode_num: int) -> EpisodeDraftOutput:
        result = await self._run(self._agent, build_writer_prompt(ctx, episode_num))
        return self._to_output(result.output)

    async def rewrite(
        self, ctx: WriterContext, episode_num: int, draft: str, feedback: str
    ) -> EpisodeDraftOutput:
        prompt = build_rewrite_prompt(
            ctx, episode_num, draft, feedback,
            self.settings.episode_min_words, self.settings.episode_max_words,
        )
        result = await self._run(self._agent, prompt)
        return self._to_output(result.output)

    @staticmethod
    def _to_output(raw: str) -> EpisodeDraftOutput:
        content = clean_prose(raw)
        if not content:
            raise LLMOutputError("The writer model returned an empty episode.")
        return EpisodeDraftOutput(
            content=content,
            word_count=len(content.split()),
            cliffhanger=extract_cliffhanger(content),
        )
