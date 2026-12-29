
# System Architecture & Design Decisions

Visual architecture across **V1 (CLI Demo)**, **V2 (Shipped Local-First Platform)**, and **V3/V4 (Planned Scale-Out)**.

## 1. V1 Architecture (Legacy — `v1-legacy` / `v1.0.0`)

```mermaid
flowchart LR
    U["User (Rich CLI)"] --> M["main.py (HITL Gates 1 & 2)"]
    M --> P["Planner / Reconciler (One-Shot Groq Calls)"]
    M --> LG["LangGraph StateGraph (Writer -> Critic -> 1 Retry)"]
    P --> G["Groq Cloud API (200k TPD Free Cap)"]
    LG --> G
    M <--> J["Local JSON (outputs/story_state.json)"]
```

**Why V1 needed an upgrade:** CLI-only, single local JSON file (no concurrency or transactions), Groq free-tier daily cap (~9-10 days for 200 episodes), non-expiring directives, and no test, eval, or tracing pipeline.

## 2. V2 System Architecture (Current — `main` / `v2.0.0`)

```mermaid
flowchart TD
    U["User Browser"] --> FE["React + TypeScript + Vite (Nginx / Tailwind v4)"]
    FE -->|"REST JSON + Idempotency Keys"| API["FastAPI Backend (Thin Routes + Error Mapping)"]
    API --> SVC["Application Service Layer (Approve, Reject, Retro-Edit, Export)"]
    SVC --> ORC["Custom Python State Machine (Explicit Legal Transitions + Backoff)"]
    ORC --> GRD["Deterministic Pre-Critic Guard (Word Count, Dead Chars, Repetition)"]
    ORC --> AGT["PydanticAI Typed Agents (Planner, Writer, Critic, Reconciler)"]
    AGT --> OLL["Local Ollama Runtime (qwen2.5:7b & qwen2.5:3b)"]
    SVC <--> REPO["Repository Layer (Optimistic Locking + Transactions)"]
    REPO <--> DB["SQLite WAL Mode + Alembic Migrations (10 Normalized Tables)"]
    API -.->|"OpenTelemetry OTLP/HTTP"| JAE["Jaeger Distributed Tracing UI"]
    ORC -.->|"Workflow & Agent Spans"| JAE
```

## 3. V2 Explicit Episode State Machine

Every transition is validated against `WORKFLOW_TRANSITIONS` and persisted transactionally before the next step, enabling crash recovery after any restart. Drafts live in `episode_drafts` and never mutate approved canon until human approval and reconciliation.

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> PLANNING
    PLANNING --> AWAITING_APPROVAL
    CREATED --> GENERATING
    GENERATING --> CRITIQUING
    CRITIQUING --> REGENERATING : "Guard/Critic failed (retries < max)"
    REGENERATING --> CRITIQUING
    CRITIQUING --> AWAITING_APPROVAL : "Passed or retry budget exhausted"
    AWAITING_APPROVAL --> APPROVED : "Human Approve"
    AWAITING_APPROVAL --> REJECTED : "Human Reject + Directive"
    REJECTED --> REGENERATING
    APPROVED --> RECONCILING
    RECONCILING --> COMPLETED
    COMPLETED --> [*]
    PLANNING --> FAILED
    GENERATING --> FAILED
    CRITIQUING --> FAILED
    RECONCILING --> FAILED
```

## 4. V2 Database Entity-Relationship Model

```mermaid
erDiagram
    STORIES ||--o{ ARC_BEATS : "200 beats"
    STORIES ||--o{ EPISODES : "approved canon"
    STORIES ||--o{ EPISODE_DRAFTS : "isolated drafts"
    STORIES ||--o{ CHARACTERS : "story bible"
    STORIES ||--o{ PLOT_THREADS : "open/resolved"
    STORIES ||--o{ DIRECTIVES : "active/fulfilled/expired"
    STORIES ||--o{ WORKFLOW_EXECUTIONS : "resumable runs"
    WORKFLOW_EXECUTIONS ||--o{ EPISODE_DRAFTS : "attempts"
    WORKFLOW_EXECUTIONS ||--o{ EVALUATION_RESULTS : "guard + critic"
    WORKFLOW_EXECUTIONS ||--o{ APPROVAL_HISTORY : "human decisions"
    STORIES ||--o{ AUDIT_EVENTS : "audit trail"
```

## 5. Planned V3 / V4 Target Architecture (See `ROADMAP_NEXT.md`)

```mermaid
flowchart TD
    FE["React SaaS Web App"] --> API["FastAPI + Auth / RBAC"]
    API <--> REDIS["Redis (Cache + Rate Limits + ARQ/Celery Queue)"]
    REDIS --> WRK["Async Workers / Durable Execution (Temporal or DBOS)"]
    WRK --> AGT["Multi-Agent Layer (PydanticAI + MCP Server + A2A)"]
    WRK <--> PG["PostgreSQL + pgvector (Relational + Semantic Memory)"]
    API -.-> OBS["OpenTelemetry + Jaeger + Prometheus/Grafana"]
```

## 6. Key Architecture Decision Records (ADRs)

| Decision                  | Choice in V2                                                 | Rationale                                                                                                                                                                                                       |
| ------------------------- | ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Orchestration**   | PydanticAI + Custom Python State Machine (dropped LangGraph) | Workflow is deterministic (`Plan -> Write -> Guard -> Critic -> HITL -> Reconcile`). Explicit Python gives full control over transitions, retries, and crash recovery without framework abstraction overhead. |
| **Persistence**     | SQLite (WAL) + SQLAlchemy + Alembic + Repositories           | Zero-cost local transactional persistence with optimistic locking (`version`), `idempotency_key` constraints, and CHECK-constraint enums for a drop-in V3 PostgreSQL migration.                             |
| **Draft Isolation** | Separate `episode_drafts` table                            | Failed or rejected generations can never corrupt approved canon or Story Bible state.                                                                                                                           |
| **Local Inference** | Ollama (`qwen2.5:7b` / `qwen2.5:3b`)                     | 100% free, zero paid API dependency, eliminates V1's Groq 200k TPD cap, behind a swappable provider abstraction.                                                                                                |
| **Quality Control** | Deterministic Pre-Critic Guard + LLM Critic + Eval Runner    | Pure Python deterministically catches word-count drift, dead-character presence, and Episode `N-1` repetition before spending LLM cycles.                                                                     |
