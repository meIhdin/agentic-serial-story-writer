from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm.exc import StaleDataError

from app.db import migrate_v1_json
from app.db.models import EpisodeRow
from app.db.repositories import (
    ApprovalRepository,
    ConcurrentModificationError,
    DirectiveRepository,
    EpisodeRepository,
    InvalidTransitionError,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import make_engine, make_session_factory, session_scope
from app.schemas import (
    ApprovalCreate,
    ArcDecisionRequest,
    DirectiveCreate,
    DirectiveStatus,
    EpisodeCreate,
    EpisodeStatus,
    PlotThreadCreate,
    StoryCreate,
    WorkflowExecutionCreate,
    WorkflowState,
)
from app.schemas.enums import ApprovalDecision, WorkflowKind

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    eng = make_engine(url)
    yield eng
    eng.dispose()


@pytest.fixture
def factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def story_id(factory):
    with session_scope(factory) as s:
        return StoryRepository(s).create(StoryCreate(premise="p")).id


def _episode(num: int = 1, status: EpisodeStatus = EpisodeStatus.DRAFT) -> EpisodeCreate:
    return EpisodeCreate(episode_num=num, title=f"Ep {num}", content="one two three", status=status)


def test_sqlite_pragmas_are_applied(engine):
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_foreign_keys_are_enforced(factory):
    with pytest.raises(Exception):
        with session_scope(factory) as s:
            EpisodeRepository(s).save_draft("missing-story", _episode())


def test_stale_version_is_rejected(factory, story_id):
    with session_scope(factory) as s:
        ep, _ = EpisodeRepository(s).save_draft(story_id, _episode())
    assert ep.version == 1

    with session_scope(factory) as s:
        EpisodeRepository(s).set_status(story_id, 1, EpisodeStatus.APPROVED, expected_version=1)

    with pytest.raises(ConcurrentModificationError):
        with session_scope(factory) as s:
            EpisodeRepository(s).set_status(story_id, 1, EpisodeStatus.DIRTY, expected_version=1)


def test_concurrent_writers_conflict_via_version_column(factory, story_id):
    with session_scope(factory) as s:
        EpisodeRepository(s).save_draft(story_id, _episode())

    s1, s2 = factory(), factory()
    try:
        r1 = s1.query(EpisodeRow).one()  # both sessions load version 1
        r2 = s2.query(EpisodeRow).one()
        r1.title = "first"
        s1.commit()
        r2.title = "second"
        with pytest.raises(StaleDataError):
            s2.commit()
    finally:
        s1.close()
        s2.close()


def test_idempotent_replays_do_not_duplicate(factory, story_id):
    with session_scope(factory) as s:
        eps = EpisodeRepository(s)
        _, first = eps.save_draft(story_id, _episode(), idempotency_key="gen-key-1")
        _, replay = eps.save_draft(story_id, _episode(), idempotency_key="gen-key-1")
        wf, created = WorkflowRepository(s).create(
            story_id, WorkflowExecutionCreate(kind=WorkflowKind.EPISODE, episode_num=1, idempotency_key="wf-key-1")
        )
        wf2, created2 = WorkflowRepository(s).create(
            story_id, WorkflowExecutionCreate(kind=WorkflowKind.EPISODE, episode_num=1, idempotency_key="wf-key-1")
        )
        approval = ApprovalCreate(episode_num=1, decision=ApprovalDecision.APPROVED, idempotency_key="ap-key-1")
        _, a1 = ApprovalRepository(s).record(story_id, approval)
        _, a2 = ApprovalRepository(s).record(story_id, approval)
    assert (first, replay) == (True, False)
    assert (created, created2, wf.id == wf2.id) == (True, False, True)
    assert (a1, a2) == (True, False)
    with factory() as s:
        assert len(ApprovalRepository(s).list(story_id)) == 1


def test_workflow_transitions_are_enforced(factory, story_id):
    with session_scope(factory) as s:
        repo = WorkflowRepository(s)
        wf, _ = repo.create(story_id, WorkflowExecutionCreate(kind=WorkflowKind.EPISODE, episode_num=1))
        for state in (
            WorkflowState.GENERATING,
            WorkflowState.CRITIQUING,
            WorkflowState.REGENERATING,
            WorkflowState.CRITIQUING,
            WorkflowState.AWAITING_APPROVAL,
            WorkflowState.APPROVED,
            WorkflowState.RECONCILING,
            WorkflowState.COMPLETED,
        ):
            wf = repo.transition(wf.id, state)
        assert wf.retry_count == 1
        with pytest.raises(InvalidTransitionError):
            repo.transition(wf.id, WorkflowState.GENERATING)


def test_directive_lifecycle_and_auto_expiry(factory, story_id):
    with session_scope(factory) as s:
        repo = DirectiveRepository(s)
        keep, _ = repo.create(story_id, DirectiveCreate(text="keep", issued_at_ep=1))
        due, _ = repo.create(story_id, DirectiveCreate(text="due", issued_at_ep=1, expires_after_ep=3))
        assert repo.expire_due(story_id, approved_ep=2) == []
        assert repo.expire_due(story_id, approved_ep=3) == [due.id]
        done = repo.transition(story_id, keep.id, DirectiveStatus.FULFILLED, at_ep=4)
        assert done.fulfilled_at_ep == 4
        with pytest.raises(InvalidTransitionError):
            repo.transition(story_id, keep.id, DirectiveStatus.ACTIVE)


def test_mark_downstream_dirty_only_touches_approved(factory, story_id):
    with session_scope(factory) as s:
        eps = EpisodeRepository(s)
        for n, st in ((1, EpisodeStatus.APPROVED), (2, EpisodeStatus.APPROVED), (3, EpisodeStatus.DRAFT)):
            eps.save_draft(story_id, _episode(n, st))
        assert eps.mark_downstream_dirty(story_id, after_episode_num=1) == [2]
        assert eps.get(story_id, 3).status == EpisodeStatus.DRAFT


def test_schema_validation_rules():
    assert _episode().word_count == 3
    with pytest.raises(ValidationError):
        PlotThreadCreate(key="T1", description="d", introduced_ep=1, resolved_ep=2)  # OPEN + resolved_ep
    with pytest.raises(ValidationError):
        ArcDecisionRequest(decision=ApprovalDecision.REJECTED)


def test_v1_import_is_idempotent_and_verified(engine):
    source = Path(migrate_v1_json.DEFAULT_SOURCE)
    raw = source.read_bytes()
    state = json.loads(raw)
    sid, first = migrate_v1_json.import_state(engine, state, "digest")
    _, second = migrate_v1_json.import_state(engine, state, "digest")
    assert first["episodes"] == len(state["completed_episodes"])
    assert not any(second.values())
    assert migrate_v1_json.verify(engine, state, sid) == []
