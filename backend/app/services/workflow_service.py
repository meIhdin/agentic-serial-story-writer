"""Human-facing operations: start workflows, approve/reject/edit, retroactive edits.

Everything here is database-only (no LLM calls). Each public method is one
transaction and is idempotent where it takes an `idempotency_key`: replaying a
key returns the original outcome and changes nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db.repositories import (
    ApprovalRepository,
    AuditRepository,
    DirectiveRepository,
    DraftRepository,
    EpisodeRepository,
    NotFoundError,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import session_scope
from app.schemas.domain import (
    ApprovalCreate,
    AuditEventCreate,
    Directive,
    DirectiveCreate,
    Episode,
    EpisodeCreate,
    EpisodeDraftCreate,
    Story,
    StoryCreate,
    WorkflowExecution,
    WorkflowExecutionCreate,
)
from app.schemas.enums import (
    ApprovalDecision,
    EpisodeStatus,
    WorkflowKind,
    WorkflowState,
)
from app.services.errors import PreconditionError, WorkflowConflictError


@dataclass
class RetroEditResult:
    episode: Episode
    dirty_episodes: list[int]
    reconcile_workflow: WorkflowExecution | None = None
    applied: bool = True


@dataclass
class ApprovalResult:
    workflow: WorkflowExecution
    applied: bool  # False when an idempotency key was replayed
    dirty_episodes: list[int] = field(default_factory=list)


class WorkflowService:
    def __init__(self, session_factory: sessionmaker[Session], settings: Settings | None = None) -> None:
        self._factory = session_factory
        self._settings = settings or get_settings()

    # --- stories / directives -----------------------------------------------------

    def create_story(self, premise: str, title: str | None = None) -> Story:
        with session_scope(self._factory) as s:
            story = StoryRepository(s).create(StoryCreate(premise=premise, title=title))
            AuditRepository(s).record(
                AuditEventCreate(story_id=story.id, entity_type="story", entity_id=story.id, event_type="STORY_CREATED")
            )
            return story

    def create_directive(
        self,
        story_id: str,
        text: str,
        expires_after_ep: int | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Directive, bool]:
        with session_scope(self._factory) as s:
            story = StoryRepository(s).get(story_id)
            directive, created = DirectiveRepository(s).create(
                story_id,
                DirectiveCreate(
                    text=text,
                    issued_at_ep=story.current_ep_index,
                    expires_after_ep=expires_after_ep,
                    idempotency_key=idempotency_key,
                ),
            )
            if created:
                AuditRepository(s).record(
                    AuditEventCreate(story_id=story_id, entity_type="directive", entity_id=directive.id, event_type="DIRECTIVE_CREATED")
                )
            return directive, created

    # --- starting workflows -----------------------------------------------------------

    def start_arc_planning(self, story_id: str, idempotency_key: str) -> tuple[WorkflowExecution, bool]:
        with session_scope(self._factory) as s:
            story = StoryRepository(s).get(story_id)
            workflows = WorkflowRepository(s)
            replay = workflows.find_by_key(story_id, idempotency_key)
            if replay is not None:
                return replay, False
            if story.arc_approved:
                raise PreconditionError("The arc is already approved for this story.")
            active = workflows.find_active_arc(story_id)
            if active is not None:
                raise WorkflowConflictError(f"Arc planning is already running (workflow {active.id}).")
            return workflows.create(
                story_id, WorkflowExecutionCreate(kind=WorkflowKind.ARC_PLAN, idempotency_key=idempotency_key)
            )

    def start_episode(
        self, story_id: str, idempotency_key: str, episode_num: int | None = None
    ) -> tuple[WorkflowExecution, bool]:
        """Start generation for the next episode (or regenerate a DIRTY one)."""
        with session_scope(self._factory) as s:
            story = StoryRepository(s).get(story_id)
            workflows = WorkflowRepository(s)
            replay = workflows.find_by_key(story_id, idempotency_key)
            if replay is not None:
                return replay, False

            number = episode_num or story.current_ep_index
            if not story.arc_approved:
                raise PreconditionError("Approve the arc before generating episodes.")
            if number > story.current_ep_index:
                raise PreconditionError(
                    f"Episode {number} is not next; the next episode to write is {story.current_ep_index}."
                )
            canon = EpisodeRepository(s).find(story_id, number)
            if canon is not None and canon.status != EpisodeStatus.DIRTY:
                raise PreconditionError(
                    f"Episode {number} is already {canon.status.value}; edit it instead of regenerating."
                )
            if number > 1:
                previous = EpisodeRepository(s).find(story_id, number - 1)
                if previous is None or previous.status != EpisodeStatus.APPROVED:
                    raise PreconditionError(f"Episode {number - 1} must be APPROVED before episode {number}.")
            active = workflows.find_active_episode(story_id, number)
            if active is not None:
                raise WorkflowConflictError(f"Episode {number} already has an active workflow ({active.id}).")

            wf, created = workflows.create(
                story_id,
                WorkflowExecutionCreate(
                    kind=WorkflowKind.EPISODE,
                    episode_num=number,
                    idempotency_key=idempotency_key,
                    max_retries=self._settings.max_auto_retries,
                ),
            )
            return wf, created


    # --- gate 1: arc ------------------------------------------------------------------

    def approve_arc(
        self, workflow_id: str, idempotency_key: str, expected_version: int | None = None, actor: str = "human"
    ) -> ApprovalResult:
        return self._decide(workflow_id, ApprovalDecision.APPROVED, idempotency_key, expected_version, actor,
                            kind=WorkflowKind.ARC_PLAN)

    def reject_arc(
        self, workflow_id: str, feedback: str, idempotency_key: str,
        expected_version: int | None = None, actor: str = "human",
    ) -> ApprovalResult:
        return self._decide(workflow_id, ApprovalDecision.REJECTED, idempotency_key, expected_version, actor,
                            kind=WorkflowKind.ARC_PLAN, feedback=feedback)

    # --- gate 2: episode ------------------------------------------------------------------

    def approve_episode(
        self, workflow_id: str, idempotency_key: str, expected_version: int | None = None,
        actor: str = "human", notes: str = "",
    ) -> ApprovalResult:
        return self._decide(workflow_id, ApprovalDecision.APPROVED, idempotency_key, expected_version, actor,
                            kind=WorkflowKind.EPISODE, notes=notes)

    def edit_and_approve(
        self, workflow_id: str, content: str, idempotency_key: str,
        expected_version: int | None = None, actor: str = "human",
    ) -> ApprovalResult:
        """Human replaces the text, which becomes the approved version."""
        return self._decide(workflow_id, ApprovalDecision.EDITED, idempotency_key, expected_version, actor,
                            kind=WorkflowKind.EPISODE, content=content)

    def reject_episode(
        self, workflow_id: str, feedback: str, idempotency_key: str,
        expected_version: int | None = None, actor: str = "human", create_directive: bool = False,
    ) -> ApprovalResult:
        return self._decide(workflow_id, ApprovalDecision.REJECTED, idempotency_key, expected_version, actor,
                            kind=WorkflowKind.EPISODE, feedback=feedback, create_directive=create_directive)

    def _decide(
        self,
        workflow_id: str,
        decision: ApprovalDecision,
        idempotency_key: str,
        expected_version: int | None,
        actor: str,
        *,
        kind: WorkflowKind,
        feedback: str = "",
        notes: str = "",
        content: str | None = None,
        create_directive: bool = False,
    ) -> ApprovalResult:
        with session_scope(self._factory) as s:
            workflows = WorkflowRepository(s)
            wf = workflows.get(workflow_id)
            approvals = ApprovalRepository(s)
            if approvals.find_by_key(wf.story_id, idempotency_key) is not None:
                return ApprovalResult(wf, applied=False)  # replay: nothing changes
            if wf.kind != kind:
                raise PreconditionError(f"Workflow {workflow_id} is a {wf.kind.value} workflow.")
            if wf.state != WorkflowState.AWAITING_APPROVAL:
                raise PreconditionError(f"Workflow is {wf.state.value}, not AWAITING_APPROVAL.")
            if decision == ApprovalDecision.REJECTED and not feedback.strip():
                raise PreconditionError("Feedback is required when rejecting.")

            new_state = WorkflowState.REJECTED if decision == ApprovalDecision.REJECTED else WorkflowState.APPROVED
            dirty: list[int] = []

            if kind == WorkflowKind.EPISODE and decision != ApprovalDecision.REJECTED:
                dirty = self._promote_draft(s, wf, decision, content, notes)

            wf = workflows.transition(workflow_id, new_state, expected_version=expected_version)
            approvals.record(
                wf.story_id,
                ApprovalCreate(
                    episode_num=wf.episode_num,
                    decision=decision,
                    feedback=feedback or notes,
                    actor=actor,
                    workflow_id=wf.id,
                    idempotency_key=idempotency_key,
                ),
            )
            if create_directive and feedback:
                DirectiveRepository(s).create(
                    wf.story_id,
                    DirectiveCreate(
                        text=feedback,
                        issued_at_ep=wf.episode_num or 0,
                        idempotency_key=f"{idempotency_key}:directive",
                    ),
                )
            AuditRepository(s).record(
                AuditEventCreate(
                    story_id=wf.story_id, entity_type="workflow", entity_id=wf.id,
                    event_type=f"{kind.value}_{decision.value}", actor=actor,
                    payload={"episode_num": wf.episode_num, "dirty_episodes": dirty},
                )
            )
            return ApprovalResult(wf, applied=True, dirty_episodes=dirty)

    @staticmethod
    def _promote_draft(
        s: Session, wf: WorkflowExecution, decision: ApprovalDecision, content: str | None, notes: str
    ) -> list[int]:
        """Copy the chosen draft into canon. Returns downstream episodes flagged DIRTY."""
        assert wf.episode_num is not None
        drafts = DraftRepository(s)
        draft = drafts.latest(wf.id)
        if draft is None:
            raise PreconditionError("There is no draft to approve.")
        if decision == ApprovalDecision.EDITED and content is not None:
            draft = drafts.add(
                wf.story_id,
                EpisodeDraftCreate(
                    workflow_id=wf.id, episode_num=wf.episode_num, title=draft.title,
                    content=content, source="HUMAN",
                ),
            )
        episodes = EpisodeRepository(s)
        previous = episodes.find(wf.story_id, wf.episode_num)
        episodes.save_draft(
            wf.story_id,
            EpisodeCreate(
                episode_num=wf.episode_num, title=draft.title, content=draft.content,
                word_count=draft.word_count, cliffhanger=draft.cliffhanger,
                human_notes=notes, status=EpisodeStatus.APPROVED,
            ),
            idempotency_key=f"draft:{draft.id}",
        )
        if previous is not None and previous.content != draft.content:
            return episodes.mark_downstream_dirty(wf.story_id, wf.episode_num)
        return []

    # --- retroactive edits ---------------------------------------------------------------

    def edit_approved_episode(
        self,
        story_id: str,
        episode_num: int,
        content: str,
        expected_version: int,
        idempotency_key: str,
        *,
        reconcile: bool = False,
        actor: str = "human",
    ) -> RetroEditResult:
        """Replace canon text directly. Later APPROVED episodes become DIRTY (never
        auto-regenerated). With `reconcile=True` a reconcile workflow is queued so the
        bible, threads, directives and rolling summary pick up the edit; otherwise
        they are left stale until `reconcile_episode` is called."""
        with session_scope(self._factory) as s:
            episodes = EpisodeRepository(s)
            approvals = ApprovalRepository(s)
            current = episodes.get(story_id, episode_num)
            if approvals.find_by_key(story_id, idempotency_key) is not None:
                return RetroEditResult(current, [], applied=False)
            if current.status == EpisodeStatus.DRAFT:
                raise PreconditionError("Only approved (or DIRTY) episodes can be retroactively edited.")
            workflows = WorkflowRepository(s)
            if workflows.find_active_episode(story_id, episode_num) is not None:
                raise WorkflowConflictError(f"Episode {episode_num} has an active workflow.")

            edited = episodes.update_content(story_id, episode_num, content, expected_version, idempotency_key)
            if edited.status != EpisodeStatus.APPROVED:
                edited = episodes.set_status(story_id, episode_num, EpisodeStatus.APPROVED)
            dirty = episodes.mark_downstream_dirty(story_id, episode_num) if content != current.content else []
            approvals.record(
                story_id,
                ApprovalCreate(
                    episode_num=episode_num, decision=ApprovalDecision.EDITED, actor=actor,
                    feedback="Retroactive edit", idempotency_key=idempotency_key,
                ),
            )
            AuditRepository(s).record(
                AuditEventCreate(
                    story_id=story_id, entity_type="episode", entity_id=str(edited.id),
                    event_type="RETRO_EDIT", actor=actor,
                    payload={"episode_num": episode_num, "dirty_episodes": dirty, "reconcile": reconcile},
                )
            )
            wf = self._queue_reconcile(s, story_id, episode_num, f"{idempotency_key}:reconcile") if reconcile else None
            return RetroEditResult(edited, dirty, wf)

    def reconcile_episode(self, story_id: str, episode_num: int, idempotency_key: str) -> WorkflowExecution:
        """Queue a reconcile-only workflow for an existing episode (run it with the engine)."""
        with session_scope(self._factory) as s:
            if EpisodeRepository(s).find(story_id, episode_num) is None:
                raise NotFoundError(f"episode {episode_num} not found")
            return self._queue_reconcile(s, story_id, episode_num, idempotency_key)

    @staticmethod
    def _queue_reconcile(s: Session, story_id: str, episode_num: int, key: str) -> WorkflowExecution:
        workflows = WorkflowRepository(s)
        replay = workflows.find_by_key(story_id, key)
        if replay is not None:
            return replay
        active = workflows.find_active_episode(story_id, episode_num)
        if active is not None:
            raise WorkflowConflictError(f"Episode {episode_num} has an active workflow ({active.id}).")
        wf, _ = workflows.create(
            story_id, WorkflowExecutionCreate(kind=WorkflowKind.EPISODE, episode_num=episode_num, idempotency_key=key)
        )
        return workflows.transition(wf.id, WorkflowState.RECONCILING)

    # --- queries ----------------------------------------------------------------------------

    def dirty_queue(self, story_id: str) -> list[int]:
        with session_scope(self._factory) as s:
            return [e.episode_num for e in EpisodeRepository(s).list(story_id, EpisodeStatus.DIRTY)]
