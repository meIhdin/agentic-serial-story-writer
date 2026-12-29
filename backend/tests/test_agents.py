"""Agents and provider, exercised with PydanticAI's FunctionModel and httpx mock
transports: no Ollama, no network, no LLM."""
from __future__ import annotations

import json

import httpx
import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from app.agents.critic import CriticAgent, CriticInput
from app.agents.memory import MemorySnapshot, assemble_writer_context
from app.agents.planner import PlannerAgent, PlannerInput, act_for
from app.agents.provider import (
    AgentRole,
    LLMOutputError,
    ModelNotAvailableError,
    OllamaProvider,
    ProviderTimeoutError,
    ProviderUnavailableError,
    translate_error,
)
from app.agents.reconciler import ReconcilerAgent, ReconcilerInput
from app.agents.writer import WriterAgent, extract_cliffhanger
from app.config import Settings
from app.schemas import ArcBeatCreate, CharacterCreate, PlotThreadCreate

BEAT = ArcBeatCreate(episode_num=2, title="T", core_conflict="c", cliffhanger_hook="h")


class Directive:
    def __init__(self, id: str, text: str) -> None:
        self.id, self.text = id, text


def model_returning(*payloads: str, seen: list | None = None) -> FunctionModel:
    queue = list(payloads)

    def respond(messages, info):
        if seen is not None:
            seen.append(" ".join(str(p.content) for m in messages for p in m.parts if hasattr(p, "content")))
        return ModelResponse(parts=[TextPart(queue.pop(0) if len(queue) > 1 else queue[0])])

    return FunctionModel(respond)


async def test_writer_returns_clean_prose_with_derived_facts(settings):
    raw = "```\nThe door opened. Alex froze. Someone breathed behind him!\n```"
    writer = WriterAgent(model=model_returning(raw), settings=settings)
    ctx = assemble_writer_context(
        MemorySnapshot(beat=BEAT, characters=[], open_threads=[]), settings=settings
    )
    out = await writer.write(ctx, 2)
    assert out.content == "The door opened. Alex froze. Someone breathed behind him!"
    assert out.word_count == 9 and out.cliffhanger == "Someone breathed behind him!"
    assert extract_cliffhanger("One. Two? Three") == "Three"


async def test_writer_prompt_carries_the_v1_rules_and_rewrite_feedback(settings):
    seen: list[str] = []
    writer = WriterAgent(model=model_returning("A new draft.", seen=seen), settings=settings)
    ctx = assemble_writer_context(MemorySnapshot(beat=BEAT, characters=[], open_threads=[]), settings=settings)
    await writer.rewrite(ctx, 2, "old draft text", "Cut at least 6 words")
    prompt = seen[0]
    assert "NEVER re-narrate" in prompt and "cliffhanger" in prompt  # V1 system prompt ported
    assert "old draft text" in prompt and "Cut at least 6 words" in prompt


async def test_critic_parses_structured_output_and_overrides_contradictory_pass(settings):
    verdict = json.dumps(
        {"passed": True, "hook_ok": True, "repetition_violations": ["replays the death scene"]}
    )
    critic = CriticAgent(model=model_returning(verdict), settings=settings)
    result = await critic.review(
        CriticInput(draft="d", beat=BEAT, characters=[CharacterCreate(name="A", role="r")], open_threads=[])
    )
    assert result.passed is False  # a pass that lists a repetition violation is not a pass
    assert result.repetition_violations == ["replays the death scene"]


async def test_critic_retries_invalid_json_then_gives_up_as_output_error(settings):
    critic = CriticAgent(model=model_returning("not json at all"), settings=settings)
    with pytest.raises(LLMOutputError):
        await critic.review(CriticInput(draft="d", beat=BEAT, characters=[], open_threads=[]))


async def test_reconciler_reports_fulfilled_directives_and_drops_hallucinated_ids(settings):
    seen: list[str] = []
    payload = json.dumps(
        {
            "episode_summary": "Vikram dies.",
            "updated_rolling_summary": "word " * 10,
            "fulfilled_directive_ids": ["d-real", "d-made-up"],
            "resolved_thread_keys": ["T1", "T99"],
        }
    )
    agent = ReconcilerAgent(model=model_returning(payload, seen=seen), settings=settings)
    out = await agent.reconcile(
        ReconcilerInput(
            episode_content="Vikram died.", episode_num=10,
            characters=[], previous_rolling_summary="",
            open_threads=[PlotThreadCreate(key="T1", description="x", introduced_ep=1)],
            active_directives=[Directive("d-real", "Kill off Vikram")],
        )
    )
    assert out.fulfilled_directive_ids == ["d-real"]
    assert out.resolved_thread_keys == ["T1"]
    assert "[d-real] Kill off Vikram" in seen[0]  # the model is shown ids to report back


async def test_reconciler_asks_model_to_shorten_long_summaries(settings):
    long = json.dumps({"episode_summary": "s", "updated_rolling_summary": "w " * 400})
    ok = json.dumps({"episode_summary": "s", "updated_rolling_summary": "w " * 50})
    seen: list[str] = []
    agent = ReconcilerAgent(model=model_returning(long, ok, seen=seen), settings=settings)
    out = await agent.reconcile(
        ReconcilerInput("e", 1, [], [], "", [])
    )
    assert len(out.updated_rolling_summary.split()) == 50 and len(seen) == 2


async def test_planner_enforces_beat_numbering_with_retry_and_sets_acts(settings):
    def beats(nums):
        return [{"episode_num": n, "title": f"t{n}", "core_conflict": "c", "cliffhanger_hook": "h", "act": 1} for n in nums]

    wrong = json.dumps({"beats": beats([1, 2, 3])})
    right = json.dumps(
        {"opening_characters": [{"name": "Alex", "role": "hero"}],
         "opening_threads": [{"id": "T1", "description": "d", "introduced_ep": 1}],  # model used "id"
         "beats": beats([1, 2])}
    )
    seen: list[str] = []
    planner = PlannerAgent(model=model_returning(wrong, right, seen=seen), settings=settings)
    batch = await planner.plan_batch(PlannerInput("a premise", 5, 1, 2))
    assert [b.episode_num for b in batch.beats] == [1, 2] and len(seen) == 2
    assert batch.opening_threads[0].key == "T1"
    assert [b.act for b in batch.beats] == [act_for(1, 5), act_for(2, 5)]
    assert act_for(1, 200) == 1 and act_for(200, 200) == 4


# --- provider ---------------------------------------------------------------------------


def provider(handler, **kw) -> OllamaProvider:
    s = Settings(_env_file=None, ollama_base_url="http://ollama.test", **kw)
    return OllamaProvider(s, health_transport=httpx.MockTransport(handler))


def tags(*names: str):
    return lambda request: httpx.Response(200, json={"models": [{"name": n} for n in names]})


async def test_ensure_ready_ok_and_cached():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return tags("qwen2.5:7b")(request)

    p = provider(handler)
    await p.ensure_ready(AgentRole.WRITER)
    await p.ensure_ready(AgentRole.WRITER)
    assert calls == 1


async def test_clear_error_when_ollama_is_offline():
    def down(request):
        raise httpx.ConnectError("refused")

    p = provider(down)
    status = await p.health()
    assert not status.reachable and "ollama serve" in status.message
    writer = WriterAgent(provider=p, settings=p.settings)
    ctx = assemble_writer_context(MemorySnapshot(beat=BEAT, characters=[], open_threads=[]), settings=p.settings)
    with pytest.raises(ProviderUnavailableError) as err:
        await writer.write(ctx, 1)  # fails fast in the readiness check, no generation attempted
    assert err.value.retryable and "ollama serve" in str(err.value)


async def test_clear_error_when_model_is_not_pulled():
    p = provider(tags("qwen2.5:3b"))  # writer's qwen2.5:7b is missing
    status = await p.health()
    assert status.reachable and not status.ready
    assert {"planner", "writer"} <= set(status.missing)
    writer = WriterAgent(provider=p, settings=p.settings)
    ctx = assemble_writer_context(MemorySnapshot(beat=BEAT, characters=[], open_threads=[]), settings=p.settings)
    with pytest.raises(ModelNotAvailableError) as err:
        await writer.write(ctx, 1)
    assert "ollama pull qwen2.5:7b" in str(err.value) and not err.value.retryable


def test_untagged_model_names_match_latest_and_provider_has_no_paid_fallback():
    from app.agents.provider import _model_installed

    assert _model_installed("llama3", {"llama3:latest"})
    p = provider(tags())
    assert p.base_url == "http://ollama.test"  # everything routes to the configured Ollama only
    assert p.model_name(AgentRole.CRITIC) == "qwen2.5:3b"


def test_provider_errors_are_translated():
    import httpx as hx
    from pydantic_ai.exceptions import ModelConnectionError, ModelNotFoundError, ModelTimeoutError

    assert isinstance(translate_error(ModelTimeoutError("t", "m"), "m", "u"), ProviderTimeoutError)
    assert isinstance(translate_error(ModelConnectionError("c", "m"), "m", "u"), ProviderUnavailableError)
    assert isinstance(translate_error(hx.ConnectError("x"), "m", "u"), ProviderUnavailableError)
    not_found = translate_error(ModelNotFoundError("m", "model not found"), "m", "u")
    assert isinstance(not_found, ModelNotAvailableError)


@pytest.fixture
def stub_ollama():
    """A throwaway local HTTP server standing in for Ollama's /v1/chat/completions."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))  # drain, like a real server
            if self.server.mode == "404":
                body = json.dumps({"error": {"message": 'model "qwen2.5:7b" not found, try pulling it first',
                                             "type": "api_error", "param": None, "code": None}}).encode()
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                time.sleep(1)  # longer than the client timeout

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


async def _write_via_stub(stub, mode: str):
    stub.mode = mode
    s = Settings(_env_file=None, ollama_base_url=f"http://127.0.0.1:{stub.server_address[1]}", writer_timeout_s=0.3)
    p = OllamaProvider(s, health_transport=httpx.MockTransport(tags("qwen2.5:7b")))
    ctx = assemble_writer_context(MemorySnapshot(beat=BEAT, characters=[], open_threads=[]), settings=s)
    return await WriterAgent(provider=p, settings=s).write(ctx, 1)


async def test_real_provider_path_maps_404_to_model_not_available(stub_ollama):
    with pytest.raises(ModelNotAvailableError) as err:
        await _write_via_stub(stub_ollama, "404")
    assert "ollama pull qwen2.5:7b" in str(err.value)


async def test_real_provider_path_enforces_request_timeout(stub_ollama):
    with pytest.raises(ProviderTimeoutError) as err:
        await _write_via_stub(stub_ollama, "hang")
    assert err.value.retryable
