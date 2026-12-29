# Version Evolution: V1 → V2

> **Status note.** V1 is built and measured (branch `v1-legacy`, evidence data in `outputs/`). On `v2-dev` the backend core is implemented and tested with mocked LLMs (schemas, SQLite/Alembic layer, Ollama agents, guard, state machine, services); the API routes, React UI, OpenTelemetry wiring, Docker and CI are not built yet. **No V2 end-to-end run against real Ollama models has been measured yet**, so V2 quality/latency claims below remain design commitments, not results.

---

## 1. What V1 built

A CLI that plans and writes a 200-episode serial story from a one-line premise, with human-in-the-loop (HITL) control. Demo premise: *"A delivery rider realizes every address on today's route belongs to someone who died in the same building."*

- **Planner** → 200 arc beats + opening cast + plot threads (Gate 1: human approves the arc).
- **Writer ↔ Critic** loop per episode, bounded to one corrective retry, then escalate to the human (Gate 2: Approve / Rewrite w/ feedback / Manual edit / Quit).
- **Reconciler** after each approved episode: updates the Story Bible, plot threads, and a rolling ≤250-word summary.
- **5-tier layered memory** assembled per episode (target beat, bible, open threads, episode N-1 verbatim + rolling summary, active directives) so prompt size is O(1) in episode count.
- **Retroactive edits** flag all downstream episodes `DIRTY`.
- **Resume** from `outputs/story_state.json`.

### V1 tech decisions

| Area | V1 choice | Why it was reasonable then |
|---|---|---|
| Orchestration | LangGraph `StateGraph`, used **only** for the Writer→Critic retry loop | Only loop in the system; planning/reconciling are one-shot calls |
| LLMs | Groq-hosted `openai/gpt-oss-120b` (Planner/Writer), `openai/gpt-oss-20b` (Critic/Summarizer/Reconciler), `qwen/qwen3.8-27b` as daily-cap fallback | Free tier, fast, strong prose from the 120b |
| Schemas | Pydantic v2 (`models.py`) with strict JSON-out prompts | Typed contracts for LLM I/O |
| Persistence | Single JSON file (`outputs/story_state.json`) | Zero-setup stop/resume |
| UI | `rich` interactive CLI | Fastest path to a working HITL loop |
| Resilience | Exponential backoff on 429s + `MODEL_FALLBACKS` | Needed after hitting free-tier limits live |

### Real measurements (15-episode run, `outputs/run_metrics.json`)

| Metric | Value |
|---|---|
| Episodes generated | 15 (2 HITL interventions: Ep5 introduce guard Vikram, Ep10 kill Vikram) |
| Tokens (totals block) | 234,439 prompt + 84,368 completion |
| Cost (totals block) | $0.0657 (~$0.0044/episode) |
| LLM wall time (totals block) | 1,206 s; mean per-episode call latency 64 s (first pass) |
| Episodes needing a writer retry | 12 of 15 (only Ep 1, 2, 7 passed first try) |
| Episodes **failing the critic after retry** | **7 of 15** — Ep 4, 6, 10, 11, 12, 13, 14 |
| Word counts of those 7 | 846, 715, 906, 801, **963**, 771, 852 (cap is 700; all 7 exceed it) |
| Projected 200-episode cost | ~$0.86 (cost was never the constraint) |
| Projected free-tier time | ~9–10 calendar days (~22 episodes/day/model) |

> Per-episode figures are first-pass values. Ep 12–15 were regenerated after crashes/fixes; the saved state holds 823 / 605 / 601 / 518 words. Ep 12's per-call stats were lost in the crash and were deliberately not fabricated (`patch_notes` in `run_metrics.json`). Note that the regenerated Ep 12 (823) and Ep 4, 6, 10, 11 in the saved state are **still over 700 words**.

### Exact bugs and limits found

1. **7/15 critic failures.** The one-retry-then-escalate policy meant nearly half the episodes reached the human already flagged as failing. A single retry rarely fixed it (12 retries were used; only 5 of those episodes passed afterwards).
2. **963-word drift.** The Writer routinely ignored the 400–700 word target (Ep 12: 963, Ep 10: 906). The word count is computed deterministically in Python, but only *after* an expensive Writer call, and only reported via the LLM Critic's feedback loop.
3. **Non-expiring directives.** A satisfied `HumanDirective` stays in Tier 5 forever. Root cause of the Ep 12 bug where the Writer re-staged Vikram's death scene from Ep 11. In the saved `story_state.json`, both Vikram directives are still `active: true` at Ep 15. The V1 patch (a prompt-level "treat as DONE" constraint plus a Critic repetition check) papers over it; the directive list still grows unbounded.
4. **Unreconciled dirty edits.** `flag_downstream_dirty()` only sets `status = "DIRTY"`. A retroactive edit replaces the episode text but does **not** re-run the Reconciler, so the Story Bible, plot threads, and rolling summary silently go stale relative to the edit — and nothing ever transitions episodes out of `DIRTY` automatically.
5. **Groq 200k tokens/day cap.** Each model is capped at 200k TPD on the free tier (Writer ~8.9k tok/ep, Critic+Reconciler ~8.7k tok/ep → ~22 episodes/day/model). Both caps were hit mid-run and crashed the process once.
6. **CLI-only / JSON-only.** One local user at a terminal, state in a single JSON file: no concurrent stories, no queryable history, no run/token/cost analytics except a hand-built `run_metrics.json`, no way for a non-technical writer to use it, no atomic writes.

---

## 2. How V2 solves each one

| V1 problem | V2 answer | Where it lives |
|---|---|---|
| LangGraph used for a single loop; opaque state | **PydanticAI agents + an explicit Python state machine** (`PLAN → WRITE → GUARD → CRITIC → RECONCILE → AWAIT_HUMAN`). Transitions, retry budgets, and resume points are plain, unit-testable code. | `backend/app/orchestrator/`, `backend/app/agents/` |
| JSON file, no history, non-atomic | **SQLite (WAL mode) + SQLAlchemy 2.0** with Alembic migrations. Stories, episodes, directives, runs, and LLM calls are rows. Existing V1 state (`backend/seed/v1_story_state.json`, moved from `outputs/story_state.json`) is imported by a one-time, idempotent migration. | `backend/app/db/` |
| Groq 200k TPD cap, API dependency | **Ollama local models**, per-agent model env vars (`PLANNER_MODEL`, `WRITER_MODEL`, `CRITIC_MODEL`, …). No daily token cap; swap models per agent without code changes. | `backend/app/config.py`, `.env.example` |
| CLI-only | **FastAPI** backend + **React** SaaS-style UI (arc approval, episode review, directive management, DIRTY queue). The CLI's gates become API endpoints. | `backend/app/api/`, `frontend/` (planned) |
| No visibility into where time/tokens go | **OpenTelemetry → Jaeger**: one trace per episode, a span per agent call and per guard check, with model, tokens, retries, and word count as attributes. | `backend/app/observability/` |
| 963-word drift; 7/15 critic failures | **Deterministic pre-critic guard**: exact word count, dead/missing-character acting, and n-gram/similarity repetition vs. episode N-1 are checked in pure Python *before* any Critic LLM call. Failures go straight back to the Writer with exact, measured feedback (e.g. "963 words, cut ≥263"). The LLM Critic only judges what code cannot (cliffhanger quality, contradictions). Thresholds were calibrated on V1's real episodes. | `backend/app/evals/guards.py` |
| Non-expiring directives | **Auto-expiring directives**: directives have a lifecycle `ACTIVE → FULFILLED | EXPIRED`. The Reconciler reports `fulfilled_directive_ids` (validated against real ids) after each approved episode, and directives with `expires_after_ep` expire automatically; neither stays in Tier 5. | `backend/app/agents/reconciler.py`, `backend/app/services/reconciliation.py` |
| Dirty edits never reconciled | A retroactive edit enqueues a **reconcile-from-N job**: bible, threads, and rolling summary are rebuilt from the edited episode forward; downstream episodes stay `DIRTY` until the human re-approves or regenerates them, with the reason recorded. | `backend/app/services/`, `backend/app/orchestrator/` |
| Regressions caught by hand | **Pytest + evals**: unit tests for guard/state machine/expiry; replayable evals over the V1 15-episode fixture (e.g. "no episode > 700 words after guard", "Ep 12 repetition is flagged"). | `backend/tests/`, `backend/app/evals/` |
| "Works on my machine" | **Docker Compose** (backend, frontend, Ollama, Jaeger) + **CI** (lint, pytest, evals on fixtures) | repo root (planned) |

What is carried over unchanged because it worked: the 5-tier layered memory, the two HITL gates, directive-as-steering semantics, bounded retry-then-escalate, and the V1 data (`backend/seed/v1_story_state.json`, `outputs/200_episode_arc.json`, `outputs/episodes_1_to_15.md`, `outputs/run_metrics.json`) as the migration source and eval fixture.

### Honest V2 trade-offs

- **Local models are weaker.** The 16 GB-friendly defaults (`qwen2.5:7b` for Planner/Writer, `qwen2.5:3b` for Critic/Reconciler/Summarizer) will likely write worse prose and follow JSON schemas less reliably than `gpt-oss-120b`/`20b`; a 3B Critic in particular will miss subtle contradictions. PydanticAI's validation-and-retry mitigates schema errors but not quality. Expect more guard/Critic retries, not fewer, until prompts are retuned.
- **Throughput depends on the user's hardware.** Removing the TPD cap trades it for GPU/RAM limits; on a laptop a 7B model may be *slower* per episode than Groq was (V1: ~64 s/episode). Unmeasured for V2.
- **We now own the orchestration.** Dropping LangGraph means hand-written retry, resume, and persistence logic. It's simpler to read and test, but there's no free checkpointing or graph visualisation.
- **The guard only catches what's measurable.** It fixes length, hook, and repetition cheaply; it does nothing for subtle plot contradictions, which still rely on a (weaker, local) LLM Critic.
- **Expiry heuristics can be wrong.** An auto-expired directive that wasn't really satisfied silently stops steering; mitigation is to show expiries in the UI and allow one-click reinstatement.
- **More moving parts.** React UI, Docker, OTel/Jaeger, migrations: a bigger surface to maintain than a 5-file CLI, and overkill for a single user.
- **SQLite is single-writer.** Fine for one user or a small team with WAL; not for real multi-tenant concurrency (see V3 in [ROADMAP_NEXT.md](ROADMAP_NEXT.md)).
- **PydanticAI is young.** Its API has moved quickly; pin versions and wrap it behind `agents/` so a swap is local.
