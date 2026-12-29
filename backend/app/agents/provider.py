"""Ollama provider: PydanticAI over Ollama's OpenAI-compatible `/v1` API.

Everything is local. There is intentionally no paid-API fallback: if Ollama or
a model is unavailable we raise a clear `LLMProviderError` and let the
workflow retry/fail, never reroute to another vendor.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import httpx

from app.config import Settings, get_settings


class AgentRole(StrEnum):
    PLANNER = "planner"
    WRITER = "writer"
    CRITIC = "critic"
    RECONCILER = "reconciler"
    SUMMARIZER = "summarizer"


# --- errors -------------------------------------------------------------------


class LLMProviderError(Exception):
    """Base class. `retryable` tells the orchestrator whether backoff-and-retry can help."""

    retryable = False
    code = "LLM_ERROR"


class ProviderUnavailableError(LLMProviderError):
    retryable = True
    code = "OLLAMA_UNAVAILABLE"


class ProviderTimeoutError(LLMProviderError):
    retryable = True
    code = "OLLAMA_TIMEOUT"


class ModelNotAvailableError(LLMProviderError):
    retryable = False  # needs `ollama pull`, backoff won't fix it
    code = "MODEL_NOT_AVAILABLE"


class ProviderHTTPError(LLMProviderError):
    code = "OLLAMA_HTTP_ERROR"

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = status_code >= 500 or status_code == 429


class LLMOutputError(LLMProviderError):
    """The model kept returning output that fails the schema/validators."""

    retryable = True
    code = "LLM_BAD_OUTPUT"


def translate_error(exc: BaseException, model_name: str, base_url: str) -> LLMProviderError:
    """Map PydanticAI / httpx / openai exceptions to our small error taxonomy."""
    from pydantic_ai.exceptions import (
        ModelConnectionError,
        ModelHTTPError,
        ModelNotFoundError,
        ModelTimeoutError,
        UnexpectedModelBehavior,
    )

    if isinstance(exc, LLMProviderError):
        return exc
    if isinstance(exc, ModelNotFoundError):
        return ModelNotAvailableError(
            f"Ollama has no model {model_name!r}. Install it with: ollama pull {model_name}"
        )
    if isinstance(exc, (ModelTimeoutError, httpx.TimeoutException, TimeoutError)):
        return ProviderTimeoutError(
            f"Ollama did not answer in time for model {model_name!r}. The model may be loading "
            "or too large for this machine; consider a smaller model or a longer timeout."
        )
    if isinstance(exc, (ModelConnectionError, httpx.TransportError)):
        return ProviderUnavailableError(
            f"Cannot reach Ollama at {base_url}. Start it with `ollama serve` "
            "(or fix OLLAMA_BASE_URL)."
        )
    if isinstance(exc, ModelHTTPError):
        return ProviderHTTPError(
            f"Ollama returned HTTP {exc.status_code} for model {model_name!r}: {exc.body}",
            exc.status_code,
        )
    if isinstance(exc, UnexpectedModelBehavior):  # includes output-retries-exceeded
        return LLMOutputError(f"Model {model_name!r} returned unusable output: {exc}")
    return LLMProviderError(f"Unexpected LLM failure for model {model_name!r}: {exc!r}")


# --- provider -----------------------------------------------------------------


@dataclass(frozen=True)
class ProviderStatus:
    reachable: bool
    base_url: str
    installed_models: tuple[str, ...] = ()
    missing: dict[str, str] = field(default_factory=dict)  # role -> model name
    message: str = ""

    @property
    def ready(self) -> bool:
        return self.reachable and not self.missing


def _model_installed(wanted: str, installed: set[str]) -> bool:
    return wanted in installed or (":" not in wanted and f"{wanted}:latest" in installed)


class OllamaProvider:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        health_transport: httpx.AsyncBaseTransport | None = None,
        clock: Any = time.monotonic,
        ready_ttl_s: float = 30.0,
    ) -> None:
        self.settings = settings or get_settings()
        self._health_transport = health_transport
        self._clock = clock
        self._ready_ttl_s = ready_ttl_s
        self._models: dict[AgentRole, Any] = {}
        self._ready_until: dict[str, float] = {}

    @property
    def base_url(self) -> str:
        return self.settings.ollama_base_url.rstrip("/")

    def model_name(self, role: AgentRole) -> str:
        return getattr(self.settings, f"{role.value}_model")

    def timeout_s(self, role: AgentRole) -> float:
        # The summarizer shares the reconciler's profile.
        key = "reconciler" if role == AgentRole.SUMMARIZER else role.value
        return getattr(self.settings, f"{key}_timeout_s")

    def build_model(self, role: AgentRole) -> Any:
        """PydanticAI model for `role`. Building it makes no network call."""
        if role not in self._models:
            from openai import AsyncOpenAI
            from pydantic_ai.models.openai import OpenAIChatModel
            from pydantic_ai.providers.ollama import OllamaProvider as PydanticOllama

            client = AsyncOpenAI(
                base_url=f"{self.base_url}/v1",
                api_key="ollama",  # Ollama ignores it; the SDK requires a value
                timeout=self.timeout_s(role),
                max_retries=0,  # retries are owned by the orchestrator, with backoff + jitter
            )
            self._models[role] = OpenAIChatModel(
                self.model_name(role), provider=PydanticOllama(openai_client=client)
            )
        return self._models[role]

    async def health(self, roles: tuple[AgentRole, ...] = tuple(AgentRole)) -> ProviderStatus:
        wanted = {r.value: self.model_name(r) for r in roles}
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.ollama_health_timeout_s, transport=self._health_transport
            ) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                installed = {m["name"] for m in response.json().get("models", [])}
        except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as exc:
            return ProviderStatus(
                reachable=False,
                base_url=self.base_url,
                message=f"Cannot reach Ollama at {self.base_url} ({type(exc).__name__}). "
                "Start it with `ollama serve`.",
            )
        missing = {r: m for r, m in wanted.items() if not _model_installed(m, installed)}
        message = (
            "Ollama is ready."
            if not missing
            else "Missing models: "
            + ", ".join(f"{m} (run: ollama pull {m})" for m in sorted(set(missing.values())))
        )
        return ProviderStatus(True, self.base_url, tuple(sorted(installed)), missing, message)

    async def ensure_ready(self, role: AgentRole) -> None:
        """Fail fast and clearly (instead of waiting out a long timeout) when Ollama is down
        or the role's model isn't installed. Successful checks are cached briefly."""
        model = self.model_name(role)
        if self._ready_until.get(model, 0.0) > self._clock():
            return
        status = await self.health((role,))
        if not status.reachable:
            raise ProviderUnavailableError(status.message)
        if status.missing:
            raise ModelNotAvailableError(
                f"Model {model!r} (needed by the {role.value} agent) is not installed. "
                f"Run: ollama pull {model}"
            )
        self._ready_until[model] = self._clock() + self._ready_ttl_s
