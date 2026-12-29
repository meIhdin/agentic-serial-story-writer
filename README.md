# Agentic Serial Story Writer — V2

Plans and writes a 200-episode serial from a one-line premise with human approval gates, using **local models only** (Ollama). V2 is a modular monolith: PydanticAI agents, an explicit Python state machine, SQLite (WAL) + SQLAlchemy + Alembic.

- Why V2 exists and what V1 measured: [docs/VERSION_EVOLUTION.md](docs/VERSION_EVOLUTION.md)
- What's next: [docs/ROADMAP_NEXT.md](docs/ROADMAP_NEXT.md)
- The V1 implementation (LangGraph + Groq CLI) lives on the `v1-legacy` branch.
- System architecture & diagrams (V1 -> V2 -> V3/V4): [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Deterministic evaluation report: [docs/EVAL_REPORT.md](docs/EVAL_REPORT.md)

## Quick start

```bash
ollama pull qwen2.5:7b && ollama pull qwen2.5:3b   # 16 GB RAM friendly defaults
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env                          # optional; defaults work
alembic upgrade head                                # create/upgrade the SQLite schema
python -m app.db.migrate_v1_json                    # optional: import the V1 15-episode story (idempotent)
python -m pytest -q                                 # fast, no LLM calls
uvicorn app.main:app --reload                       # GET /health
```

Run Ollama with a context window above `MAX_CONTEXT_TOKENS` (3500), e.g. `OLLAMA_CONTEXT_LENGTH=8192 ollama serve`.

## Layout

```
backend/app/
  agents/         provider.py (Ollama), memory.py (5-tier context + token budget),
                  planner.py, writer.py, critic.py, reconciler.py, registry.py
  evals/          guards.py  — deterministic pre-critic checks (word count, dead characters, repetition)
  orchestrator/   state_machine.py, engine.py (persisted, resumable steps), retry.py (backoff + jitter)
  services/       workflow_service.py (approve/reject/edit/retro-edit), reconciliation.py, context.py
  db/             models.py, repositories/, session.py (WAL + FKs), migrate_v1_json.py
  schemas/        enums.py, domain.py, api.py, agents.py
backend/alembic/  migrations        backend/seed/  V1 story state used for import
backend/tests/    mocked pytest suite (zero live LLM calls)
```

## How an episode flows

`CREATED → GENERATING → CRITIQUING → (REGENERATING)* → AWAITING_APPROVAL → APPROVED → RECONCILING → COMPLETED` (any non-terminal state → `FAILED`).
Drafts are stored apart from approved canon; only human approval and reconciliation write canon, so a failed run never corrupts the story. Every step commits its state, so a restart resumes where it stopped.
