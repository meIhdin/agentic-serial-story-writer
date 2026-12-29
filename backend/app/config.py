"""V2 settings, loaded from environment variables / `.env`."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ollama_base_url: str = "http://localhost:11434"

    # Sized for 16 GB RAM machines.
    planner_model: str = "qwen2.5:7b"
    writer_model: str = "qwen2.5:7b"
    critic_model: str = "qwen2.5:3b"
    reconciler_model: str = "qwen2.5:3b"
    summarizer_model: str = "qwen2.5:3b"

    database_url: str = "sqlite:///./story_writer.db"
    otel_exporter_otlp_endpoint: str = "http://localhost:4318"

    # Carried over from V1 (config.py): episode shape.
    episode_min_words: int = 400
    episode_max_words: int = 700


@lru_cache
def get_settings() -> Settings:
    return Settings()
