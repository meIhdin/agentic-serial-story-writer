"""Exception -> HTTP status mapping for the FastAPI layer."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.agents.provider import (
    LLMProviderError,
    ModelNotAvailableError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.db.repositories import (
    ConcurrentModificationError,
    InvalidTransitionError,
    NotFoundError,
)
from app.schemas.api import ErrorResponse
from app.schemas.domain import WorkflowExecution
from app.schemas.enums import WorkflowState
from app.services.errors import PreconditionError, WorkflowConflictError


def _json_error(status_code: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=ErrorResponse(code=code, detail=detail).model_dump(),
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(NotFoundError)
    async def _not_found(_req: Request, exc: NotFoundError) -> JSONResponse:
        return _json_error(404, exc.code, str(exc))

    @app.exception_handler(ConcurrentModificationError)
    @app.exception_handler(InvalidTransitionError)
    @app.exception_handler(WorkflowConflictError)
    @app.exception_handler(PreconditionError)
    async def _conflict(_req: Request, exc: Exception) -> JSONResponse:
        code = getattr(exc, "code", "CONFLICT")
        return _json_error(409, code, str(exc))

    @app.exception_handler(ProviderUnavailableError)
    @app.exception_handler(ProviderTimeoutError)
    @app.exception_handler(ModelNotAvailableError)
    async def _ollama_unavailable(_req: Request, exc: LLMProviderError) -> JSONResponse:
        return _json_error(503, exc.code, str(exc))

    @app.exception_handler(LLMProviderError)
    async def _llm_error(_req: Request, exc: LLMProviderError) -> JSONResponse:
        return _json_error(503 if exc.retryable else 502, exc.code, str(exc))


_OLLAMA_UNAVAILABLE_MARKERS = (
    "Cannot reach Ollama",
    "ollama serve",
    "ollama pull",
    "not installed",
    "did not answer in time",
)


def raise_if_provider_failed(wf: WorkflowExecution) -> None:
    """When an engine run ends in FAILED due to Ollama being offline/missing/timed out,
    surface a 503 ProviderUnavailableError to HTTP callers (while keeping FAILED in DB)."""
    if wf.state != WorkflowState.FAILED or not wf.last_error:
        return
    err = wf.last_error
    if any(marker in err for marker in _OLLAMA_UNAVAILABLE_MARKERS):
        raise ProviderUnavailableError(err)
