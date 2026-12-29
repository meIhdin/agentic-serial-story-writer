from __future__ import annotations

import pytest

from app.agents.memory import (
    ContextBudgetError,
    MemorySnapshot,
    assemble_writer_context,
    estimate_tokens,
)
from app.schemas import ArcBeatCreate, CharacterCreate, CharacterStatus, PlotThreadCreate


class Dir:
    def __init__(self, id: str, text: str) -> None:
        self.id, self.text = id, text


BEAT = ArcBeatCreate(episode_num=4, title="The Ledger", core_conflict="Alex finds it", cliffhanger_hook="a name")


def snapshot(prev_words: int = 50, summary_words: int = 50, cast: int = 3, directives=()) -> MemorySnapshot:
    return MemorySnapshot(
        beat=BEAT,
        characters=[
            CharacterCreate(
                name=f"Char{i}", role="ally", known_secrets=["a long secret " * 5],
                relationships={"Alex": "friend of a friend"},
            )
            for i in range(cast)
        ]
        + [CharacterCreate(name="Vikram", role="guard", status=CharacterStatus.DEAD)],
        open_threads=[PlotThreadCreate(key="T1", description="the main mystery " * 10, introduced_ep=1)],
        previous_episode_text=" ".join(f"prev{i}" for i in range(prev_words)),
        rolling_summary=" ".join(f"sum{i}" for i in range(summary_words)),
        active_directives=list(directives),
    )


def test_small_context_is_untouched_and_contains_all_five_tiers():
    ctx = assemble_writer_context(snapshot(), max_tokens=3500)
    assert not ctx.trimmed and ctx.degradation == "full"
    assert sorted(ctx.tiers) == [1, 2, 3, 4, 5]
    assert "TIER 1" in ctx.prompt_body and "TIER 5" in ctx.prompt_body
    assert ctx.token_estimate <= 3500


def test_budget_is_enforced_by_trimming_history_first_and_keeping_the_ending():
    snap = snapshot(prev_words=700, summary_words=250)
    full = assemble_writer_context(snap, max_tokens=100_000).token_estimate
    budget = full - 400
    ctx = assemble_writer_context(snap, max_tokens=budget)
    assert ctx.trimmed and ctx.token_estimate <= budget
    assert estimate_tokens(ctx.prompt_body) <= budget + 10  # joined-tier overhead only
    assert "prev699" in ctx.tiers[4]  # the end of N-1 (cliffhanger) survives trimming


def test_dead_status_directives_and_beat_are_never_trimmed():
    directives = [Dir("d1", "Kill off Vikram mysteriously")]
    snap = snapshot(prev_words=700, summary_words=250, directives=directives)
    ctx = assemble_writer_context(snap, max_tokens=700)
    assert "status=DEAD" in ctx.tiers[2]
    assert "Kill off Vikram" in ctx.tiers[5]
    assert "The Ledger" in ctx.tiers[1]


def test_impossible_budget_raises_instead_of_silently_overflowing():
    with pytest.raises(ContextBudgetError):
        assemble_writer_context(snapshot(cast=60), max_tokens=500)
