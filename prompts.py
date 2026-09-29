"""Prompt templates for the Planner, Writer, Critic, and Reconciler nodes.

Every node asks the LLM for strict JSON matching one of the `models.py`
structured-output contracts. Each builder returns a list of chat messages
(`[{"role": ..., "content": ...}]`) ready to pass to the Groq client.
"""
from __future__ import annotations

import json

from config import (
    EPISODE_MAX_WORDS,
    EPISODE_MIN_WORDS,
    ROLLING_SUMMARY_MAX_WORDS,
    TOTAL_EPISODES,
)
from models import ArcBeat, ArcPlanResponse, Character, CriticVerdict, PlotThread, ReconcilerOutput

# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------


def _schema_instructions(model: type) -> str:
    """Render a compact instruction telling the LLM to return JSON matching
    the given Pydantic model's schema, with no prose or markdown fences."""
    schema = model.model_json_schema()
    return (
        "Respond with ONLY a single valid JSON object (no markdown fences, "
        "no commentary before or after) matching this JSON Schema:\n"
        f"{json.dumps(schema, indent=2)}"
    )


def _characters_block(characters: list[Character]) -> str:
    if not characters:
        return "(none yet)"
    lines = []
    for c in characters:
        secrets = ", ".join(c.known_secrets) or "none"
        rels = ", ".join(f"{k}: {v}" for k, v in c.relationships.items()) or "none"
        lines.append(
            f"- {c.name} [{c.role}] status={c.status.value} "
            f"location={c.last_known_location} secrets=[{secrets}] relationships=[{rels}]"
        )
    return "\n".join(lines)


def _threads_block(threads: list[PlotThread]) -> str:
    if not threads:
        return "(none open)"
    return "\n".join(
        f"- [{t.id}] ({t.status.value}) introduced ep{t.introduced_ep}: {t.description}"
        for t in threads
    )


def _directives_block(directives: list[str]) -> str:
    if not directives:
        return "(none active)"
    return "\n".join(f"- {d}" for d in directives)


# --------------------------------------------------------------------------
# Planner
# --------------------------------------------------------------------------

PLANNER_SYSTEM_PROMPT = f"""You are the Story Architect for a serialized fiction platform.
You design the complete macro-arc for a {TOTAL_EPISODES}-episode serial before a single
episode is written. You think in a classic four-act dramatic structure:
Act 1 (setup/inciting incident), Act 2A (rising complications), Act 2B (midpoint
reversal and escalation), Act 3 (crisis/darkest hour), Act 4 (climax and resolution).

Rules:
- Produce exactly {TOTAL_EPISODES} beats, one per episode, episode_num from 1 to {TOTAL_EPISODES}.
- Every beat must have a distinct core_conflict and a cliffhanger_hook that creates
  forward pull into the next episode.
- Introduce named characters and open plot threads that the beats can reference.
- No beat may resolve every open thread at once; stagger reveals across the full run.
- Assign each beat an act number 1-4 consistent with the structure above.
"""


def build_planner_messages(premise: str) -> list[dict]:
    user_prompt = (
        f"Premise: {premise}\n\n"
        f"Plan the full {TOTAL_EPISODES}-episode arc now.\n\n"
        f"{_schema_instructions(ArcPlanResponse)}"
    )
    return [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


# --------------------------------------------------------------------------
# Writer
# --------------------------------------------------------------------------

WRITER_SYSTEM_PROMPT = f"""You are the Episode Writer for a serialized fiction platform.
You write ONE episode at a time using only the layered context you are given —
never invent facts that contradict the Story Bible or Open Plot Threads.

Hard rules:
- Length: {EPISODE_MIN_WORDS}-{EPISODE_MAX_WORDS} words. Not shorter, not longer.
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


def build_writer_messages(
    *,
    target_beat: ArcBeat,
    story_bible_characters: list[Character],
    open_threads: list[PlotThread],
    previous_episode_text: str,
    rolling_summary: str,
    active_directives: list[str],
) -> list[dict]:
    user_prompt = f"""=== TIER 1: TARGET BEAT (Episode {target_beat.episode_num}) ===
Title: {target_beat.title}
Core conflict: {target_beat.core_conflict}
Required cliffhanger direction: {target_beat.cliffhanger_hook}

=== TIER 2: STORY BIBLE (characters) ===
{_characters_block(story_bible_characters)}

=== TIER 3: OPEN PLOT THREADS ===
{_threads_block(open_threads)}

=== TIER 4: IMMEDIATE CONTEXT ===
-- Previous episode (verbatim) --
{previous_episode_text or "(this is the first episode)"}

-- Rolling summary of earlier episodes (~{ROLLING_SUMMARY_MAX_WORDS} words) --
{rolling_summary or "(no earlier episodes)"}

=== TIER 5: ACTIVE HUMAN STEERING DIRECTIVES ===
{_directives_block(active_directives)}

Write episode {target_beat.episode_num} now, honoring all constraints above."""
    return [
        {"role": "system", "content": WRITER_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def build_writer_retry_messages(
    original_messages: list[dict], draft: str, critic_feedback: str
) -> list[dict]:
    """Append a corrective turn asking the writer to fix a failed draft."""
    return original_messages + [
        {"role": "assistant", "content": draft},
        {
            "role": "user",
            "content": (
                "The Critic rejected this draft. Rewrite the FULL episode "
                f"fixing these issues, still {EPISODE_MIN_WORDS}-{EPISODE_MAX_WORDS} "
                "words and still ending on a cliffhanger. Output only the "
                f"revised prose.\n\nCritic feedback:\n{critic_feedback}"
            ),
        },
    ]


# --------------------------------------------------------------------------
# Critic
# --------------------------------------------------------------------------

CRITIC_SYSTEM_PROMPT = """You are the Inconsistency Guard for a serialized fiction platform.
You verify a drafted episode against the Story Bible, Open Plot Threads, and the
previous episode BEFORE a human ever reads it. You are strict and literal-minded.

Check for:
1. Word count: does the draft look within the required range (roughly count words)?
2. Cliffhanger: does it end on a genuine unresolved hook, not a resolved/calm beat?
3. Dead/missing character violations: does any character marked DEAD or MISSING
   appear acting as if alive/present (outside flashback/vision/memory)?
4. Contradictions: does the draft contradict any character's known location,
   relationship, or secret, or contradict an open thread's established facts?
5. Repetition vs. the previous episode: compare the draft line-by-line against
   the previous episode text provided below. Fail if the draft re-narrates the
   same scene, event, dialogue, or beat that already happened in the previous
   episode (e.g. replaying a death, reveal, or arrival that already occurred),
   instead of advancing the story forward from its cliffhanger. Quote the
   overlapping passages in `repetition_violations` if you find any.

Be conservative: only fail on clear, specific violations you can name."""


def build_critic_messages(
    *,
    episode_content: str,
    target_beat: ArcBeat,
    story_bible_characters: list[Character],
    open_threads: list[PlotThread],
    previous_episode_text: str = "",
) -> list[dict]:
    user_prompt = f"""=== EPISODE DRAFT (Episode {target_beat.episode_num}) ===
{episode_content}

=== PREVIOUS EPISODE (verbatim, for repetition comparison) ===
{previous_episode_text or "(this is the first episode)"}

=== STORY BIBLE (characters) ===
{_characters_block(story_bible_characters)}

=== OPEN PLOT THREADS ===
{_threads_block(open_threads)}

=== REQUIRED BEAT ===
Core conflict: {target_beat.core_conflict}
Required cliffhanger direction: {target_beat.cliffhanger_hook}

{_schema_instructions(CriticVerdict)}"""
    return [
        {"role": "system", "content": CRITIC_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


# --------------------------------------------------------------------------
# Reconciler
# --------------------------------------------------------------------------

RECONCILER_SYSTEM_PROMPT = """You are the State Reconciler for a serialized fiction platform.
Given an approved episode, extract every state change and compress the story
so far into a compact rolling summary. Be exhaustive about character status
changes (deaths, disappearances, relocations) and new/resolved plot threads —
downstream episodes depend entirely on your accuracy."""


def build_reconciler_messages(
    *,
    episode_content: str,
    episode_num: int,
    current_characters: list[Character],
    current_threads: list[PlotThread],
    previous_rolling_summary: str,
) -> list[dict]:
    user_prompt = f"""=== EPISODE {episode_num} (approved, verbatim) ===
{episode_content}

=== CURRENT STORY BIBLE (before this episode) ===
{_characters_block(current_characters)}

=== CURRENT OPEN PLOT THREADS (before this episode) ===
{_threads_block(current_threads)}

=== PREVIOUS ROLLING SUMMARY ===
{previous_rolling_summary or "(none yet)"}

Extract state changes caused by this episode and produce an updated rolling
summary (<= {ROLLING_SUMMARY_MAX_WORDS} words) that folds this episode in and
drops the oldest episode it displaces.

{_schema_instructions(ReconcilerOutput)}"""
    return [
        {"role": "system", "content": RECONCILER_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
