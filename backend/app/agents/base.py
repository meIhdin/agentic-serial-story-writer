from __future__ import annotations

import time
from typing import Any

from opentelemetry.trace import Status, StatusCode

from app.agents.provider import AgentRole, OllamaProvider, translate_error
from app.config import Settings, get_settings
from app.observability.tracing import current_workflow_id, get_tracer


class BaseAgent:
    """Shared plumbing: model selection, readiness check, error translation.

    Pass `model` (e.g. PydanticAI's FunctionModel/TestModel) to run fully
    offline; otherwise the role's Ollama model is used.
    """

    role: AgentRole

    def __init__(
        self,
        *,
        provider: OllamaProvider | None = None,
        model: Any | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._explicit_model = model
        self.provider = None if model is not None else (provider or OllamaProvider(self.settings))

    def _model(self) -> Any:
        if self._explicit_model is not None:
            return self._explicit_model
        assert self.provider is not None
        return self.provider.build_model(self.role)

    @property
    def model_name(self) -> str:
        if self.provider is not None:
            return self.provider.model_name(self.role)
        return str(getattr(self._explicit_model, "model_name", "test-model"))

    async def _run(self, agent: Any, prompt: str, **kwargs: Any) -> Any:
        base_url = self.provider.base_url if self.provider else "(offline model)"
        tracer = get_tracer(__name__)
        start = time.perf_counter()
        with tracer.start_as_current_span(f"agent.{self.role.value}") as span:
            span.set_attribute("agent_name", self.role.value)
            span.set_attribute("model_name", self.model_name)
            if (wf_id := current_workflow_id.get()) is not None:
                span.set_attribute("workflow_id", wf_id)
            try:
                if self.provider is not None:
                    await self.provider.ensure_ready(self.role)
                result = await agent.run(prompt, **kwargs)
                span.set_attribute("status", "ok")
                return result
            except Exception as exc:  # translated to our retryable / non-retryable taxonomy
                translated = translate_error(exc, self.model_name, base_url)
                err_type = type(translated).__name__
                span.set_attribute("status", "error")
                span.set_attribute("error.type", err_type)
                span.set_status(Status(StatusCode.ERROR, err_type))
                raise translated from exc
            finally:
                span.set_attribute("duration_ms", round((time.perf_counter() - start) * 1000, 2))
