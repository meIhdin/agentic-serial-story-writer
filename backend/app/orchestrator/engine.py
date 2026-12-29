"""Workflow engine: drives persisted workflows through the explicit state machine.

Design rules
* **Persist after every step.** A step reads state (short transaction), does its
  slow work (LLM calls) with *no* transaction open, then writes its result and the
  next state in one transaction. A crash re-runs only the interrupted step.
* **Canon is only written by human approval and by reconciliation.** Drafts live
  in `episode_drafts`; a failed workflow therefore leaves approved canon untouched.
* **Bounded, jittered retries** for transient provider errors; a separate bounded
  rewrite budget for guard/critic failures (then escalate to the human).
* **Optimistic locking** on every transition: if another worker advanced the
  workflow first, this one stops quietly.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from typing import Any, TypeVar

from opentelemetry.trace import Status, StatusCode
from sqlalchemy.orm import Session, sessionmaker

from app.agents.critic import CriticInput
from app.agents.memory import ContextBudgetError, assemble_writer_context
from app.agents.planner import PlannerInput
from app.agents.provider import LLMProviderError
from app.agents.reconciler import ReconcilerInput
from app.agents.registry import AgentSet
from app.config import Settings, get_settings
from app.db.repositories import (
    ApprovalRepository,
    ArcBeatRepository,
    AuditRepository,
    CharacterRepository,
    ConcurrentModificationError,
    DirectiveRepository,
    DraftRepository,
    EpisodeRepository,
    EvaluationRepository,
    PlotThreadRepository,
    RepositoryError,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import session_scope
from app.evals.guards import GuardConfig, run_guard
from app.observability.tracing import current_workflow_id, get_tracer
from app.orchestrator.retry import RetryPolicy, retry_async
from app.orchestrator.state_machine import Phase, phase_of, step_for
from app.schemas.agents import CriticVerdict
from app.schemas.domain import (
    AuditEventCreate,
    EpisodeDraft,
    EpisodeDraftCreate,
    EvaluationCreate,
    EvaluationIssue,
    EvaluationResult,
    PlotThreadCreate,
    WorkflowExecution,
)
from app.schemas.enums import (
    ApprovalDecision,
    DirectiveStatus,
    EvaluatorKind,
    IssueSeverity,
    ThreadStatus,
    WorkflowState,
)
from app.services.context import load_memory_snapshot
from app.services.errors import ServiceError
from app.services.reconciliation import apply_reconciliation

log = logging.getLogger(__name__)
T = TypeVar("T")

# Failures the workflow cannot recover from by itself: mark FAILED, keep canon intact.
_HANDLED_FAILURES = (LLMProviderError, ContextBudgetError, ServiceError, RepositoryError)


class WorkflowEngine:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        agents: AgentSet,
        settings: Settings | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
        guard_config: GuardConfig | None = None,
    ) -> None:
        self._factory = session_factory
        self.agents = agents
        self.settings = settings or get_settings()
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._guard_cfg = guard_config or GuardConfig.from_settings(self.settings)
        self._policy = RetryPolicy(
            max_attempts=self.settings.llm_max_attempts,
            base_delay_s=self.settings.llm_backoff_base_s,
            max_delay_s=self.settings.llm_backoff_max_s,
        )
        self._locks: dict[str, asyncio.Lock] = {}

    # --- public API ------------------------------------------------------------------------

    async def run(self, workflow_id: str) -> WorkflowExecution:
        """Advance a workflow until it needs a human (AWAITING_APPROVAL) or is terminal.
        Safe to call again after a crash or a human decision."""
        lock = self._locks.setdefault(workflow_id, asyncio.Lock())
        tracer = get_tracer(__name__)
        token = current_workflow_id.set(workflow_id)
        run_start = time.perf_counter()
        try:
            async with lock:
                with tracer.start_as_current_span("workflow.run") as run_span:
                    run_span.set_attribute("workflow_id", workflow_id)
                    while True:
                        wf = self._read(workflow_id)
                        if phase_of(wf.state) is not Phase.RUN:
                            run_span.set_attribute("workflow.kind", wf.kind.value)
                            run_span.set_attribute("workflow.state", wf.state.value)
                            run_span.set_attribute("retry_count", wf.retry_count)
                            run_span.set_attribute(
                                "status", "error" if wf.state == WorkflowState.FAILED else "ok"
                            )
                            run_span.set_attribute(
                                "duration_ms", round((time.perf_counter() - run_start) * 1000, 2)
                            )
                            return wf
                        spec = step_for(wf.kind, wf.state)
                        if spec is None:
                            self._fail(
                                workflow_id, f"No step defined for {wf.kind.value}/{wf.state.value}"
                            )
                            continue
                        handler = getattr(self, f"_step_{spec.handler}")
                        step_start = time.perf_counter()
                        with tracer.start_as_current_span(f"workflow.step.{spec.handler}") as span:
                            span.set_attribute("workflow_id", workflow_id)
                            span.set_attribute("workflow.kind", wf.kind.value)
                            span.set_attribute("workflow.state", wf.state.value)
                            span.set_attribute("retry_count", wf.retry_count)
                            try:
                                await handler(wf)
                                span.set_attribute("status", "ok")
                            except ConcurrentModificationError as exc:
                                span.set_attribute("status", "conflict")
                                span.set_attribute("error.type", type(exc).__name__)
                                log.info(
                                    "workflow %s advanced elsewhere; stopping this driver",
                                    workflow_id,
                                )
                                return self._read(workflow_id)
                            except _HANDLED_FAILURES as exc:
                                err_type = type(exc).__name__
                                span.set_attribute("status", "error")
                                span.set_attribute("error.type", err_type)
                                span.set_status(Status(StatusCode.ERROR, err_type))
                                log.warning(
                                    "workflow %s failed in %s: %s",
                                    workflow_id,
                                    wf.state.value,
                                    exc,
                                )
                                self._fail(workflow_id, str(exc))
                            except Exception as exc:  # a bug: still isolate it, then surface it
                                err_type = type(exc).__name__
                                span.set_attribute("status", "error")
                                span.set_attribute("error.type", err_type)
                                span.set_status(Status(StatusCode.ERROR, err_type))
                                self._fail(workflow_id, f"Unexpected error: {exc!r}")
                                raise
                            finally:
                                span.set_attribute(
                                    "duration_ms",
                                    round((time.perf_counter() - step_start) * 1000, 2),
                                )
        finally:
            current_workflow_id.reset(token)

    async def resume_incomplete(self) -> list[WorkflowExecution]:
        """Crash recovery: re-drive every workflow that was mid-flight (not waiting on a human)."""
        runnable = frozenset(s for s in WorkflowState if phase_of(s) is Phase.RUN)
        with self._scope() as s:
            pending = WorkflowRepository(s).list_in_states(runnable)
        return [await self.run(wf.id) for wf in pending]

    # --- plumbing ---------------------------------------------------------------------------

    @contextmanager
    def _scope(self):
        with session_scope(self._factory) as s:
            yield s

    def _read(self, workflow_id: str) -> WorkflowExecution:
        with self._scope() as s:
            return WorkflowRepository(s).get(workflow_id)

    async def _llm(self, call: Callable[[], Awaitable[T]]) -> T:
        return await retry_async(
            call,
            self._policy,
            sleep=self._sleep,
            rng=self._rng,
            on_retry=lambda n, exc, delay: log.warning("LLM attempt %d failed (%s); retrying in %.1fs", n, exc, delay),
        )

    def _fail(self, workflow_id: str, message: str) -> None:
        try:
            with self._scope() as s:
                repo = WorkflowRepository(s)
                wf = repo.get(workflow_id)
                if phase_of(wf.state) is Phase.TERMINAL:
                    return
                repo.transition(workflow_id, WorkflowState.FAILED, error=message[:2000])
                AuditRepository(s).record(
                    AuditEventCreate(
                        story_id=wf.story_id, entity_type="workflow", entity_id=wf.id,
                        event_type="WORKFLOW_FAILED", payload={"state": wf.state.value, "error": message[:500]},
                    )
                )
        except ConcurrentModificationError:
            log.info("workflow %s changed while being marked failed", workflow_id)

    def _move(self, wf: WorkflowExecution, new_state: WorkflowState) -> None:
        with self._scope() as s:
            WorkflowRepository(s).transition(wf.id, new_state, expected_version=wf.version)

    # --- episode steps -------------------------------------------------------------------------

    async def _step_start_episode(self, wf: WorkflowExecution) -> None:
        self._move(wf, WorkflowState.GENERATING)

    async def _step_generate(self, wf: WorkflowExecution) -> None:
        assert wf.episode_num is not None
        with self._scope() as s:
            snapshot = load_memory_snapshot(s, wf.story_id, wf.episode_num)
        ctx = assemble_writer_context(snapshot, settings=self.settings)
        out = await self._llm(lambda: self.agents.writer.write(ctx, wf.episode_num))
        with self._scope() as s:
            DraftRepository(s).add(
                wf.story_id,
                EpisodeDraftCreate(
                    workflow_id=wf.id, episode_num=wf.episode_num, title=snapshot.beat.title,
                    content=out.content, cliffhanger=out.cliffhanger,
                ),
            )
            WorkflowRepository(s).transition(wf.id, WorkflowState.CRITIQUING, expected_version=wf.version)

    async def _step_critique(self, wf: WorkflowExecution) -> None:
        assert wf.episode_num is not None
        with self._scope() as s:
            draft = DraftRepository(s).latest(wf.id)
            if draft is None:
                raise ServiceError(f"workflow {wf.id} reached CRITIQUING without a draft")
            snapshot = load_memory_snapshot(s, wf.story_id, wf.episode_num)
            evaluations = EvaluationRepository(s).list_for_draft(draft.id)
        by_kind = {e.evaluator: e for e in evaluations}

        # 1) deterministic guard (stored once per draft, so re-running after a crash is a no-op)
        guard_eval = by_kind.get(EvaluatorKind.GUARD)
        if guard_eval is None:
            result = run_guard(draft.content, snapshot.previous_episode_text, snapshot.characters, self._guard_cfg)
            with self._scope() as s:
                guard_eval = EvaluationRepository(s).add(
                    wf.story_id,
                    EvaluationCreate(
                        episode_num=wf.episode_num, evaluator=EvaluatorKind.GUARD, passed=result.passed,
                        word_count=result.word_count, attempt=draft.attempt, issues=result.issues,
                        workflow_id=wf.id, draft_id=draft.id,
                    ),
                )

        # 2) LLM critic only if the guard passed (guard failures go straight back to the writer)
        passed = guard_eval.passed
        critic_eval_to_store: EvaluationCreate | None = None
        if passed:
            critic_eval = by_kind.get(EvaluatorKind.CRITIC)
            if critic_eval is not None:
                passed = critic_eval.passed
            else:
                verdict = await self._llm(
                    lambda: self.agents.critic.review(
                        CriticInput(
                            draft=draft.content, beat=snapshot.beat, characters=snapshot.characters,
                            open_threads=snapshot.open_threads,
                            previous_episode_text=snapshot.previous_episode_text,
                        )
                    )
                )
                passed = verdict.passed
                critic_eval_to_store = EvaluationCreate(
                    episode_num=wf.episode_num, evaluator=EvaluatorKind.CRITIC, passed=verdict.passed,
                    attempt=draft.attempt, issues=_verdict_issues(verdict), workflow_id=wf.id, draft_id=draft.id,
                )

        # 3) route: pass -> human; fail -> bounded rewrite, else escalate to the human with the evidence
        target = (
            WorkflowState.AWAITING_APPROVAL
            if passed or wf.retry_count >= wf.max_retries
            else WorkflowState.REGENERATING
        )
        with self._scope() as s:
            if critic_eval_to_store is not None:
                EvaluationRepository(s).add(wf.story_id, critic_eval_to_store)
            WorkflowRepository(s).transition(wf.id, target, expected_version=wf.version)

    async def _step_regenerate(self, wf: WorkflowExecution) -> None:
        assert wf.episode_num is not None
        with self._scope() as s:
            draft = DraftRepository(s).latest(wf.id)
            if draft is None:
                raise ServiceError(f"workflow {wf.id} reached REGENERATING without a draft")
            snapshot = load_memory_snapshot(s, wf.story_id, wf.episode_num)
            feedback = _rewrite_feedback(
                draft,
                EvaluationRepository(s).list_for_draft(draft.id),
                ApprovalRepository(s).list_for_workflow(wf.id),
            )
        ctx = assemble_writer_context(snapshot, settings=self.settings)
        out = await self._llm(lambda: self.agents.writer.rewrite(ctx, wf.episode_num, draft.content, feedback))
        with self._scope() as s:
            DraftRepository(s).add(
                wf.story_id,
                EpisodeDraftCreate(
                    workflow_id=wf.id, episode_num=wf.episode_num, title=draft.title,
                    content=out.content, cliffhanger=out.cliffhanger,
                ),
            )
            WorkflowRepository(s).transition(wf.id, WorkflowState.CRITIQUING, expected_version=wf.version)

    async def _step_after_rejection(self, wf: WorkflowExecution) -> None:
        """Human rejected the draft: regenerate with their feedback, with a fresh auto-retry budget."""
        with self._scope() as s:
            repo = WorkflowRepository(s)
            repo.transition(wf.id, WorkflowState.REGENERATING, expected_version=wf.version)
            repo.extend_retry_budget(wf.id, self.settings.max_auto_retries)

    async def _step_begin_reconcile(self, wf: WorkflowExecution) -> None:
        self._move(wf, WorkflowState.RECONCILING)

    async def _step_reconcile(self, wf: WorkflowExecution) -> None:
        assert wf.episode_num is not None
        with self._scope() as s:
            story = StoryRepository(s).get(wf.story_id)
            episode = EpisodeRepository(s).get(wf.story_id, wf.episode_num)
            inp = ReconcilerInput(
                episode_content=episode.content,
                episode_num=wf.episode_num,
                characters=CharacterRepository(s).list(wf.story_id),
                open_threads=PlotThreadRepository(s).list(wf.story_id, ThreadStatus.OPEN),
                previous_rolling_summary=story.rolling_summary,
                active_directives=DirectiveRepository(s).list(wf.story_id, status=DirectiveStatus.ACTIVE),
            )
        out = await self._llm(lambda: self.agents.reconciler.reconcile(inp))
        with self._scope() as s:
            report = apply_reconciliation(s, wf.story_id, wf.episode_num, out)
            WorkflowRepository(s).transition(wf.id, WorkflowState.COMPLETED, expected_version=wf.version)
            AuditRepository(s).record(
                AuditEventCreate(
                    story_id=wf.story_id, entity_type="workflow", entity_id=wf.id,
                    event_type="EPISODE_RECONCILED", payload={"episode_num": wf.episode_num, **report.as_payload()},
                )
            )

    # --- arc planning steps ---------------------------------------------------------------------

    async def _step_start_plan(self, wf: WorkflowExecution) -> None:
        self._move(wf, WorkflowState.PLANNING)

    async def _step_plan(self, wf: WorkflowExecution) -> None:
        """Plan in batches, committing each one, so a crash resumes at the first missing beat."""
        total = self.settings.total_episodes
        batch_size = self.settings.planner_batch_size
        while True:
            with self._scope() as s:
                story = StoryRepository(s).get(wf.story_id)
                beats = ArcBeatRepository(s).list(wf.story_id)
                have = len(beats)
                if have >= total:
                    break
                rejections = [
                    a for a in ApprovalRepository(s).list_for_workflow(wf.id)
                    if a.decision == ApprovalDecision.REJECTED
                ]
                inp = PlannerInput(
                    premise=story.premise,
                    total_episodes=total,
                    start_ep=have + 1,
                    end_ep=min(total, have + batch_size),
                    characters=CharacterRepository(s).list(wf.story_id),
                    threads=PlotThreadRepository(s).list(wf.story_id),
                    previous_beats=list(beats[-8:]),
                    feedback=rejections[-1].feedback if rejections else "",
                )
            batch = await self._llm(lambda: self.agents.planner.plan_batch(inp))
            with self._scope() as s:
                ArcBeatRepository(s).upsert_many(wf.story_id, batch.beats)
                for character in batch.opening_characters:
                    CharacterRepository(s).upsert(wf.story_id, character)
                for thread in batch.opening_threads:
                    PlotThreadRepository(s).upsert(
                        wf.story_id,
                        PlotThreadCreate(key=thread.key, description=thread.description, introduced_ep=thread.introduced_ep),
                    )
        self._move(wf, WorkflowState.AWAITING_APPROVAL)

    async def _step_replan(self, wf: WorkflowExecution) -> None:
        with self._scope() as s:
            WorkflowRepository(s).transition(wf.id, WorkflowState.PLANNING, expected_version=wf.version)
            ArcBeatRepository(s).replace_all(wf.story_id, [])

    async def _step_complete_arc(self, wf: WorkflowExecution) -> None:
        with self._scope() as s:
            WorkflowRepository(s).transition(wf.id, WorkflowState.COMPLETED, expected_version=wf.version)
            StoryRepository(s).update_progress(wf.story_id, arc_approved=True)
            AuditRepository(s).record(
                AuditEventCreate(story_id=wf.story_id, entity_type="story", entity_id=wf.story_id, event_type="ARC_APPROVED")
            )


# --- helpers ------------------------------------------------------------------------------------

_VERDICT_FIELDS: tuple[tuple[str, str], ...] = (
    ("dead_character_violations", "DEAD_CHARACTER"),
    ("contradiction_notes", "CONTRADICTION"),
    ("repetition_violations", "REPETITION"),
    ("other_issues", "OTHER"),
)


def _verdict_issues(verdict: CriticVerdict) -> list[EvaluationIssue]:
    issues = [
        EvaluationIssue(code=code, message=message)
        for attr, code in _VERDICT_FIELDS
        for message in getattr(verdict, attr)
    ]
    if not verdict.hook_ok:
        issues.append(EvaluationIssue(code="NO_CLIFFHANGER", message="The episode does not end on an unresolved cliffhanger."))
    if verdict.feedback:
        issues.append(EvaluationIssue(code="CRITIC_FEEDBACK", message=verdict.feedback, severity=IssueSeverity.WARNING))
    if not verdict.passed and not any(i.severity == IssueSeverity.ERROR for i in issues):
        issues.append(EvaluationIssue(code="CRITIC_REJECTED", message="The critic rejected the draft."))
    return issues


def _rewrite_feedback(draft: EpisodeDraft, evaluations: list[EvaluationResult], approvals: list[Any]) -> str:
    """Everything the writer needs to fix: a human rejection newer than the draft, plus failed checks."""
    lines: list[str] = []
    human = [a for a in approvals if a.decision == ApprovalDecision.REJECTED and a.created_at >= draft.created_at]
    if human:
        lines.append(f"Human editor feedback (highest priority): {human[-1].feedback}")
    for evaluation in evaluations:
        if not evaluation.passed:
            lines.extend(f"- {issue.message}" for issue in evaluation.issues)
    return "\n".join(lines) or "Improve the draft's overall quality and keep it within the word limits."
