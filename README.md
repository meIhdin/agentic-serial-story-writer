# Agentic Serial Story Writer

A LangGraph-based agentic system that plans and writes a 200-episode serial story from a one-line premise, with human-in-the-loop (HITL) approval, steering feedback, and stop/resume support.

**Premise used for the demo run:** *"A delivery rider realizes every address on today's route belongs to someone who died in the same building."*

See [DECISIONS.md](DECISIONS.md) for the design rationale (memory model, HITL placement, consistency guarding, and what breaks first at scale).

## Setup (under 5 minutes)

```bash
cd serial-story-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then edit .env and paste your GROQ_API_KEY
```

Get a free API key at [console.groq.com/keys](https://console.groq.com/keys).

## Running it

```bash
python main.py                                    # interactive HITL mode, prompts for a premise
python main.py --premise "your one-line premise"   # interactive, skips the premise prompt
python main.py --batch-demo                        # auto-approves everything (fast scripted runs)
```

The CLI auto-detects `outputs/story_state.json` and resumes from the saved `current_ep_index` if present — stop anytime with `[Q]uit & Save` and re-run `python main.py` to continue exactly where you left off.

### HITL flow

1. **Gate 1 — Arc plan**: the Planner generates all 200 episode beats (Act 1-4 structure) plus the opening cast and plot threads. You can `[A]pprove`, `[E]dit a beat`, or `[R]egenerate` before any prose is written.
2. **Gate 2 — Per episode**: for each episode, the Writer drafts and the Critic automatically checks it (word count, hook, dead-character misuse, contradictions, repetition) before you see it. You then choose:
   - `[A]pprove & Next`
   - `[R]ewrite with Feedback` — e.g. *"slow down the romance"*, *"kill character X"*. This creates a steering directive that propagates into **every future episode**, not just a patch to the current one.
   - `[M]anual Edit` — paste your own replacement text.
   - `[Q]uit & Save`
3. **Retroactive edits**: editing an already-approved episode flags all downstream episodes `DIRTY` (visible, not silently auto-regenerated) so you know what needs re-review.

## Architecture

```
config.py    -- model names, word-count bounds, token/retry budgets, verified Groq pricing
models.py    -- Pydantic schemas: Character, PlotThread, ArcBeat, EpisodeRecord, StoryState, + LLM I/O contracts
prompts.py   -- Planner / Writer / Critic / Reconciler prompt templates (strict JSON output)
engine.py    -- layered-memory assembly, Groq client + retry/fallback, LangGraph Writer<->Critic loop,
                Planner/Reconciler nodes, retroactive dirty-flagging, JSON persistence
main.py      -- rich interactive CLI: resume detection, Gate 1, Gate 2 loop
outputs/     -- story_state.json (resumable state), 200_episode_arc.json, episodes_1_to_15.md, run_metrics.json
```

The **only** part wired as a real LangGraph `StateGraph` is the Writer→Critic auto-retry loop (bounded by `MAX_WRITER_RETRIES`), since that's the automated loop that runs before a human ever sees a draft. Planning and reconciliation are one-shot calls — they don't branch or loop, so a full graph adds no value there.

Memory is **O(1) in the number of episodes** — see [DECISIONS.md §1](DECISIONS.md) for the exact 5-tier breakdown.

## Models

Originally speced against `llama-3.3-70b-versatile` / `llama-3.1-8b-instant`, both since retired from this account's Groq catalog. Substituted with the closest available pair:

| Role | Model | Verified rate (per 1M tokens) |
|---|---|---|
| Planner / Writer | `openai/gpt-oss-120b` | $0.15 in / $0.60 out |
| Critic / Summarizer / Reconciler | `openai/gpt-oss-20b` | $0.075 in / $0.30 out |
| Automatic daily-cap fallback | `qwen/qwen3.8-27b` | not billed (fallback only) |

These are reasoning models — `reasoning_effort` is tuned per role (`medium` for creative tasks, `low` for structured extraction) to control reasoning-token overhead, and `max_completion_tokens` is set generously per role so reasoning overhead can't silently truncate output.

## Cost & time to generate all 200 episodes

Measured from a real 15-episode run (see `outputs/run_metrics.json`):

- **Cost**: ~$0.0043/episode (Writer+Critic+Reconciler) + a one-time ~$0.0096 for the full 200-beat plan → **~$0.86 total for all 200 episodes**. Cost is not the constraint.
- **Throughput is the real constraint**: Groq's free tier caps each model at 200k tokens/**day**. Writer usage (~8,900 tok/ep) and Critic+Reconciler usage (~8,700 tok/ep) each cap out around **~22 episodes/day/model** on the free tier — confirmed by hitting this cap live during this run. At that rate, 200 episodes take **~9-10 calendar days** on free tier, or minutes on a paid tier (same $0.86, no daily cap).
- **Latency**: ~67s/episode end-to-end (writer + critic + occasional retry) → ~3.7 hours of pure generation time for 200 episodes if the daily cap weren't a factor.

To reduce this further: batch Critic+Reconciler calls across episodes where possible, cache/reuse the Story Bible representation instead of re-serializing it every call, or parallelize across multiple API keys.

## Known limitations / honesty

- A single writer retry is not always sufficient to fully resolve a Critic-flagged issue (observed: a repetition violation that survived one retry) — by design this escalates to the human rather than looping indefinitely, but it means some drafts do need a manual `[R]ewrite`/`[M]anual Edit` pass.
- `HumanDirective`s never expire once satisfied; see [DECISIONS.md §4](DECISIONS.md) for the identified risk and fix.
- Retroactive edits flag downstream episodes `DIRTY` but do not auto-regenerate them — that's a deliberate scope choice, not a bug (regeneration is a human decision).
