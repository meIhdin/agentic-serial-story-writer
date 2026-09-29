"""LangGraph state machine + execution nodes: planner, writer, critic, reconciler.

Design notes:
- `assemble_writer_context` is the O(1) layered-memory contract (Tiers 1-5): its
  size is bounded by cast size + open-thread count + one verbatim episode + a
  fixed ~250-word rolling summary + active directives -- NEVER by how many
  episodes N have been written. This is what keeps episode 150 as cheap as
  episode 5.
- The Writer<->Critic auto-retry loop is the only part wired as an actual
  LangGraph `StateGraph`, since it is the bounded automated loop that runs
  before a human ever sees a draft. Planning and reconciliation are one-shot
  calls invoked directly by the CLI -- they don't branch or loop.
- Every LLM call returns an `LLMCallResult` (tokens + latency) so the CLI can
  render per-episode cost/latency without re-deriving it later.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, TypedDict

from groq import Groq, RateLimitError
from langgraph.graph import END, StateGraph
from pydantic import BaseModel

import config
from models import (
    ArcBeat,
    ArcPlanResponse,
    Character,
    CriticVerdict,
    PlotThread,
    ReconcilerOutput,
    StoryState,
)
from prompts import (
    build_critic_messages,
    build_planner_messages,
    build_reconciler_messages,
    build_writer_messages,
    build_writer_retry_messages,
)

_client: Groq | None = None


def _get_client() -> Groq:
    global _client
    if _client is None:
        if not config.GROQ_API_KEY:
            raise RuntimeError(
                "GROQ_API_KEY is not set. Copy .env.example to .env and add your key."
            )
        _client = Groq(api_key=config.GROQ_API_KEY)
    return _client


@dataclass
class LLMCallResult:
    content: str
    prompt_tokens: int
    completion_tokens: int
    latency_seconds: float
    model: str

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def estimated_cost_usd(self) -> float:
        pricing = config.MODEL_PRICING_PER_1M_TOKENS.get(self.model)
        if not pricing:
            return 0.0
        return (
            self.prompt_tokens * pricing["prompt"]
            + self.completion_tokens * pricing["completion"]
        ) / 1_000_000


def _call_llm_once(
    messages: list[dict],
    model: str,
    temperature: float,
    max_completion_tokens: int | None,
    reasoning_effort: str | None,
) -> LLMCallResult:
    """A single raw Groq chat completion call, no retry logic."""
    client = _get_client()
    kwargs: dict[str, Any] = dict(
        model=model,
        messages=messages,
        temperature=temperature,
        timeout=config.LLM_REQUEST_TIMEOUT_SECONDS,
    )
    if max_completion_tokens is not None:
        kwargs["max_completion_tokens"] = max_completion_tokens
    if reasoning_effort is not None:
        kwargs["reasoning_effort"] = reasoning_effort
    start = time.perf_counter()
    resp = client.chat.completions.create(**kwargs)
    latency = time.perf_counter() - start
    usage = resp.usage
    return LLMCallResult(
        content=resp.choices[0].message.content or "",
        prompt_tokens=usage.prompt_tokens if usage else 0,
        completion_tokens=usage.completion_tokens if usage else 0,
        latency_seconds=latency,
        model=model,
    )


def _call_llm(
    messages: list[dict],
    model: str,
    temperature: float,
    max_completion_tokens: int | None = None,
    reasoning_effort: str | None = None,
) -> LLMCallResult:
    """One resilient Groq chat completion call with latency/usage capture.

    Retries transient network/timeout errors up to MAX_LLM_CALL_RETRIES times
    with linear backoff. HTTP 429 (rate limit) gets its own longer budget of
    exponential backoff, since Groq's free-tier TPM limit is the most likely
    failure mode during a batch run. If the rate-limit retry budget is
    exhausted and a fallback model is configured (e.g. the model hit its
    daily token cap, not just a transient per-minute limit), fails over to
    the fallback model rather than blocking the whole run.
    """
    last_error: Exception | None = None
    max_attempts = max(config.MAX_LLM_CALL_RETRIES, config.MAX_RATE_LIMIT_RETRIES)
    for attempt in range(1, max_attempts + 1):
        try:
            return _call_llm_once(messages, model, temperature, max_completion_tokens, reasoning_effort)
        except RateLimitError as exc:
            last_error = exc
            # A daily-cap ("TPD") limit won't clear within our backoff window,
            # unlike a per-minute ("TPM") limit -- stop burning retries on it.
            if "per day" in str(exc) or "TPD" in str(exc):
                break
            if attempt < config.MAX_RATE_LIMIT_RETRIES:
                backoff = config.RATE_LIMIT_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1))
                time.sleep(backoff)
        except Exception as exc:  # noqa: BLE001 - deliberately broad, retried below
            last_error = exc
            if attempt < config.MAX_LLM_CALL_RETRIES:
                time.sleep(config.LLM_CALL_BACKOFF_SECONDS * attempt)
            else:
                break  # non-rate-limit retry budget exhausted, stop early

    fallback_model = config.MODEL_FALLBACKS.get(model)
    if isinstance(last_error, RateLimitError) and fallback_model:
        try:
            # reasoning_effort is a gpt-oss-specific param; drop it for the fallback.
            return _call_llm_once(messages, fallback_model, temperature, max_completion_tokens, None)
        except Exception as fallback_exc:  # noqa: BLE001
            last_error = fallback_exc

    raise RuntimeError(f"Groq call failed after {max_attempts} attempts: {last_error}")


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.endswith("```"):
            t = t.rsplit("```", 1)[0]
    return t.strip()


def _call_structured(
    messages: list[dict],
    model: str,
    temperature: float,
    schema: type[BaseModel],
    max_completion_tokens: int | None = None,
    reasoning_effort: str | None = None,
) -> tuple[BaseModel, LLMCallResult]:
    """Call the LLM and parse its reply as `schema`, retrying with a repair
    instruction if the JSON is malformed or fails validation."""
    working_messages = list(messages)
    last_error: Exception | None = None
    for attempt in range(1, config.MAX_LLM_CALL_RETRIES + 1):
        result = _call_llm(working_messages, model, temperature, max_completion_tokens, reasoning_effort)
        try:
            parsed = schema.model_validate(json.loads(_strip_fences(result.content)))
            return parsed, result
        except Exception as exc:  # noqa: BLE001 - JSON/validation errors, repaired below
            last_error = exc
            working_messages = messages + [
                {"role": "assistant", "content": result.content},
                {
                    "role": "user",
                    "content": (
                        "That was not valid JSON matching the required schema. "
                        f"Error: {exc}. Return ONLY the corrected JSON object."
                    ),
                },
            ]
    raise RuntimeError(
        f"Failed to get valid structured output after {config.MAX_LLM_CALL_RETRIES} attempts: {last_error}"
    )


# --------------------------------------------------------------------------
# Layered memory assembly (the O(1) context contract)
# --------------------------------------------------------------------------


def assemble_writer_context(story: StoryState, episode_num: int) -> dict[str, Any]:
    """Build the exact Tier 1-5 inputs for the writer node.

    Size is bounded by cast size, open-thread count, one verbatim episode, a
    fixed-length rolling summary, and active directive count -- never by the
    total number of episodes written so far.
    """
    beat = story.get_beat(episode_num)
    if beat is None:
        raise ValueError(f"No arc beat found for episode {episode_num}")
    prev_ep = story.get_episode(episode_num - 1)
    return {
        "target_beat": beat,
        "story_bible_characters": list(story.story_bible.characters.values()),
        "open_threads": story.get_open_threads(),
        "previous_episode_text": prev_ep.content if prev_ep else "",
        "rolling_summary": story.rolling_summary,
        "active_directives": [d.text for d in story.get_active_directives()],
    }


# --------------------------------------------------------------------------
# Plain (non-graph) nodes: Planner, Reconciler
# --------------------------------------------------------------------------


def plan_arc_node(premise: str) -> tuple[ArcPlanResponse, LLMCallResult]:
    """Generate the full macro arc (all TOTAL_EPISODES beats + opening cast)."""
    messages = build_planner_messages(premise)
    return _call_structured(
        messages,
        config.PLANNER_MODEL,
        config.DEFAULT_TEMPERATURE_PLANNER,
        ArcPlanResponse,
        max_completion_tokens=config.PLANNER_MAX_COMPLETION_TOKENS,
        reasoning_effort=config.REASONING_EFFORT_CREATIVE,
    )


def reconciler_node(
    *,
    episode_content: str,
    episode_num: int,
    current_characters: list[Character],
    current_threads: list[PlotThread],
    previous_rolling_summary: str,
) -> tuple[ReconcilerOutput, LLMCallResult]:
    """Extract state deltas from an approved episode and compress history."""
    messages = build_reconciler_messages(
        episode_content=episode_content,
        episode_num=episode_num,
        current_characters=current_characters,
        current_threads=current_threads,
        previous_rolling_summary=previous_rolling_summary,
    )
    return _call_structured(
        messages,
        config.RECONCILER_MODEL,
        config.DEFAULT_TEMPERATURE_RECONCILER,
        ReconcilerOutput,
        max_completion_tokens=config.RECONCILER_MAX_COMPLETION_TOKENS,
        reasoning_effort=config.REASONING_EFFORT_STRUCTURED,
    )


# --------------------------------------------------------------------------
# Writer <-> Critic loop (the real LangGraph StateGraph)
# --------------------------------------------------------------------------


class DraftState(TypedDict, total=False):
    target_beat: ArcBeat
    story_bible_characters: list[Character]
    open_threads: list[PlotThread]
    previous_episode_text: str
    rolling_summary: str
    active_directives: list[str]
    writer_messages: list[dict]
    draft: str
    word_count: int
    critic_verdict: CriticVerdict
    retry_count: int
    call_log: list[LLMCallResult]


def _writer_node(state: DraftState) -> DraftState:
    retry_count = state.get("retry_count", 0)
    call_log = state.get("call_log", [])
    if retry_count == 0:
        messages = build_writer_messages(
            target_beat=state["target_beat"],
            story_bible_characters=state["story_bible_characters"],
            open_threads=state["open_threads"],
            previous_episode_text=state["previous_episode_text"],
            rolling_summary=state["rolling_summary"],
            active_directives=state["active_directives"],
        )
    else:
        verdict = state["critic_verdict"]
        feedback = verdict.feedback or "; ".join(
            verdict.dead_character_violations
            + verdict.contradiction_notes
            + verdict.repetition_violations
            + verdict.other_issues
        )
        messages = build_writer_retry_messages(state["writer_messages"], state["draft"], feedback)

    result = _call_llm(
        messages,
        config.WRITER_MODEL,
        config.DEFAULT_TEMPERATURE_WRITER,
        max_completion_tokens=config.WRITER_MAX_COMPLETION_TOKENS,
        reasoning_effort=config.REASONING_EFFORT_CREATIVE,
    )
    draft = result.content.strip()
    return {
        "writer_messages": messages,
        "draft": draft,
        "word_count": len(draft.split()),
        "call_log": call_log + [result],
    }


def _critic_node(state: DraftState) -> DraftState:
    messages = build_critic_messages(
        episode_content=state["draft"],
        target_beat=state["target_beat"],
        story_bible_characters=state["story_bible_characters"],
        open_threads=state["open_threads"],
        previous_episode_text=state.get("previous_episode_text", ""),
    )
    verdict, result = _call_structured(
        messages,
        config.CRITIC_MODEL,
        config.DEFAULT_TEMPERATURE_CRITIC,
        CriticVerdict,
        max_completion_tokens=config.CRITIC_MAX_COMPLETION_TOKENS,
        reasoning_effort=config.REASONING_EFFORT_STRUCTURED,
    )
    # Word count is checked deterministically in Python, not trusted from the LLM.
    word_count = state["word_count"]
    word_count_ok = config.EPISODE_MIN_WORDS <= word_count <= config.EPISODE_MAX_WORDS
    verdict.word_count_ok = word_count_ok
    if not word_count_ok:
        direction = "Cut" if word_count > config.EPISODE_MAX_WORDS else "Expand"
        verdict.other_issues.append(
            f"{direction} the draft: it is {word_count} words, required range is "
            f"{config.EPISODE_MIN_WORDS}-{config.EPISODE_MAX_WORDS} words."
        )
    verdict.passed = verdict.passed and word_count_ok and not verdict.repetition_violations
    return {
        "critic_verdict": verdict,
        "call_log": state.get("call_log", []) + [result],
    }


def _route_after_critic(state: DraftState) -> str:
    verdict = state["critic_verdict"]
    retry_count = state.get("retry_count", 0)
    if verdict.passed:
        return "done"
    if retry_count >= config.MAX_WRITER_RETRIES:
        return "done"  # escalate the failing draft to the human rather than loop forever
    return "retry"


def _increment_retry(state: DraftState) -> DraftState:
    return {"retry_count": state.get("retry_count", 0) + 1}


def _build_episode_draft_graph():
    graph = StateGraph(DraftState)
    graph.add_node("writer", _writer_node)
    graph.add_node("critic", _critic_node)
    graph.add_node("bump_retry", _increment_retry)
    graph.set_entry_point("writer")
    graph.add_edge("writer", "critic")
    graph.add_conditional_edges(
        "critic", _route_after_critic, {"retry": "bump_retry", "done": END}
    )
    graph.add_edge("bump_retry", "writer")
    return graph.compile()


episode_draft_graph = _build_episode_draft_graph()


@dataclass
class DraftResult:
    draft: str
    word_count: int
    critic_verdict: CriticVerdict
    retries_used: int
    call_log: list[LLMCallResult] = field(default_factory=list)

    @property
    def total_cost_usd(self) -> float:
        return sum(c.estimated_cost_usd for c in self.call_log)

    @property
    def total_latency_seconds(self) -> float:
        return sum(c.latency_seconds for c in self.call_log)


def run_writer_critic_loop(story: StoryState, episode_num: int) -> DraftResult:
    """Public entry point: draft + auto-critique one episode via the graph."""
    context = assemble_writer_context(story, episode_num)
    final_state = episode_draft_graph.invoke({**context, "retry_count": 0, "call_log": []})
    return DraftResult(
        draft=final_state["draft"],
        word_count=final_state["word_count"],
        critic_verdict=final_state["critic_verdict"],
        retries_used=final_state.get("retry_count", 0),
        call_log=final_state.get("call_log", []),
    )


# --------------------------------------------------------------------------
# Retroactive invalidation
# --------------------------------------------------------------------------


def flag_downstream_dirty(story: StoryState, edited_episode_num: int) -> list[int]:
    """Mark every completed episode after `edited_episode_num` as DIRTY.

    Does not auto-regenerate them; the human decides what to do with flagged
    episodes on a later pass.
    """
    flagged: list[int] = []
    for ep in story.completed_episodes:
        if ep.episode_num > edited_episode_num:
            ep.status = "DIRTY"
            flagged.append(ep.episode_num)
    return flagged


# --------------------------------------------------------------------------
# Persistence (stop/resume)
# --------------------------------------------------------------------------


def save_state(story: StoryState) -> None:
    config.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    config.STORY_STATE_PATH.write_text(story.model_dump_json(indent=2))


def load_state() -> StoryState | None:
    if not config.STORY_STATE_PATH.exists():
        return None
    return StoryState.model_validate_json(config.STORY_STATE_PATH.read_text())
