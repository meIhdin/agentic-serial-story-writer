"""Explicit workflow state machine: which handler runs in which state, and
which states each handler may move to.

The legal-transition table itself lives in `app.schemas.enums`
(`WORKFLOW_TRANSITIONS`) and is enforced on every write by
`WorkflowRepository.transition`; the step table below must stay a subset of it
(checked by tests). Every step commits its result *and* the new state in one
transaction, so a crash at any point resumes from the persisted state.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.schemas.enums import (
    TERMINAL_WORKFLOW_STATES,
    WorkflowKind,
    WorkflowState,
)

S = WorkflowState


class Phase(StrEnum):
    RUN = "RUN"  # the engine can advance it
    WAIT = "WAIT"  # needs a human decision
    TERMINAL = "TERMINAL"


WAIT_STATES = frozenset({S.AWAITING_APPROVAL})


def phase_of(state: WorkflowState) -> Phase:
    if state in TERMINAL_WORKFLOW_STATES:
        return Phase.TERMINAL
    if state in WAIT_STATES:
        return Phase.WAIT
    return Phase.RUN


@dataclass(frozen=True)
class StepSpec:
    handler: str  # engine method suffix: `_step_<handler>`
    targets: frozenset[WorkflowState]  # states the handler may move to (besides FAILED)


STEPS: dict[tuple[WorkflowKind, WorkflowState], StepSpec] = {
    # --- one episode: generate -> guard+critic -> (rewrite)* -> human -> reconcile
    (WorkflowKind.EPISODE, S.CREATED): StepSpec("start_episode", frozenset({S.GENERATING})),
    (WorkflowKind.EPISODE, S.GENERATING): StepSpec("generate", frozenset({S.CRITIQUING})),
    (WorkflowKind.EPISODE, S.CRITIQUING): StepSpec(
        "critique", frozenset({S.REGENERATING, S.AWAITING_APPROVAL})
    ),
    (WorkflowKind.EPISODE, S.REGENERATING): StepSpec("regenerate", frozenset({S.CRITIQUING})),
    (WorkflowKind.EPISODE, S.REJECTED): StepSpec("after_rejection", frozenset({S.REGENERATING})),
    (WorkflowKind.EPISODE, S.APPROVED): StepSpec("begin_reconcile", frozenset({S.RECONCILING})),
    (WorkflowKind.EPISODE, S.RECONCILING): StepSpec("reconcile", frozenset({S.COMPLETED})),
    # --- arc planning
    (WorkflowKind.ARC_PLAN, S.CREATED): StepSpec("start_plan", frozenset({S.PLANNING})),
    (WorkflowKind.ARC_PLAN, S.PLANNING): StepSpec("plan", frozenset({S.AWAITING_APPROVAL})),
    (WorkflowKind.ARC_PLAN, S.REJECTED): StepSpec("replan", frozenset({S.PLANNING})),
    (WorkflowKind.ARC_PLAN, S.APPROVED): StepSpec("complete_arc", frozenset({S.COMPLETED})),
}


def step_for(kind: WorkflowKind, state: WorkflowState) -> StepSpec | None:
    return STEPS.get((kind, state))
