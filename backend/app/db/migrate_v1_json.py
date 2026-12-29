"""One-shot, idempotent import of V1's story state (`backend/seed/v1_story_state.json`) into SQLite.

    cd backend && alembic upgrade head && python -m app.db.migrate_v1_json

The story id is derived from the premise (uuid5), every child row is written
through a repository using natural keys / idempotency keys, and the whole
import is one transaction. Re-running changes nothing. After committing, row
counts and episode content hashes are re-checked with raw SQL against the source.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, inspect, text

from app.db.repositories import (
    ApprovalRepository,
    ArcBeatRepository,
    AuditRepository,
    CharacterRepository,
    DirectiveRepository,
    EpisodeRepository,
    PlotThreadRepository,
    StoryRepository,
)
from app.db.session import make_engine, make_session_factory, session_scope
from app.schemas.domain import (
    ApprovalCreate,
    ArcBeatCreate,
    AuditEventCreate,
    CharacterCreate,
    DirectiveCreate,
    EpisodeCreate,
    PlotThreadCreate,
    StoryCreate,
)
from app.schemas.enums import ApprovalDecision, DirectiveStatus, EpisodeStatus

DEFAULT_SOURCE = Path(__file__).resolve().parents[2] / "seed" / "v1_story_state.json"
IMPORT_ACTOR = "v1-import"
_NAMESPACE = uuid.UUID("6f0f3b52-5a0e-4d2e-9d3e-3c0a5d8f2b11")

TABLES = (
    "stories",
    "arc_beats",
    "episodes",
    "characters",
    "plot_threads",
    "directives",
    "approval_history",
    "audit_events",
)


def story_id_for(premise: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"v1:{premise}"))


def expected_counts(state: dict[str, Any]) -> dict[str, int]:
    approved = sum(1 for e in state["completed_episodes"] if e.get("status", "APPROVED") == "APPROVED")
    return {
        "stories": 1,
        "arc_beats": len(state["arc_plan"]),
        "episodes": len(state["completed_episodes"]),
        "characters": len(state["story_bible"]["characters"]),
        "plot_threads": len(state["plot_threads"]),
        "directives": len(state["active_directives"]),
        "approval_history": approved + (1 if state.get("arc_approved") else 0),
        "audit_events": 1,
    }


def _directive_status(d: dict[str, Any]) -> DirectiveStatus:
    # V1 only had an `active` flag; an inactive one was cleared by the human.
    return DirectiveStatus.ACTIVE if d.get("active", True) else DirectiveStatus.EXPIRED


def import_state(engine: Engine, state: dict[str, Any], source_digest: str) -> tuple[str, dict[str, int]]:
    """Write the V1 state. Returns (story_id, rows newly written per table)."""
    story_id = story_id_for(state["premise"])
    written = dict.fromkeys(TABLES, 0)

    with session_scope(make_session_factory(engine)) as session:
        stories = StoryRepository(session)
        if stories.find(story_id) is None:
            stories.create(
                StoryCreate(
                    id=story_id,
                    premise=state["premise"],
                    arc_approved=state["arc_approved"],
                    current_ep_index=state["current_ep_index"],
                    rolling_summary=state["rolling_summary"],
                )
            )
            written["stories"] += 1

        beats_repo = ArcBeatRepository(session)
        before = len(beats_repo.list(story_id))
        beats_repo.replace_all(story_id, [ArcBeatCreate(**b) for b in state["arc_plan"]])
        written["arc_beats"] += max(0, len(state["arc_plan"]) - before)

        characters = CharacterRepository(session)
        known = {c.name for c in characters.list(story_id)}
        for raw in state["story_bible"]["characters"].values():
            characters.upsert(story_id, CharacterCreate(**raw))
            written["characters"] += raw["name"] not in known

        threads = PlotThreadRepository(session)
        known_keys = {t.key for t in threads.list(story_id)}
        for raw in state["plot_threads"]:
            threads.upsert(
                story_id,
                PlotThreadCreate(
                    key=raw["id"],
                    description=raw["description"],
                    status=raw["status"],
                    introduced_ep=raw["introduced_ep"],
                    resolved_ep=raw["resolved_ep"],
                ),
            )
            written["plot_threads"] += raw["id"] not in known_keys

        directives = DirectiveRepository(session)
        for raw in state["active_directives"]:
            _, created = directives.create(
                story_id,
                DirectiveCreate(
                    id=raw["id"],
                    text=raw["text"],
                    issued_at_ep=raw["issued_at_ep"],
                    status=_directive_status(raw),
                    idempotency_key=f"v1-import:directive:{raw['id']}",
                ),
            )
            written["directives"] += created

        episodes = EpisodeRepository(session)
        approvals = ApprovalRepository(session)
        for raw in state["completed_episodes"]:
            status = EpisodeStatus(raw.get("status", "APPROVED"))
            _, applied = episodes.save_draft(
                story_id,
                EpisodeCreate(
                    episode_num=raw["episode_num"],
                    title=raw["title"],
                    content=raw["content"],
                    word_count=raw["word_count"],
                    cliffhanger=raw.get("cliffhanger", ""),
                    summary=raw.get("summary", ""),
                    human_notes=raw.get("human_notes", ""),
                    status=status,
                    created_at=raw.get("created_at"),
                ),
                idempotency_key=f"v1-import:episode:{raw['episode_num']}",
            )
            written["episodes"] += applied
            if status == EpisodeStatus.APPROVED:
                _, created = approvals.record(
                    story_id,
                    ApprovalCreate(
                        episode_num=raw["episode_num"],
                        decision=ApprovalDecision.APPROVED,
                        actor=IMPORT_ACTOR,
                        feedback="Imported from V1 (status APPROVED)",
                        idempotency_key=f"v1-import:approval:episode:{raw['episode_num']}",
                    ),
                )
                written["approval_history"] += created

        if state["arc_approved"]:
            _, created = approvals.record(
                story_id,
                ApprovalCreate(
                    episode_num=None,
                    decision=ApprovalDecision.APPROVED,
                    actor=IMPORT_ACTOR,
                    feedback="Imported from V1 (arc_approved=true)",
                    idempotency_key="v1-import:approval:arc",
                ),
            )
            written["approval_history"] += created

        audit = AuditRepository(session)
        if not audit.list(story_id=story_id, event_type="V1_IMPORT"):
            audit.record(
                AuditEventCreate(
                    story_id=story_id,
                    entity_type="story",
                    entity_id=story_id,
                    event_type="V1_IMPORT",
                    actor=IMPORT_ACTOR,
                    payload={"source_sha256": source_digest, "expected": expected_counts(state)},
                )
            )
            written["audit_events"] += 1

    return story_id, written


def verify(engine: Engine, state: dict[str, Any], story_id: str) -> list[str]:
    """Independent check with raw SQL; returns a list of problems (empty = verified)."""
    problems: list[str] = []
    with engine.connect() as conn:
        for table, want in expected_counts(state).items():
            col = "id" if table == "stories" else "story_id"
            got = conn.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {col} = :s"), {"s": story_id}).scalar_one()
            flag = "OK" if got == want else "MISMATCH"
            print(f"  {table:<17} db={got:<4} source={want:<4} {flag}")
            if got != want:
                problems.append(f"{table}: db={got} source={want}")

        rows = conn.execute(
            text("SELECT episode_num, content FROM episodes WHERE story_id = :s"), {"s": story_id}
        ).all()
        db_hashes = {n: hashlib.sha256(c.encode()).hexdigest() for n, c in rows}
        for ep in state["completed_episodes"]:
            if db_hashes.get(ep["episode_num"]) != hashlib.sha256(ep["content"].encode()).hexdigest():
                problems.append(f"episode {ep['episode_num']} content differs from source")

        summary = conn.execute(
            text("SELECT rolling_summary FROM stories WHERE id = :s"), {"s": story_id}
        ).scalar_one()
        if summary != state["rolling_summary"]:
            problems.append("rolling_summary differs from source")

        for check, sql in (
            ("foreign_key_check", "PRAGMA foreign_key_check"),
            ("integrity_check", "PRAGMA integrity_check"),
        ):
            result = conn.execute(text(sql)).all()
            bad = result if check == "foreign_key_check" else [r for r in result if r[0] != "ok"]
            if bad:
                problems.append(f"{check} failed: {bad[:3]}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import V1 story_state.json into SQLite (idempotent).")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--database-url", default=None, help="defaults to DATABASE_URL")
    args = parser.parse_args(argv)

    raw = args.source.read_bytes()
    state = json.loads(raw)
    engine = make_engine(args.database_url)

    if "stories" not in inspect(engine).get_table_names():
        print("Schema missing: run `alembic upgrade head` first.", file=sys.stderr)
        return 2

    story_id, written = import_state(engine, state, hashlib.sha256(raw).hexdigest())
    print(f"Source: {args.source}")
    print(f"Story id: {story_id}")
    print("Rows written this run: " + ", ".join(f"{t}={n}" for t, n in written.items()))
    print("Verification (raw SQL vs source):")
    problems = verify(engine, state, story_id)
    if problems:
        print("FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    print("All counts and content hashes verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
