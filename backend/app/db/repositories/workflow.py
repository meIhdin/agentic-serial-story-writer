from __future__ import annotations

from sqlalchemy import select

from app.db.models import (
    ApprovalHistoryRow,
    AuditEventRow,
    EpisodeRow,
    EvaluationResultRow,
    WorkflowExecutionRow,
)
from app.db.repositories.base import BaseRepository, InvalidTransitionError, NotFoundError
from app.schemas.domain import (
    ApprovalCreate,
    ApprovalHistory,
    AuditEvent,
    AuditEventCreate,
    EvaluationCreate,
    EvaluationResult,
    WorkflowExecution,
    WorkflowExecutionCreate,
)
from app.schemas.enums import WorkflowState, can_transition_workflow


def _episode_row(repo: BaseRepository, story_id: str, episode_num: int) -> EpisodeRow:
    row = repo.session.scalar(
        select(EpisodeRow).where(
            EpisodeRow.story_id == story_id, EpisodeRow.episode_num == episode_num
        )
    )
    if row is None:
        raise NotFoundError(f"episode {episode_num} not found for story {story_id}")
    return row


class WorkflowRepository(BaseRepository):
    def _by_key(self, story_id: str, key: str | None) -> WorkflowExecutionRow | None:
        if not key:
            return None
        return self.session.scalar(
            select(WorkflowExecutionRow).where(
                WorkflowExecutionRow.story_id == story_id,
                WorkflowExecutionRow.idempotency_key == key,
            )
        )

    def create(self, story_id: str, data: WorkflowExecutionCreate) -> tuple[WorkflowExecution, bool]:
        """Returns (workflow, created). The same idempotency_key yields the
        original execution, so a retried request never starts a second generation."""
        existing = self._by_key(story_id, data.idempotency_key)
        if existing is not None:
            return WorkflowExecution.model_validate(existing), False
        row, created = self._insert_idempotent(
            WorkflowExecutionRow(story_id=story_id, **data.model_dump()),
            lambda: self._by_key(story_id, data.idempotency_key),
        )
        return WorkflowExecution.model_validate(row), created

    def get(self, workflow_id: str) -> WorkflowExecution:
        row = self.session.get(WorkflowExecutionRow, workflow_id)
        if row is None:
            raise NotFoundError(f"workflow {workflow_id} not found")
        return WorkflowExecution.model_validate(row)

    def list(
        self,
        story_id: str,
        episode_num: int | None = None,
        state: WorkflowState | None = None,
    ) -> list[WorkflowExecution]:
        stmt = select(WorkflowExecutionRow).where(WorkflowExecutionRow.story_id == story_id)
        if episode_num is not None:
            stmt = stmt.where(WorkflowExecutionRow.episode_num == episode_num)
        if state is not None:
            stmt = stmt.where(WorkflowExecutionRow.state == state)
        rows = self.session.scalars(stmt.order_by(WorkflowExecutionRow.created_at))
        return [WorkflowExecution.model_validate(r) for r in rows]

    def transition(
        self,
        workflow_id: str,
        new_state: WorkflowState,
        expected_version: int | None = None,
        error: str | None = None,
    ) -> WorkflowExecution:
        row = self.session.get(WorkflowExecutionRow, workflow_id)
        if row is None:
            raise NotFoundError(f"workflow {workflow_id} not found")
        self._check_version(row, expected_version)
        if not can_transition_workflow(row.state, new_state):
            raise InvalidTransitionError(f"workflow {row.state} -> {new_state} is not allowed")
        row.state = new_state
        if new_state == WorkflowState.REGENERATING:
            row.retry_count += 1
        if new_state == WorkflowState.FAILED:
            row.last_error = error
        self._flush()
        return WorkflowExecution.model_validate(row)


class ApprovalRepository(BaseRepository):
    def _by_key(self, story_id: str, key: str | None) -> ApprovalHistoryRow | None:
        if not key:
            return None
        return self.session.scalar(
            select(ApprovalHistoryRow).where(
                ApprovalHistoryRow.story_id == story_id,
                ApprovalHistoryRow.idempotency_key == key,
            )
        )

    def record(self, story_id: str, data: ApprovalCreate) -> tuple[ApprovalHistory, bool]:
        """Append an approval decision. Returns (entry, created); a replayed
        idempotency_key returns the original entry, preventing double approvals."""
        existing = self._by_key(story_id, data.idempotency_key)
        if existing is not None:
            return ApprovalHistory.model_validate(existing), False
        episode_id = episode_version = None
        if data.episode_num is not None:
            episode = _episode_row(self, story_id, data.episode_num)
            episode_id, episode_version = episode.id, episode.version
        row, created = self._insert_idempotent(
            ApprovalHistoryRow(
                story_id=story_id,
                episode_id=episode_id,
                episode_version=episode_version,
                workflow_id=data.workflow_id,
                decision=data.decision,
                feedback=data.feedback,
                actor=data.actor,
                idempotency_key=data.idempotency_key,
            ),
            lambda: self._by_key(story_id, data.idempotency_key),
        )
        return ApprovalHistory.model_validate(row), created

    def list(self, story_id: str, episode_num: int | None = None) -> list[ApprovalHistory]:
        stmt = select(ApprovalHistoryRow).where(ApprovalHistoryRow.story_id == story_id)
        if episode_num is not None:
            stmt = stmt.where(
                ApprovalHistoryRow.episode_id == _episode_row(self, story_id, episode_num).id
            )
        rows = self.session.scalars(stmt.order_by(ApprovalHistoryRow.id))
        return [ApprovalHistory.model_validate(r) for r in rows]


class EvaluationRepository(BaseRepository):
    def add(self, story_id: str, data: EvaluationCreate) -> EvaluationResult:
        episode = _episode_row(self, story_id, data.episode_num)
        row = EvaluationResultRow(
            story_id=story_id,
            episode_id=episode.id,
            workflow_id=data.workflow_id,
            evaluator=data.evaluator,
            passed=data.passed,
            word_count=data.word_count,
            score=data.score,
            attempt=data.attempt,
            issues=[i.model_dump(mode="json") for i in data.issues],
        )
        self.session.add(row)
        self._flush()
        return EvaluationResult.model_validate(row)

    def list_for_episode(self, story_id: str, episode_num: int) -> list[EvaluationResult]:
        episode = _episode_row(self, story_id, episode_num)
        rows = self.session.scalars(
            select(EvaluationResultRow)
            .where(EvaluationResultRow.episode_id == episode.id)
            .order_by(EvaluationResultRow.id)
        )
        return [EvaluationResult.model_validate(r) for r in rows]


class AuditRepository(BaseRepository):
    def record(self, data: AuditEventCreate) -> AuditEvent:
        row = AuditEventRow(**data.model_dump())
        self.session.add(row)
        self._flush()
        return AuditEvent.model_validate(row)

    def list(
        self,
        story_id: str | None = None,
        entity_type: str | None = None,
        event_type: str | None = None,
        limit: int = 200,
    ) -> list[AuditEvent]:
        stmt = select(AuditEventRow)
        if story_id is not None:
            stmt = stmt.where(AuditEventRow.story_id == story_id)
        if entity_type is not None:
            stmt = stmt.where(AuditEventRow.entity_type == entity_type)
        if event_type is not None:
            stmt = stmt.where(AuditEventRow.event_type == event_type)
        rows = self.session.scalars(stmt.order_by(AuditEventRow.id).limit(limit))
        return [AuditEvent.model_validate(r) for r in rows]
