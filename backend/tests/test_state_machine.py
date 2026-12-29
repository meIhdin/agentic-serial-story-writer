from __future__ import annotations

import random

import pytest

from app.agents.provider import (
    LLMOutputError,
    ModelNotAvailableError,
    ProviderHTTPError,
    ProviderUnavailableError,
)
from app.orchestrator.retry import RetryPolicy, backoff_delay, retry_async
from app.orchestrator.state_machine import STEPS, Phase, phase_of
from app.schemas.enums import (
    TERMINAL_WORKFLOW_STATES,
    WORKFLOW_TRANSITIONS,
    WorkflowState,
    can_transition_workflow,
)

S = WorkflowState


def test_every_state_is_in_the_transition_table_and_the_spec_has_exactly_these_states():
    assert set(WORKFLOW_TRANSITIONS) == set(WorkflowState)
    assert [s.value for s in WorkflowState] == [
        "CREATED", "PLANNING", "GENERATING", "CRITIQUING", "REGENERATING", "AWAITING_APPROVAL",
        "APPROVED", "REJECTED", "RECONCILING", "COMPLETED", "FAILED",
    ]


def test_step_table_only_uses_legal_transitions():
    for (_, state), spec in STEPS.items():
        for target in spec.targets:
            assert can_transition_workflow(state, target), f"{state} -> {target}"


@pytest.mark.parametrize(
    "current,new",
    [
        (S.CREATED, S.APPROVED),
        (S.CREATED, S.COMPLETED),
        (S.GENERATING, S.AWAITING_APPROVAL),  # must pass through CRITIQUING
        (S.CRITIQUING, S.APPROVED),
        (S.AWAITING_APPROVAL, S.GENERATING),
        (S.APPROVED, S.GENERATING),
        (S.COMPLETED, S.GENERATING),
        (S.FAILED, S.GENERATING),
    ],
)
def test_illegal_transitions_are_rejected(current, new):
    assert not can_transition_workflow(current, new)


def test_failed_is_reachable_from_every_live_state_and_terminals_are_final():
    for state in WorkflowState:
        if state in TERMINAL_WORKFLOW_STATES:
            assert not WORKFLOW_TRANSITIONS[state]
        else:
            assert can_transition_workflow(state, S.FAILED)


def test_only_awaiting_approval_waits_for_a_human():
    assert phase_of(S.AWAITING_APPROVAL) is Phase.WAIT
    assert {phase_of(s) for s in TERMINAL_WORKFLOW_STATES} == {Phase.TERMINAL}
    assert phase_of(S.GENERATING) is Phase.RUN


def test_backoff_grows_exponentially_with_jitter_within_bounds():
    policy = RetryPolicy(max_attempts=6, base_delay_s=1.0, max_delay_s=8.0)
    rng = random.Random(1)
    for attempt, step in ((1, 1.0), (2, 2.0), (3, 4.0), (4, 8.0), (5, 8.0)):
        samples = [backoff_delay(attempt, policy, rng) for _ in range(50)]
        assert all(step / 2 <= d <= step for d in samples)
        assert len(set(samples)) > 1  # actually jittered


async def test_retry_is_bounded_and_sleeps_between_attempts():
    calls, sleeps = 0, []

    async def flaky():
        nonlocal calls
        calls += 1
        raise ProviderUnavailableError("ollama down")

    async def sleep(d):
        sleeps.append(d)

    with pytest.raises(ProviderUnavailableError):
        await retry_async(flaky, RetryPolicy(max_attempts=3, base_delay_s=1, max_delay_s=4), sleep=sleep)
    assert calls == 3 and len(sleeps) == 2  # no sleep after the final attempt


async def test_retry_recovers_and_skips_non_retryable_errors():
    state = {"n": 0}

    async def recovers():
        state["n"] += 1
        if state["n"] < 3:
            raise LLMOutputError("bad json")
        return "ok"

    async def nosleep(_):
        pass

    assert await retry_async(recovers, RetryPolicy(max_attempts=4), sleep=nosleep) == "ok"

    calls = 0

    async def missing_model():
        nonlocal calls
        calls += 1
        raise ModelNotAvailableError("ollama pull x")

    with pytest.raises(ModelNotAvailableError):
        await retry_async(missing_model, RetryPolicy(max_attempts=4), sleep=nosleep)
    assert calls == 1

    assert ProviderHTTPError("x", 503).retryable and not ProviderHTTPError("x", 400).retryable
