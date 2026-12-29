"""FastAPI integration tests using TestClient + in-process fakes (zero live LLM calls)."""
from __future__ import annotations

import uuid

import httpx
from fastapi.testclient import TestClient

from app.agents.provider import OllamaProvider, ProviderUnavailableError
from app.agents.registry import AgentSet
from app.main import create_app
from app.observability.tracing import setup_tracing
from app.schemas.enums import WorkflowState

from tests.fakes import FakeCritic, FakePlanner, FakeReconciler, FakeWriter


def _key() -> str:
    return uuid.uuid4().hex


def _make_client(
    engine,
    factory,
    settings,
    *,
    writer=None,
    critic=None,
    reconciler=None,
    planner=None,
    health_handler=None,
    enable_tracing: bool = False,
):
    writer = writer or FakeWriter()
    critic = critic or FakeCritic()
    reconciler = reconciler or FakeReconciler()
    planner = planner or FakePlanner()
    handler = health_handler or (
        lambda req: httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}, {"name": "qwen2.5:3b"}]})
    )
    provider = OllamaProvider(settings, health_transport=httpx.MockTransport(handler))
    agents = AgentSet(planner=planner, writer=writer, critic=critic, reconciler=reconciler)
    app = create_app(
        settings=settings,
        db_engine=engine,
        session_factory=factory,
        provider=provider,
        agents=agents,
        enable_tracing=enable_tracing,
    )
    return TestClient(app), writer, planner, reconciler


def test_health_cors_and_not_found(engine, factory, settings):
    client, *_ = _make_client(engine, factory, settings)
    res = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"

    missing = client.get("/api/stories/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


def test_story_arc_episode_hitl_idempotency_conflict_and_export(engine, factory, settings):
    client, writer, planner, _ = _make_client(engine, factory, settings)

    # 1. Create & list stories
    created = client.post("/api/stories", json={"premise": "A haunted route", "title": "Night Shift"})
    assert created.status_code == 201
    story = created.json()
    sid = story["id"]
    assert len(client.get("/api/stories").json()) == 1
    assert client.get(f"/api/stories/{sid}").json()["story"]["title"] == "Night Shift"

    # 2. Plan arc -> edit beat -> reject -> approve
    plan_res = client.post(f"/api/stories/{sid}/plan", json={"idempotency_key": _key()})
    assert plan_res.status_code == 200
    assert plan_res.json()["workflow"]["state"] == WorkflowState.AWAITING_APPROVAL

    outline = client.get(f"/api/stories/{sid}/outline").json()
    assert len(outline["beats"]) == settings.total_episodes

    edit_beat = client.post(
        f"/api/stories/{sid}/arc/decision",
        json={"decision": "EDITED", "episode_num": 1, "title": "Edited Beat 1"},
    )
    assert edit_beat.status_code == 200
    assert edit_beat.json()["beat"]["title"] == "Edited Beat 1"

    reject_arc = client.post(
        f"/api/stories/{sid}/arc/decision",
        json={"decision": "REJECTED", "feedback": "Darker tone", "idempotency_key": _key()},
    )
    assert reject_arc.status_code == 200
    assert reject_arc.json()["workflow"]["state"] == WorkflowState.AWAITING_APPROVAL
    assert any(i.feedback == "Darker tone" for i in planner.inputs)

    approve_arc = client.post(
        f"/api/stories/{sid}/arc/decision",
        json={"decision": "APPROVED", "idempotency_key": _key()},
    )
    assert approve_arc.status_code == 200
    assert approve_arc.json()["workflow"]["state"] == WorkflowState.COMPLETED
    assert client.get(f"/api/stories/{sid}").json()["story"]["arc_approved"] is True

    # 3. Generate episode 1 (with idempotency check)
    gen_key = _key()
    gen1 = client.post(f"/api/stories/{sid}/episodes/1/generate", json={"idempotency_key": gen_key})
    gen1_replay = client.post(f"/api/stories/{sid}/episodes/1/generate", json={"idempotency_key": gen_key})
    assert gen1.status_code == 200 and gen1_replay.status_code == 200
    assert gen1.json()["workflow"]["id"] == gen1_replay.json()["workflow"]["id"]
    assert gen1.json()["workflow"]["state"] == WorkflowState.AWAITING_APPROVAL
    assert len(writer.calls) == 1

    # Draft preview & evaluations
    detail = client.get(f"/api/stories/{sid}/episodes/1")
    assert detail.status_code == 200
    assert detail.json()["episode"]["status"] == "DRAFT"
    assert len(detail.json()["evaluations"]) >= 2

    # 4. Reject episode 1 -> creates directive + regenerates
    wf_ver = gen1.json()["workflow"]["version"]
    rej = client.post(
        f"/api/stories/{sid}/episodes/1/reject",
        json={
            "expected_version": wf_ver,
            "idempotency_key": _key(),
            "feedback": "Add footsteps in the stairwell",
            "create_directive": True,
        },
    )
    assert rej.status_code == 200
    assert rej.json()["workflow"]["state"] == WorkflowState.AWAITING_APPROVAL
    assert len(writer.calls) == 2

    # 5. Stale version -> 409 Conflict
    stale = client.post(
        f"/api/stories/{sid}/episodes/1/approve",
        json={"expected_version": 1, "idempotency_key": _key()},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "VERSION_CONFLICT"

    # 6. Approve episode 1 (and replay idempotently)
    current_ver = rej.json()["workflow"]["version"]
    app_key = _key()
    app1 = client.post(
        f"/api/stories/{sid}/episodes/1/approve",
        json={"expected_version": current_ver, "idempotency_key": app_key},
    )
    app1_replay = client.post(
        f"/api/stories/{sid}/episodes/1/approve",
        json={"expected_version": current_ver, "idempotency_key": app_key},
    )
    assert app1.status_code == 200 and app1_replay.status_code == 200
    assert app1.json()["workflow"]["state"] == WorkflowState.COMPLETED

    # 7. Generate & approve episode 2, then retroactive edit on episode 1 flags 2 DIRTY
    gen2 = client.post(f"/api/stories/{sid}/episodes/2/generate", json={"idempotency_key": _key()})
    assert gen2.status_code == 200
    app2 = client.post(
        f"/api/stories/{sid}/episodes/2/approve",
        json={"expected_version": gen2.json()["workflow"]["version"], "idempotency_key": _key()},
    )
    assert app2.status_code == 200

    ep1 = client.get(f"/api/stories/{sid}/episodes/1").json()["episode"]
    retro = client.put(
        f"/api/stories/{sid}/episodes/1",
        json={
            "expected_version": ep1["version"],
            "idempotency_key": _key(),
            "content": "Manually revised episode one prose here.",
        },
    )
    assert retro.status_code == 200
    assert retro.json()["dirty_episodes"] == [2]

    episodes = client.get(f"/api/stories/{sid}/episodes").json()
    assert [e["status"] for e in episodes] == ["APPROVED", "DIRTY"]

    # 8. Memory, directives, workflows, evaluations
    mem = client.get(f"/api/stories/{sid}/memory")
    assert mem.status_code == 200
    assert any("footsteps" in d["text"] for d in mem.json()["directives"])

    new_dir = client.post(
        f"/api/stories/{sid}/directives",
        json={"text": "Keep Mara suspicious", "expires_after_ep": 4},
    )
    assert new_dir.status_code == 201
    assert len(client.get(f"/api/stories/{sid}/workflows").json()) >= 3
    assert len(client.get(f"/api/stories/{sid}/evaluations").json()) >= 2

    # 9. Markdown export
    exp = client.get(f"/api/stories/{sid}/export")
    assert exp.status_code == 200
    assert exp.headers["content-type"].startswith("text/markdown")
    assert "# Night Shift" in exp.text
    assert "**Premise:** A haunted route" in exp.text
    assert "## Episode 1:" in exp.text
    assert "Manually revised episode one prose here." in exp.text


def test_models_config_health_and_503_when_ollama_offline(engine, factory, settings):
    # Online health + config
    client, *_ = _make_client(engine, factory, settings)
    cfg = client.get("/api/models/config")
    assert cfg.status_code == 200
    assert cfg.json()["writer_model"] == "qwen2.5:7b"

    ok_health = client.get("/api/models/health")
    assert ok_health.status_code == 200
    assert ok_health.json()["ready"] is True

    # Offline Ollama -> 503 on /api/models/health and on generation
    def offline(_req):
        raise httpx.ConnectError("connection refused")

    failing_writer = FakeWriter(
        script=[ProviderUnavailableError("Cannot reach Ollama at http://localhost:11434. Start it with `ollama serve`.")]
        * 5
    )
    offline_client, *_ = _make_client(
        engine, factory, settings, writer=failing_writer, health_handler=offline
    )
    bad_health = offline_client.get("/api/models/health")
    assert bad_health.status_code == 503
    assert bad_health.json()["reachable"] is False

    sid = offline_client.post("/api/stories", json={"premise": "Offline test"}).json()["id"]
    offline_client.post(f"/api/stories/{sid}/plan", json={"idempotency_key": _key()})
    offline_client.post(
        f"/api/stories/{sid}/arc/decision",
        json={"decision": "APPROVED", "idempotency_key": _key()},
    )

    gen = offline_client.post(
        f"/api/stories/{sid}/episodes/1/generate",
        json={"idempotency_key": _key()},
    )
    assert gen.status_code == 503
    assert gen.json()["code"] == "OLLAMA_UNAVAILABLE"


def test_tracing_gracefully_noops_when_jaeger_is_offline(engine, factory, settings):
    settings_with_dead_jaeger = settings.model_copy(
        update={"otel_exporter_otlp_endpoint": "http://127.0.0.1:1"}
    )
    client, *_ = _make_client(
        engine, factory, settings_with_dead_jaeger, enable_tracing=True
    )
    setup_tracing(engine=engine, settings=settings_with_dead_jaeger)

    sid = client.post("/api/stories", json={"premise": "Tracing test"}).json()["id"]
    assert client.post(f"/api/stories/{sid}/plan", json={"idempotency_key": _key()}).status_code == 200
    assert (
        client.post(
            f"/api/stories/{sid}/arc/decision",
            json={"decision": "APPROVED", "idempotency_key": _key()},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/stories/{sid}/episodes/1/generate",
            json={"idempotency_key": _key()},
        ).status_code
        == 200
    )
