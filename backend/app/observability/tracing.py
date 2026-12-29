"""OpenTelemetry + OTLP/HTTP (Jaeger) wiring.

Designed to gracefully no-op when Jaeger is offline or `OTEL_EXPORTER_OTLP_ENDPOINT`
is unset, so local dev and tests never fail or hang because a collector isn't running.
"""
from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from sqlalchemy import Engine

from app.config import Settings, get_settings

log = logging.getLogger(__name__)

# Propagates workflow_id into agent spans without changing every agent signature.
current_workflow_id: ContextVar[str | None] = ContextVar("current_workflow_id", default=None)

_provider_configured = False
_instrumented_engines: set[int] = set()


class _SafeOTLPSpanExporter(SpanExporter):
    """Wraps OTLPSpanExporter so an unreachable Jaeger instance never crashes or
    spams logs during local development or tests."""

    def __init__(self, endpoint: str) -> None:
        traces_url = endpoint.rstrip("/")
        if not traces_url.endswith("/v1/traces"):
            traces_url = f"{traces_url}/v1/traces"
        self._delegate = OTLPSpanExporter(endpoint=traces_url, timeout=2.0)

    def export(self, spans: Any) -> SpanExportResult:
        try:
            return self._delegate.export(spans)
        except Exception as exc:  # pragma: no cover - collector offline
            log.debug("OTLP span export skipped (collector unavailable): %s", exc)
            return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        try:
            self._delegate.shutdown()
        except Exception:  # pragma: no cover
            pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            return self._delegate.force_flush(timeout_millis=min(timeout_millis, 1000))
        except Exception:  # pragma: no cover
            return False


def get_tracer(name: str = "serial-story-writer") -> trace.Tracer:
    return trace.get_tracer(name)


def setup_tracing(
    *,
    app: Any | None = None,
    engine: Engine | None = None,
    settings: Settings | None = None,
) -> TracerProvider:
    """Configure global OTel TracerProvider once and instrument FastAPI + SQLAlchemy."""
    global _provider_configured
    settings = settings or get_settings()

    if not _provider_configured:
        resource = Resource.create({"service.name": "serial-story-writer", "service.version": "2.0.0"})
        provider = TracerProvider(resource=resource)
        endpoint = (settings.otel_exporter_otlp_endpoint or "").strip()
        if endpoint:
            try:
                exporter = _SafeOTLPSpanExporter(endpoint)
                provider.add_span_processor(
                    BatchSpanProcessor(exporter, export_timeout_millis=2000)
                )
            except Exception as exc:  # pragma: no cover
                log.warning("Could not initialize OTLP exporter (%s); tracing will no-op.", exc)
        trace.set_tracer_provider(provider)
        _provider_configured = True

    if app is not None and not getattr(app.state, "_otel_instrumented", False):
        try:
            FastAPIInstrumentor.instrument_app(app)
            app.state._otel_instrumented = True
        except Exception as exc:  # pragma: no cover
            log.warning("FastAPI OTel instrumentation skipped: %s", exc)

    if engine is not None and id(engine) not in _instrumented_engines:
        try:
            SQLAlchemyInstrumentor().instrument(engine=engine)
            _instrumented_engines.add(id(engine))
        except Exception as exc:  # pragma: no cover
            log.warning("SQLAlchemy OTel instrumentation skipped: %s", exc)

    return trace.get_tracer_provider()  # type: ignore[return-value]
