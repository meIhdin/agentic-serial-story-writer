from __future__ import annotations

from typing import Any

from app.agents.provider import AgentRole, OllamaProvider, translate_error
from app.config import Settings, get_settings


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
        try:
            if self.provider is not None:
                await self.provider.ensure_ready(self.role)
            return await agent.run(prompt, **kwargs)
        except Exception as exc:  # translated to our retryable / non-retryable taxonomy
            raise translate_error(exc, self.model_name, base_url) from exc
