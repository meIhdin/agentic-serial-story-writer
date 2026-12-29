# Roadmap: What's Next

Companion to [VERSION_EVOLUTION.md](VERSION_EVOLUTION.md). Priorities: **P0** = blocks V2 release, **P1** = should ship with V2 or immediately after, **P2** = planned for a later version, **P3** = exploratory.

---

## 1. V2 scope (in)

| Item | Priority |
|---|---|
| Modular monolith under `backend/app/` (`api`, `services`, `orchestrator`, `agents`, `db`, `schemas`, `evals`, `observability`) | P0 |
| PydanticAI agents (Planner, Writer, Critic, Reconciler, Summarizer) on Ollama, per-agent model env vars | P0 |
| Explicit Python state machine with bounded retries and resumable steps | P0 |
| SQLite (WAL) + SQLAlchemy 2.0 + Alembic; one-time import of V1 `backend/seed/v1_story_state.json` | P0 |
| Deterministic pre-critic guard (word count, cliffhanger, dead characters, N-1 overlap) | P0 |
| Auto-expiring directives | P0 |
| Reconcile-from-N after retroactive edits | P0 |
| FastAPI endpoints for both HITL gates, directives, DIRTY queue | P0 |
| Pytest suite + evals over the V1 15-episode fixture | P0 |
| OpenTelemetry traces → Jaeger | P1 |
| React UI (arc approval, episode review, directives, DIRTY queue) | P1 |
| Docker Compose (backend, frontend, Ollama, Jaeger) + CI | P1 |

**Out of scope for V2:** auth/multi-user, background workers, vector retrieval, hosted deploy, any non-Ollama provider.

## 2. Known limitations (V2 as designed)

- Single user / single writer: SQLite WAL allows concurrent readers but one writer; generation runs in-process with the API.
- Long generations are tied to the API process; a crash mid-episode resumes from the last completed state-machine step, not mid-LLM-call.
- Local-model quality and speed are hardware-dependent and **unmeasured** for V2; V1 numbers (7/15 critic failures, ~64 s/episode) are the baseline to beat.
- The guard is syntactic; semantic contradictions rely on the LLM Critic.
- Directive expiry is heuristic (state-change or max-N-episodes), so it can expire too early or too late.
- No auth: the API must not be exposed beyond localhost.
- Memory remains the V1 5-tier model; no semantic recall of older episodes beyond bible, threads, and the rolling summary.

## 3. Tech debt

- V1 modules were removed from this branch once ported (still available on the `v1-legacy` branch). V1's root `.env` (Groq key) and `.venv` are local, gitignored leftovers that can be deleted.
- The root `README.md` was rewritten for V2; `DECISIONS.md` was removed — its content is summarised in [VERSION_EVOLUTION.md](VERSION_EVOLUTION.md) and remains on `v1-legacy`.
- V1 plot-thread data contains duplicate/inconsistent entries (e.g. duplicate `T12`, `RESOLVED` threads with `resolved_ep: null`, duplicate `Detective Hale`/`Jonah Hale` characters); the migration needs a cleaning pass.
- V1 saved episodes 4, 6, 10, 11, 12 exceed the 700-word cap; decide whether to trim them or tag as known-bad fixtures for evals.
- `outputs/*.json` is tracked by exception in `.gitignore` for the V1 evidence files (`run_metrics.json`, `200_episode_arc.json`); V2 fixtures should live in `backend/tests/fixtures/` (the V1 story state is already at `backend/seed/v1_story_state.json`).
- Prompts are ported from V1 verbatim and tuned for 120b-class models; need retuning per local model.
- `pydantic-ai-slim` is pinned with a lower bound only; pin exact versions after the first green CI run.

## 4. V3 plan (multi-user, scalable)

| Capability | Plan | Priority |
|---|---|---|
| **PostgreSQL** | Replace SQLite via the existing SQLAlchemy layer; Alembic migrations carry over | P1 |
| **Auth** | Email/OAuth login, per-user story ownership, API tokens | P1 |
| **Redis** | Cache, rate limiting, pub/sub for live generation progress (SSE/WebSocket) | P1 |
| **Celery or ARQ** | Move generation out of the API process; durable jobs, retries, cancellation. Leaning ARQ (asyncio-native, Redis already present, matches PydanticAI async) | P1 |
| **pgvector** | Embed episodes/bible entries for semantic recall, beyond the rolling summary | P2 |
| **MCP (client)** | Let agents call external tools (research, name generators, style references) via MCP | P2 |
| **Locust** | Load tests for API and job queue; establish throughput/latency SLOs | P2 |
| **Cloud deploy** | Containerised deploy (single-region, managed Postgres/Redis), IaC, secrets management, hosted-model option for users without GPUs | P2 |

## 5. V4 plan (ecosystem & quality)

| Capability | Plan | Priority |
|---|---|---|
| **A2A** | Expose planner/writer/critic as agents that can interoperate with other agent systems | P3 |
| **MCP server** | Expose story state (bible, threads, episodes) and actions (approve, add directive) as MCP tools | P3 |
| **Advanced memory** | Hierarchical summaries, entity timelines, contradiction graph over the bible | P3 |
| **Advanced evals** | LLM-as-judge with calibration against human approvals, regression dashboards, A/B model/prompt comparison using OTel data | P3 |

## 6. Alternatives considered

| Decision | Chosen | Alternatives | Why not (for now) |
|---|---|---|---|
| Orchestration | Explicit Python state machine | Keep LangGraph; Temporal; Prefect | LangGraph was used for one loop; Temporal/Prefect are heavy for a single-process V2 |
| Agent framework | PydanticAI | LangChain; raw `openai` SDK; Instructor | Typed outputs + validation retries fit the existing Pydantic models; raw SDK means rebuilding that |
| Local inference | Ollama | llama.cpp server; vLLM; LM Studio | Simplest install and OpenAI-compatible API; vLLM is a candidate for V3 hosted throughput |
| DB | SQLite WAL | Postgres from day one | Zero-setup for V2; SQLAlchemy keeps the Postgres move cheap |
| Queue | In-process (V2) → ARQ (V3) | Celery, RQ, Dramatiq | See V3 table |
| Frontend | React | HTMX/Jinja; Streamlit | The review/diff/DIRTY-queue UI is interactive enough to justify an SPA |
| Tracing | OpenTelemetry + Jaeger | Langfuse; LangSmith | Vendor-neutral, self-hosted; Langfuse can ingest OTel later if LLM-specific views are needed |
| Hosted LLMs | Ollama only | Groq, OpenAI | V1's Groq TPD cap was the failure mode; keep as optional provider later |

## 7. Dependencies

- **Runtime:** Python 3.11+, Ollama with the configured models pulled, Docker (for Jaeger/Compose).
- **Python:** FastAPI, Uvicorn, Pydantic v2, pydantic-settings, PydanticAI (`pydantic-ai-slim[openai]`), SQLAlchemy 2, Alembic, OpenTelemetry API/SDK/OTLP-HTTP exporter + FastAPI/SQLAlchemy instrumentation, pytest, pytest-asyncio (see [backend/requirements.txt](../backend/requirements.txt)).
- **Frontend (planned):** React + a bundler (Vite), typed API client generated from FastAPI's OpenAPI schema.
- **V3 additions:** PostgreSQL + `psycopg`, Redis, ARQ, `pgvector`, Locust, an auth library.
- **Risks:** PydanticAI API churn (pin + isolate in `agents/`); Ollama model availability/licences; hardware requirements for 7B/3B models (16 GB RAM baseline).

## 8. Priorities & suggested order

1. **P0 — foundation:** schemas + DB models + V1 migration; state machine; guard; directive expiry; Pytest + evals on the V1 fixture.
2. **P0 — agents:** port prompts to PydanticAI agents on Ollama; measure the first V2 run against V1's baseline (critic failure rate, words/episode, latency).
3. **P0 — API:** gates, directives, DIRTY queue, reconcile-from-N.
4. **P1 — observability & UI:** OTel/Jaeger, React UI.
5. **P1 — packaging:** Docker Compose, CI, V1 legacy cleanup, docs rewrite.
6. **V3 / V4** as above, gated on V2 measurements: don't start V3 until V2 shows the guard + local models actually reduce critic failures versus 7/15.
