"""5-tier layered memory assembly with a hard token budget (V1's O(1) context
contract, now actually enforced).

Tier 1 target beat · Tier 2 story bible · Tier 3 open threads ·
Tier 4 previous episode (verbatim) + rolling summary · Tier 5 active directives.

Size depends on cast size, open-thread count, one episode and the directives —
never on how many episodes exist. When the rendered tiers exceed the budget we
degrade in a fixed order (oldest history first, newest text last) and raise
`ContextBudgetError` if even the smallest rendering does not fit. Tier 1
(the beat) and Tier 5 (human directives) are never trimmed, and DEAD/MISSING
status is never dropped from Tier 2.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from app.config import Settings, get_settings
from app.schemas.domain import ArcBeatCreate, CharacterCreate, PlotThreadCreate

CHARS_PER_TOKEN = 3.5  # conservative for English; no tokenizer dependency


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def keep_tail_words(text: str, max_words: int) -> str:
    """Keep the last `max_words` words (the end of an episode holds the cliffhanger)."""
    words = text.split()
    if len(words) <= max_words:
        return text
    return "[...earlier text omitted...] " + " ".join(words[-max_words:])


class DirectiveLike(Protocol):
    id: str
    text: str


class ContextBudgetError(Exception):
    """Even the most compact rendering exceeds the token budget."""


@dataclass
class MemorySnapshot:
    beat: ArcBeatCreate
    characters: Sequence[CharacterCreate]
    open_threads: Sequence[PlotThreadCreate]
    previous_episode_text: str = ""
    rolling_summary: str = ""
    active_directives: Sequence[DirectiveLike] = ()


# --- tier renderers (shared with the critic / reconciler prompts) ---------------


def render_characters(characters: Sequence[CharacterCreate], compact: bool = False) -> str:
    if not characters:
        return "(none yet)"
    lines = []
    for c in characters:
        base = f"- {c.name} [{c.role}] status={c.status.value} location={c.last_known_location}"
        if not compact:
            secrets = ", ".join(c.known_secrets) or "none"
            rels = ", ".join(f"{k}: {v}" for k, v in c.relationships.items()) or "none"
            base += f" secrets=[{secrets}] relationships=[{rels}]"
        lines.append(base)
    return "\n".join(lines)


def render_threads(threads: Sequence[PlotThreadCreate], max_chars: int | None = None) -> str:
    if not threads:
        return "(none open)"
    lines = []
    for t in threads:
        desc = t.description if max_chars is None else t.description[:max_chars]
        lines.append(f"- [{t.key}] ({t.status.value}) introduced ep{t.introduced_ep}: {desc}")
    return "\n".join(lines)


def render_directives(directives: Sequence[DirectiveLike], with_ids: bool = False) -> str:
    if not directives:
        return "(none active)"
    if with_ids:
        return "\n".join(f"- [{d.id}] {d.text}" for d in directives)
    return "\n".join(f"- {d.text}" for d in directives)


# --- degradation ladder ----------------------------------------------------------


@dataclass(frozen=True)
class Degradation:
    label: str
    summary_words: int | None = None  # None = untouched
    previous_words: int | None = None
    compact_characters: bool = False
    thread_chars: int | None = None


LADDER: tuple[Degradation, ...] = (
    Degradation("full"),
    Degradation("summary<=150w", summary_words=150),
    Degradation("summary<=75w, previous<=500w", summary_words=75, previous_words=500),
    Degradation("summary dropped, previous<=350w, compact cast", summary_words=0,
                previous_words=350, compact_characters=True),
    Degradation("previous<=200w, compact cast, threads<=100c", summary_words=0,
                previous_words=200, compact_characters=True, thread_chars=100),
    Degradation("previous<=120w, compact cast, threads<=60c", summary_words=0,
                previous_words=120, compact_characters=True, thread_chars=60),
)


@dataclass
class WriterContext:
    tiers: dict[int, str]
    token_estimate: int
    tier_tokens: dict[int, int]
    budget: int
    degradation: str
    trimmed: bool = field(init=False)

    def __post_init__(self) -> None:
        self.trimmed = self.degradation != "full"

    @property
    def prompt_body(self) -> str:
        return "\n\n".join(self.tiers[i] for i in sorted(self.tiers))


def _render_tiers(snapshot: MemorySnapshot, step: Degradation) -> dict[int, str]:
    beat = snapshot.beat
    previous = snapshot.previous_episode_text
    if step.previous_words is not None:
        previous = keep_tail_words(previous, step.previous_words)
    summary = snapshot.rolling_summary
    if step.summary_words is not None:
        summary = keep_tail_words(summary, step.summary_words) if step.summary_words else ""
    return {
        1: (
            f"=== TIER 1: TARGET BEAT (Episode {beat.episode_num}) ===\n"
            f"Title: {beat.title}\n"
            f"Core conflict: {beat.core_conflict}\n"
            f"Required cliffhanger direction: {beat.cliffhanger_hook}"
        ),
        2: "=== TIER 2: STORY BIBLE (characters) ===\n"
        + render_characters(snapshot.characters, compact=step.compact_characters),
        3: "=== TIER 3: OPEN PLOT THREADS ===\n"
        + render_threads(snapshot.open_threads, max_chars=step.thread_chars),
        4: (
            "=== TIER 4: IMMEDIATE CONTEXT ===\n"
            "-- Previous episode (verbatim) --\n"
            f"{previous or '(this is the first episode)'}\n\n"
            "-- Rolling summary of earlier episodes --\n"
            f"{summary or '(no earlier episodes)'}"
        ),
        5: "=== TIER 5: ACTIVE HUMAN STEERING DIRECTIVES ===\n"
        + render_directives(snapshot.active_directives),
    }


def assemble_writer_context(
    snapshot: MemorySnapshot,
    max_tokens: int | None = None,
    settings: Settings | None = None,
) -> WriterContext:
    settings = settings or get_settings()
    budget = max_tokens if max_tokens is not None else settings.max_context_tokens

    smallest = 0
    for step in LADDER:
        tiers = _render_tiers(snapshot, step)
        tier_tokens = {i: estimate_tokens(t) for i, t in tiers.items()}
        total = sum(tier_tokens.values())
        smallest = total
        if total <= budget:
            return WriterContext(tiers, total, tier_tokens, budget, step.label)
    raise ContextBudgetError(
        f"Writer context needs ~{smallest} tokens even fully compacted; budget is {budget}. "
        "Tier 1 (beat), Tier 5 (directives) and character status cannot be trimmed: "
        "retire fulfilled directives or reduce the cast."
    )
