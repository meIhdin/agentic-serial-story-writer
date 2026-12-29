"""Model configuration and live Ollama health endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.agents.provider import OllamaProvider
from app.api.deps import get_provider, get_settings_dep
from app.config import Settings
from app.schemas.api import ModelsConfigResponse, ModelsHealthResponse

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("/config", response_model=ModelsConfigResponse)
def get_models_config(settings: Settings = Depends(get_settings_dep)) -> ModelsConfigResponse:
    return ModelsConfigResponse(
        ollama_base_url=settings.ollama_base_url,
        planner_model=settings.planner_model,
        writer_model=settings.writer_model,
        critic_model=settings.critic_model,
        reconciler_model=settings.reconciler_model,
        summarizer_model=settings.summarizer_model,
        episode_min_words=settings.episode_min_words,
        episode_max_words=settings.episode_max_words,
        total_episodes=settings.total_episodes,
    )


@router.get("/health", response_model=ModelsHealthResponse)
async def get_models_health(
    response: Response,
    provider: OllamaProvider = Depends(get_provider),
) -> ModelsHealthResponse:
    st = await provider.health()
    if not st.reachable:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ModelsHealthResponse(
        ready=st.ready,
        reachable=st.reachable,
        base_url=st.base_url,
        installed_models=list(st.installed_models),
        missing=st.missing,
        message=st.message,
    )
