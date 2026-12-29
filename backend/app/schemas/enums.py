"""Enumerations and state-transition rules shared by schemas, DB and services."""
from __future__ import annotations

from enum import StrEnum


class EpisodeStatus(StrEnum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    DIRTY = "DIRTY"  # upstream edit invalidated this episode


class CharacterStatus(StrEnum):
    ALIVE = "ALIVE"
    DEAD = "DEAD"
    MISSING = "MISSING"


class ThreadStatus(StrEnum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class DirectiveStatus(StrEnum):
    ACTIVE = "ACTIVE"
    FULFILLED = "FULFILLED"
    EXPIRED = "EXPIRED"


class WorkflowState(StrEnum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    GENERATING = "GENERATING"
    CRITIQUING = "CRITIQUING"
    REGENERATING = "REGENERATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RECONCILING = "RECONCILING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class WorkflowKind(StrEnum):
    ARC_PLAN = "ARC_PLAN"
    EPISODE = "EPISODE"


class ApprovalDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EDITED = "EDITED"  # human replaced the text and approved it


class EvaluatorKind(StrEnum):
    GUARD = "GUARD"  # deterministic pre-critic checks
    CRITIC = "CRITIC"  # LLM critic


class IssueSeverity(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"


S = WorkflowState

# Legal workflow moves. ARC_PLAN runs CREATED -> PLANNING -> AWAITING_APPROVAL
# -> APPROVED -> COMPLETED; EPISODE runs through GENERATING/CRITIQUING and
# RECONCILING. CREATED -> RECONCILING is used by retroactive-edit reconciliation
# (the human edit already happened). FAILED is reachable from every non-terminal state.
WORKFLOW_TRANSITIONS: dict[WorkflowState, frozenset[WorkflowState]] = {
    S.CREATED: frozenset({S.PLANNING, S.GENERATING, S.RECONCILING, S.FAILED}),
    S.PLANNING: frozenset({S.AWAITING_APPROVAL, S.FAILED}),
    S.GENERATING: frozenset({S.CRITIQUING, S.FAILED}),
    S.CRITIQUING: frozenset({S.REGENERATING, S.AWAITING_APPROVAL, S.FAILED}),
    S.REGENERATING: frozenset({S.CRITIQUING, S.FAILED}),
    S.AWAITING_APPROVAL: frozenset({S.APPROVED, S.REJECTED, S.FAILED}),
    S.APPROVED: frozenset({S.RECONCILING, S.COMPLETED, S.FAILED}),
    S.REJECTED: frozenset({S.REGENERATING, S.PLANNING, S.FAILED}),
    S.RECONCILING: frozenset({S.COMPLETED, S.FAILED}),
    S.COMPLETED: frozenset(),
    S.FAILED: frozenset(),
}

TERMINAL_WORKFLOW_STATES = frozenset({S.COMPLETED, S.FAILED})

DIRECTIVE_TRANSITIONS: dict[DirectiveStatus, frozenset[DirectiveStatus]] = {
    DirectiveStatus.ACTIVE: frozenset({DirectiveStatus.FULFILLED, DirectiveStatus.EXPIRED}),
    DirectiveStatus.FULFILLED: frozenset(),
    DirectiveStatus.EXPIRED: frozenset(),
}


def can_transition_workflow(current: WorkflowState, new: WorkflowState) -> bool:
    return new in WORKFLOW_TRANSITIONS[current]


def can_transition_directive(current: DirectiveStatus, new: DirectiveStatus) -> bool:
    return new in DIRECTIVE_TRANSITIONS[current]
