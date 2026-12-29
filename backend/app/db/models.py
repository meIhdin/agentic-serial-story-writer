"""SQLAlchemy 2.0 ORM models. Mutable tables carry `version` (optimistic
locking via `version_id_col`); tables that guard against duplicate work carry
a per-story unique `idempotency_key`."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.schemas.enums import (
    ApprovalDecision,
    CharacterStatus,
    DirectiveStatus,
    EpisodeStatus,
    EvaluatorKind,
    ThreadStatus,
    WorkflowKind,
    WorkflowState,
)

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class UTCDateTime(TypeDecorator[datetime]):
    """SQLite drops tzinfo; always hand back timezone-aware UTC values."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc) if value is not None else None

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


def enum_col(enum_cls: type[StrEnum]) -> Enum:
    """Portable string enum with a CHECK constraint (no native PG enum, so the
    Postgres move needs no type migrations)."""
    return Enum(
        enum_cls,
        name=enum_cls.__name__.lower(),
        native_enum=False,
        create_constraint=True,
        length=24,
        validate_strings=True,
        values_callable=lambda e: [m.value for m in e],
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class _Timestamps:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=_now, onupdate=_now, nullable=False
    )


class StoryRow(_Timestamps, Base):
    __tablename__ = "stories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    premise: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(String(200))
    arc_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    current_ep_index: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    rolling_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class ArcBeatRow(Base):
    __tablename__ = "arc_beats"
    __table_args__ = (UniqueConstraint("story_id", "episode_num"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_num: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    core_conflict: Mapped[str] = mapped_column(Text, nullable=False)
    cliffhanger_hook: Mapped[str] = mapped_column(Text, nullable=False)
    act: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class EpisodeRow(_Timestamps, Base):
    __tablename__ = "episodes"
    __table_args__ = (
        UniqueConstraint("story_id", "episode_num"),
        UniqueConstraint("story_id", "idempotency_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_num: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    cliffhanger: Mapped[str] = mapped_column(Text, default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    human_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[EpisodeStatus] = mapped_column(
        enum_col(EpisodeStatus), default=EpisodeStatus.DRAFT, nullable=False
    )
    # Key of the most recent write; replaying it is a no-op.
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class CharacterRow(Base):
    __tablename__ = "characters"
    __table_args__ = (UniqueConstraint("story_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[CharacterStatus] = mapped_column(
        enum_col(CharacterStatus), default=CharacterStatus.ALIVE, nullable=False
    )
    last_known_location: Mapped[str] = mapped_column(String(300), default="unknown", nullable=False)
    known_secrets: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    relationships: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class PlotThreadRow(Base):
    __tablename__ = "plot_threads"
    __table_args__ = (UniqueConstraint("story_id", "key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ThreadStatus] = mapped_column(
        enum_col(ThreadStatus), default=ThreadStatus.OPEN, nullable=False
    )
    introduced_ep: Mapped[int] = mapped_column(Integer, nullable=False)
    resolved_ep: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class DirectiveRow(_Timestamps, Base):
    __tablename__ = "directives"
    __table_args__ = (UniqueConstraint("story_id", "idempotency_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    issued_at_ep: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[DirectiveStatus] = mapped_column(
        enum_col(DirectiveStatus), default=DirectiveStatus.ACTIVE, nullable=False
    )
    fulfilled_at_ep: Mapped[int | None] = mapped_column(Integer)
    expires_after_ep: Mapped[int | None] = mapped_column(Integer)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class WorkflowExecutionRow(_Timestamps, Base):
    __tablename__ = "workflow_executions"
    __table_args__ = (
        UniqueConstraint("story_id", "idempotency_key"),
        Index("ix_workflow_executions_story_id_episode_num", "story_id", "episode_num"),
        # At most one in-flight episode workflow per episode.
        Index(
            "uq_workflow_active_episode",
            "story_id",
            "episode_num",
            unique=True,
            sqlite_where=text("kind = 'EPISODE' AND state NOT IN ('COMPLETED', 'FAILED')"),
            postgresql_where=text("kind = 'EPISODE' AND state NOT IN ('COMPLETED', 'FAILED')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[WorkflowKind] = mapped_column(enum_col(WorkflowKind), nullable=False)
    episode_num: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[WorkflowState] = mapped_column(
        enum_col(WorkflowState), default=WorkflowState.CREATED, nullable=False
    )
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}


class ApprovalHistoryRow(Base):
    __tablename__ = "approval_history"
    __table_args__ = (UniqueConstraint("story_id", "idempotency_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), index=True
    )
    # Kept separately from episode_id: a rejected draft has no canon episode row.
    episode_num: Mapped[int | None] = mapped_column(Integer)
    workflow_id: Mapped[str | None] = mapped_column(
        ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    decision: Mapped[ApprovalDecision] = mapped_column(enum_col(ApprovalDecision), nullable=False)
    feedback: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(100), default="human", nullable=False)
    episode_version: Mapped[int | None] = mapped_column(Integer)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)


class EpisodeDraftRow(Base):
    """Every generated/edited attempt. Drafts live here, never in `episodes`,
    until a human approves one — failed or rejected drafts cannot touch canon."""

    __tablename__ = "episode_drafts"
    __table_args__ = (UniqueConstraint("workflow_id", "attempt"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workflow_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_num: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    cliffhanger: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="LLM", nullable=False)  # LLM | HUMAN
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)


class EvaluationResultRow(Base):
    __tablename__ = "evaluation_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_num: Mapped[int] = mapped_column(Integer, nullable=False)
    episode_id: Mapped[int | None] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), index=True
    )
    draft_id: Mapped[int | None] = mapped_column(
        ForeignKey("episode_drafts.id", ondelete="CASCADE"), index=True
    )
    workflow_id: Mapped[str | None] = mapped_column(
        ForeignKey("workflow_executions.id", ondelete="SET NULL")
    )
    evaluator: Mapped[EvaluatorKind] = mapped_column(enum_col(EvaluatorKind), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    word_count: Mapped[int | None] = mapped_column(Integer)
    score: Mapped[float | None] = mapped_column(Float)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)


class AuditEventRow(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_entity", "entity_type", "entity_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[str | None] = mapped_column(
        ForeignKey("stories.id", ondelete="CASCADE"), index=True
    )
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), default="system", nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, nullable=False)
