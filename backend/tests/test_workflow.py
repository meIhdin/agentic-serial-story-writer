"""Engine + service behaviour with fake agents: transitions, bounded retries,
idempotency, failure isolation, directive auto-expiry, retro edits, crash-resume."""
from __future__ import annotations

import uuid

import pytest

from app.agents.provider import ModelNotAvailableError, ProviderTimeoutError, ProviderUnavailableError
from app.db.repositories import (
    ApprovalRepository,
    ArcBeatRepository,
    CharacterRepository,
    ConcurrentModificationError,
    DirectiveRepository,
    DraftRepository,
    EpisodeRepository,
    EvaluationRepository,
    PlotThreadRepository,
    StoryRepository,
    WorkflowRepository,
)
from app.db.session import session_scope
from app.schemas import (
    CharacterCreate,
    CharacterStatus,
    DirectiveStatus,
    EpisodeCreate,
    EpisodeStatus,
    PlotThreadCreate,
    StoryCreate,
    ThreadStatus,
    WorkflowState,
)
from app.schemas.agents import CriticVerdict, PlannedThread, ReconcilerOutput
from app.schemas.enums import EvaluatorKind
from app.services.errors import PreconditionError, WorkflowConflictError
from app.services.reconciliation import apply_reconciliation
from app.services.workflow_service import WorkflowService

from tests.fakes import (
    FakePlanner,
    FakeReconciler,
    FakeWriter,
    FakeCritic,
    SimulatedCrash,
    draft,
    make_rig,
    seed_story,
)

S = WorkflowState


def key() -> str:
    return uuid.uuid4().hex


class World:
    """Story + service + helpers bound to one test database."""

    def __init__(self, factory, settings):
        self.factory, self.settings = factory, settings
        self.story_id = seed_story(factory, settings)
        self.svc = WorkflowService(factory, settings)

    def read(self, fn):
        with session_scope(self.factory) as s:
            return fn(s)

    def wf(self, wf_id):
        return self.read(lambda s: WorkflowRepository(s).get(wf_id))

    def episode(self, n):
        return self.read(lambda s: EpisodeRepository(s).find(self.story_id, n))

    def story(self):
        return self.read(lambda s: StoryRepository(s).get(self.story_id))

    async def to_review(self, rig, n=None):
        wf, _ = self.svc.start_episode(self.story_id, key(), n)
        return await rig.engine.run(wf.id)

    async def complete(self, rig, n=None):
        """Generate -> approve -> reconcile; returns the COMPLETED workflow."""
        wf = await self.to_review(rig, n)
        assert wf.state == S.AWAITING_APPROVAL
        self.svc.approve_episode(wf.id, key(), expected_version=wf.version)
        return await rig.engine.run(wf.id)


@pytest.fixture
def world(factory, settings):
    return World(factory, settings)


# --- happy path & canon isolation ---------------------------------------------------------------------


async def test_episode_flow_writes_canon_only_after_approval_and_reconcile(world, factory, settings):
    rig = make_rig(factory, settings)
    wf = await world.to_review(rig)

    assert wf.state == S.AWAITING_APPROVAL
    with session_scope(factory) as s:
        drafts = DraftRepository(s).list(wf.id)
        kinds = {e.evaluator: e.passed for e in EvaluationRepository(s).list_for_draft(drafts[0].id)}
    assert len(drafts) == 1 and kinds == {EvaluatorKind.GUARD: True, EvaluatorKind.CRITIC: True}
    assert world.episode(1) is None  # a draft is not canon
    assert world.story().current_ep_index == 1 and world.story().rolling_summary == ""

    approval = world.svc.approve_episode(wf.id, key(), expected_version=wf.version)
    assert approval.workflow.state == S.APPROVED
    assert world.episode(1).status == EpisodeStatus.APPROVED
    assert world.story().current_ep_index == 1  # reconcile hasn't run yet

    done = await rig.engine.run(wf.id)
    assert done.state == S.COMPLETED
    assert world.story().current_ep_index == 2
    assert world.story().rolling_summary == "rolling through 1"
    assert world.episode(1).summary == "summary of 1"


# --- guard + bounded rewrite ------------------------------------------------------------------------------


async def test_guard_failure_skips_critic_and_rewrites_with_exact_feedback(world, factory, settings):
    writer = FakeWriter(script=[draft(30, "long"), draft(10, "fit")])  # max is 20
    rig = make_rig(factory, settings, writer=writer)
    wf = await world.to_review(rig)

    assert wf.state == S.AWAITING_APPROVAL and wf.retry_count == 1
    assert [kind for kind, _ in writer.calls] == ["write", "rewrite"]
    assert "30 words" in writer.calls[1][1] and "Cut at least 10" in writer.calls[1][1]
    assert rig.critic.calls == 1  # only the compliant second draft reached the LLM critic
    with session_scope(factory) as s:
        first, second = DraftRepository(s).list(wf.id)
        first_guard = EvaluationRepository(s).list_for_draft(first.id)
    assert [e.passed for e in first_guard] == [False]  # guard only, no critic row for the bad draft
    assert second.attempt == 2


async def test_rewrites_are_bounded_then_escalated_with_evidence(world, factory, settings):
    writer = FakeWriter(script=[draft(30, "a"), draft(30, "b"), draft(30, "c")])
    rig = make_rig(factory, settings, writer=writer)
    wf = await world.to_review(rig)

    assert wf.state == S.AWAITING_APPROVAL  # escalated to the human, not looping or failed
    assert len(writer.calls) == 1 + settings.max_auto_retries
    assert rig.critic.calls == 0
    with session_scope(factory) as s:
        latest = DraftRepository(s).latest(wf.id)
        assert [e.passed for e in EvaluationRepository(s).list_for_draft(latest.id)] == [False]
    assert world.episode(1) is None


async def test_critic_failure_also_consumes_the_same_bounded_budget(world, factory, settings):
    bad = CriticVerdict(passed=False, hook_ok=True, contradiction_notes=["Alex is in two places"])
    critic = FakeCritic(script=[bad, bad])
    writer = FakeWriter()
    rig = make_rig(factory, settings, writer=writer, critic=critic)
    wf = await world.to_review(rig)
    assert wf.state == S.AWAITING_APPROVAL and critic.calls == 2 and len(writer.calls) == 2
    assert "Alex is in two places" in writer.calls[1][1]


# --- transient failures: retries, backoff, failure isolation ----------------------------------------------


async def test_transient_errors_retry_with_jittered_backoff_then_succeed(world, factory, settings):
    writer = FakeWriter(script=[ProviderUnavailableError("down"), ProviderTimeoutError("slow")])
    rig = make_rig(factory, settings, writer=writer)
    wf = await world.to_review(rig)
    assert wf.state == S.AWAITING_APPROVAL and len(writer.calls) == 3
    assert len(rig.sleeps) == 2
    assert 0.5 <= rig.sleeps[0] <= 1.0 and 1.0 <= rig.sleeps[1] <= 2.0  # base 1s, doubled, jittered


async def test_exhausted_retries_fail_the_workflow_and_leave_canon_untouched(world, factory, settings):
    rig = make_rig(factory, settings)
    await world.complete(rig, 1)  # episode 1 is approved canon
    canon_before = world.episode(1)
    story_before = world.story()

    failing = make_rig(factory, settings, writer=FakeWriter(script=[ProviderUnavailableError("down")] * 5))
    wf = await world.to_review(failing, 2)

    assert wf.state == S.FAILED and "down" in wf.last_error
    assert len(failing.writer.calls) == settings.llm_max_attempts and len(failing.sleeps) == settings.llm_max_attempts - 1
    assert world.episode(1) == canon_before and world.episode(2) is None
    assert world.story().current_ep_index == story_before.current_ep_index
    assert world.story().rolling_summary == story_before.rolling_summary


async def test_missing_model_fails_fast_without_retrying(world, factory, settings):
    writer = FakeWriter(script=[ModelNotAvailableError("Run: ollama pull qwen2.5:7b")])
    rig = make_rig(factory, settings, writer=writer)
    wf = await world.to_review(rig)
    assert wf.state == S.FAILED and "ollama pull" in wf.last_error
    assert len(writer.calls) == 1 and rig.sleeps == []


async def test_failed_regeneration_of_a_dirty_episode_keeps_its_content(world, factory, settings):
    rig = make_rig(factory, settings)
    for n in (1, 2):
        await world.complete(rig, n)
    ep1 = world.episode(1)
    world.svc.edit_approved_episode(world.story_id, 1, "edited " * 8, ep1.version, key())
    dirty_content = world.episode(2).content
    assert world.episode(2).status == EpisodeStatus.DIRTY

    failing = make_rig(factory, settings, writer=FakeWriter(script=[ProviderUnavailableError("x")] * 5))
    wf = await world.to_review(failing, 2)
    assert wf.state == S.FAILED
    assert world.episode(2).content == dirty_content and world.episode(2).status == EpisodeStatus.DIRTY


# --- idempotency & optimistic locking ----------------------------------------------------------------------


async def test_start_and_approve_are_idempotent(world, factory, settings):
    rig = make_rig(factory, settings)
    k = key()
    wf1, created1 = world.svc.start_episode(world.story_id, k)
    wf2, created2 = world.svc.start_episode(world.story_id, k)
    assert (created1, created2, wf1.id == wf2.id) == (True, False, True)
    with pytest.raises(WorkflowConflictError):
        world.svc.start_episode(world.story_id, key())  # same episode, different key, still in flight

    wf = await rig.engine.run(wf1.id)
    approve_key = key()
    first = world.svc.approve_episode(wf.id, approve_key, expected_version=wf.version)
    again = world.svc.approve_episode(wf.id, approve_key, expected_version=wf.version)
    assert (first.applied, again.applied) == (True, False)
    with session_scope(factory) as s:
        assert len(ApprovalRepository(s).list(world.story_id, 1)) == 1
    assert world.episode(1).version == 1  # not rewritten by the replay
    assert len(rig.writer.calls) == 1  # and no second generation


async def test_stale_version_is_rejected_by_approve(world, factory, settings):
    rig = make_rig(factory, settings)
    wf = await world.to_review(rig)
    with pytest.raises(ConcurrentModificationError):
        world.svc.approve_episode(wf.id, key(), expected_version=wf.version - 1)
    assert world.wf(wf.id).state == S.AWAITING_APPROVAL


async def test_preconditions_are_enforced(world, factory, settings):
    fresh = World(factory, settings)
    with session_scope(factory) as s:
        StoryRepository(s).update_progress(fresh.story_id, arc_approved=False)
    with pytest.raises(PreconditionError, match="Approve the arc"):
        fresh.svc.start_episode(fresh.story_id, key())
    with pytest.raises(PreconditionError, match="not next"):
        world.svc.start_episode(world.story_id, key(), 3)
    rig = make_rig(factory, settings)
    await world.complete(rig, 1)
    with pytest.raises(PreconditionError, match="already APPROVED"):
        world.svc.start_episode(world.story_id, key(), 1)


# --- human rejection ------------------------------------------------------------------------------------------------


async def test_rejection_regenerates_with_feedback_and_a_fresh_retry_budget(world, factory, settings):
    rig = make_rig(factory, settings)
    wf = await world.to_review(rig)
    rejected = world.svc.reject_episode(
        wf.id, "More dread, less exposition", key(), expected_version=wf.version, create_directive=True
    )
    assert rejected.workflow.state == S.REJECTED

    wf = await rig.engine.run(wf.id)
    assert wf.state == S.AWAITING_APPROVAL
    assert "More dread, less exposition" in rig.writer.calls[-1][1] and rig.writer.calls[-1][0] == "rewrite"
    assert world.episode(1) is None  # still no canon
    with session_scope(factory) as s:
        directives = DirectiveRepository(s).list(world.story_id, DirectiveStatus.ACTIVE)
    assert [d.text for d in directives] == ["More dread, less exposition"]

    # a second rejection still works, and the auto-retry allowance was renewed
    world.svc.reject_episode(wf.id, "Again", key(), expected_version=wf.version)
    wf = await rig.engine.run(wf.id)
    assert wf.state == S.AWAITING_APPROVAL and wf.max_retries > wf.retry_count - 1
    with pytest.raises(PreconditionError, match="Feedback is required"):
        world.svc.reject_episode(wf.id, "  ", key())


# --- directives: lifecycle and auto-expiry ------------------------------------------------------------------------


async def test_fulfilled_and_expired_directives_leave_the_writers_context(world, factory, settings):
    rig = make_rig(factory, settings)
    kill, _ = world.svc.create_directive(world.story_id, "Kill off Vikram mysteriously")
    timed, _ = world.svc.create_directive(world.story_id, "Keep the tone bleak", expires_after_ep=1)
    keep, _ = world.svc.create_directive(world.story_id, "Slow the romance")
    rig.reconciler.script.append(
        ReconcilerOutput(
            episode_summary="Vikram is found dead.",
            updated_rolling_summary="Vikram died.",
            fulfilled_directive_ids=[kill.id, "hallucinated-id"],
        )
    )

    await world.complete(rig, 1)

    assert [d.id for d in rig.reconciler.inputs[0].active_directives] == [kill.id, timed.id, keep.id]
    with session_scope(factory) as s:
        by_id = {d.id: d for d in DirectiveRepository(s).list(world.story_id)}
    assert by_id[kill.id].status == DirectiveStatus.FULFILLED and by_id[kill.id].fulfilled_at_ep == 1
    assert by_id[timed.id].status == DirectiveStatus.EXPIRED
    assert by_id[keep.id].status == DirectiveStatus.ACTIVE

    await world.to_review(rig, 2)
    tier5 = rig.writer.contexts[-1].tiers[5]
    assert "Slow the romance" in tier5
    assert "Kill off Vikram" not in tier5 and "Keep the tone bleak" not in tier5  # V1's Ep 12 bug, fixed


def test_reconciliation_merges_state_without_erasing_known_facts(factory, settings):
    sid = seed_story(factory, settings)
    with session_scope(factory) as s:
        CharacterRepository(s).upsert(
            sid,
            CharacterCreate(name="Alex", role="hero", known_secrets=["has a sister"], relationships={"Mara": "friend"}),
        )
        PlotThreadRepository(s).upsert(sid, PlotThreadCreate(key="T2", description="old", introduced_ep=1))
        out = ReconcilerOutput(
            character_updates=[CharacterCreate(name="Alex", role="hero", status=CharacterStatus.MISSING)],
            new_threads=[PlannedThread(key="T1", description="collides with an existing key", introduced_ep=9)],
            resolved_thread_keys=["T2"],
            episode_summary="s",
            updated_rolling_summary="r",
        )
        EpisodeRepository(s).save_draft(sid, EpisodeCreate(
            episode_num=1, title="t", content="c " * 6, status=EpisodeStatus.APPROVED))
        report = apply_reconciliation(s, sid, 1, out)
        alex = next(c for c in CharacterRepository(s).list(sid) if c.name == "Alex")
        threads = {t.key: t for t in PlotThreadRepository(s).list(sid)}
    assert alex.status == CharacterStatus.MISSING and alex.known_secrets == ["has a sister"]
    assert alex.relationships == {"Mara": "friend"}
    assert report.threads_added == ["T3"] and threads["T1"].description == "main mystery"  # not overwritten
    assert threads["T2"].status == ThreadStatus.RESOLVED and threads["T2"].resolved_ep == 1


# --- crash / resume --------------------------------------------------------------------------------------------------------


async def test_resume_after_crash_while_generating(world, factory, settings):
    crashing = make_rig(factory, settings, writer=FakeWriter(script=[SimulatedCrash()]))
    wf, _ = world.svc.start_episode(world.story_id, key())
    with pytest.raises(SimulatedCrash):
        await crashing.engine.run(wf.id)
    assert world.wf(wf.id).state == S.GENERATING  # persisted before the crash

    restarted = make_rig(factory, settings)  # a brand-new engine, as after a process restart
    resumed = await restarted.engine.resume_incomplete()
    assert [w.state for w in resumed] == [S.AWAITING_APPROVAL]
    assert len(restarted.writer.calls) == 1


async def test_resume_after_crash_in_critique_reuses_the_draft_and_guard_result(world, factory, settings):
    crashing = make_rig(factory, settings, critic=FakeCritic(script=[SimulatedCrash()]))
    wf, _ = world.svc.start_episode(world.story_id, key())
    with pytest.raises(SimulatedCrash):
        await crashing.engine.run(wf.id)
    assert world.wf(wf.id).state == S.CRITIQUING

    restarted = make_rig(factory, settings)
    await restarted.engine.resume_incomplete()
    assert world.wf(wf.id).state == S.AWAITING_APPROVAL
    assert restarted.writer.calls == []  # the stored draft was reused, not regenerated
    with session_scope(factory) as s:
        draft_row = DraftRepository(s).latest(wf.id)
        evaluations = EvaluationRepository(s).list_for_draft(draft_row.id)
    assert sorted(e.evaluator for e in evaluations) == [EvaluatorKind.CRITIC, EvaluatorKind.GUARD]  # no duplicates


async def test_resume_after_crash_while_reconciling_completes_without_regenerating(world, factory, settings):
    rig = make_rig(factory, settings)
    wf = await world.to_review(rig)
    world.svc.approve_episode(wf.id, key(), expected_version=wf.version)

    crashing = make_rig(factory, settings, reconciler=FakeReconciler(script=[SimulatedCrash()]))
    with pytest.raises(SimulatedCrash):
        await crashing.engine.run(wf.id)
    assert world.wf(wf.id).state == S.RECONCILING
    assert world.story().current_ep_index == 1  # reconcile never committed

    restarted = make_rig(factory, settings)
    await restarted.engine.resume_incomplete()
    assert world.wf(wf.id).state == S.COMPLETED and world.story().current_ep_index == 2
    assert restarted.writer.calls == [] and len(restarted.reconciler.inputs) == 1


async def test_resume_leaves_workflows_waiting_for_a_human_alone(world, factory, settings):
    rig = make_rig(factory, settings)
    wf = await world.to_review(rig)
    assert await make_rig(factory, settings).engine.resume_incomplete() == []
    assert world.wf(wf.id).state == S.AWAITING_APPROVAL


# --- retroactive edits ------------------------------------------------------------------------------------------------------


async def test_retroactive_edit_flags_downstream_dirty_and_can_reconcile(world, factory, settings):
    rig = make_rig(factory, settings)
    for n in (1, 2, 3):
        await world.complete(rig, n)
    ep1 = world.episode(1)

    result = world.svc.edit_approved_episode(world.story_id, 1, "brand new text " * 3, ep1.version, key())
    assert result.dirty_episodes == [2, 3] and result.reconcile_workflow is None
    assert world.svc.dirty_queue(world.story_id) == [2, 3]
    assert world.episode(1).content.startswith("brand new text") and world.episode(1).status == EpisodeStatus.APPROVED
    assert world.story().rolling_summary == "rolling through 3"  # stale until reconciled

    # DIRTY episodes must be redone in order: 3 can't start before 2 is clean
    with pytest.raises(PreconditionError, match="Episode 2 must be APPROVED"):
        world.svc.start_episode(world.story_id, key(), 3)

    queued = world.svc.reconcile_episode(world.story_id, 1, key())
    assert queued.state == S.RECONCILING
    done = await rig.engine.run(queued.id)
    assert done.state == S.COMPLETED
    assert rig.reconciler.inputs[-1].episode_content.startswith("brand new text")
    assert world.story().current_ep_index == 4  # reconciling an old episode never rewinds the story

    # regenerate 2 (allowed because 1 is APPROVED) with different text
    rig.writer.script.append(draft(10, "redo"))
    redo = await world.complete(rig, 2)
    assert redo.state == S.COMPLETED and world.episode(2).status == EpisodeStatus.APPROVED
    assert world.svc.dirty_queue(world.story_id) == [3]


async def test_retro_edit_with_reconcile_option_and_replay_safety(world, factory, settings):
    rig = make_rig(factory, settings)
    await world.complete(rig, 1)
    ep1 = world.episode(1)
    k = key()
    result = world.svc.edit_approved_episode(world.story_id, 1, "edited text " * 3, ep1.version, k, reconcile=True)
    assert result.reconcile_workflow.state == S.RECONCILING
    replay = world.svc.edit_approved_episode(world.story_id, 1, "edited text " * 3, ep1.version, k, reconcile=True)
    assert replay.applied is False
    with pytest.raises(WorkflowConflictError):  # reconcile still in flight for this episode
        world.svc.edit_approved_episode(world.story_id, 1, "other " * 6, ep1.version, key())

    assert (await rig.engine.run(result.reconcile_workflow.id)).state == S.COMPLETED
    with pytest.raises(ConcurrentModificationError):
        world.svc.edit_approved_episode(world.story_id, 1, "other " * 6, ep1.version, key())  # stale version


# --- arc planning ------------------------------------------------------------------------------------------------------------


async def test_arc_planning_in_batches_then_approval(factory, settings):
    world = World(factory, settings)
    with session_scope(factory) as s:  # start from an unplanned story
        sid = StoryRepository(s).create(StoryCreate(premise="p")).id
    rig = make_rig(factory, settings)
    wf, _ = world.svc.start_arc_planning(sid, key())
    wf = await rig.engine.run(wf.id)

    assert wf.state == S.AWAITING_APPROVAL
    assert [(i.start_ep, i.end_ep) for i in rig.planner.inputs] == [(1, 2), (3, 4), (5, 5)]
    with session_scope(factory) as s:
        assert len(ArcBeatRepository(s).list(sid)) == 5
        assert [c.name for c in CharacterRepository(s).list(sid)] == ["Alex"]
        assert [t.key for t in PlotThreadRepository(s).list(sid)] == ["T1"]
        assert not StoryRepository(s).get(sid).arc_approved

    world.svc.approve_arc(wf.id, key(), expected_version=wf.version)
    assert (await rig.engine.run(wf.id)).state == S.COMPLETED
    with session_scope(factory) as s:
        assert StoryRepository(s).get(sid).arc_approved


async def test_arc_planning_resumes_at_the_first_missing_beat_after_a_crash(factory, settings):
    world = World(factory, settings)
    with session_scope(factory) as s:
        sid = StoryRepository(s).create(StoryCreate(premise="p")).id
    crashing = make_rig(factory, settings, planner=FakePlanner(crash_on_call=2))
    wf, _ = world.svc.start_arc_planning(sid, key())
    with pytest.raises(SimulatedCrash):
        await crashing.engine.run(wf.id)
    with session_scope(factory) as s:
        assert len(ArcBeatRepository(s).list(sid)) == 2  # first batch was committed

    restarted = make_rig(factory, settings)
    await restarted.engine.resume_incomplete()
    assert restarted.planner.inputs[0].start_ep == 3  # no re-planning of beats 1-2
    assert world.wf(wf.id).state == S.AWAITING_APPROVAL


async def test_rejected_arc_is_replanned_from_scratch_with_feedback(factory, settings):
    world = World(factory, settings)
    with session_scope(factory) as s:
        sid = StoryRepository(s).create(StoryCreate(premise="p")).id
    rig = make_rig(factory, settings)
    wf, _ = world.svc.start_arc_planning(sid, key())
    wf = await rig.engine.run(wf.id)
    world.svc.reject_arc(wf.id, "Make act 2 darker", key(), expected_version=wf.version)
    wf = await rig.engine.run(wf.id)

    assert wf.state == S.AWAITING_APPROVAL
    replanned = rig.planner.inputs[3:]
    assert replanned[0].start_ep == 1 and replanned[0].feedback == "Make act 2 darker"
    with session_scope(factory) as s:
        assert len(ArcBeatRepository(s).list(sid)) == 5
