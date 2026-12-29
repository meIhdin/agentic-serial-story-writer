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

    # Carried over from V1 (config.py): episode shape and memory budget.
    total_episodes: int = 200
    episode_min_words: int = 400
    episode_max_words: int = 700
    rolling_summary_max_words: int = 250
    # Ceiling for the assembled Tier 1-5 writer context. Run Ollama with a
    # context window comfortably above this (e.g. OLLAMA_CONTEXT_LENGTH=8192).
    max_context_tokens: int = 3500

    # Ollama request timeouts (seconds) per agent. Local 7B generation is slow.
    planner_timeout_s: float = 600.0
    writer_timeout_s: float = 300.0
    critic_timeout_s: float = 120.0
    reconciler_timeout_s: float = 120.0
    ollama_health_timeout_s: float = 3.0

    # Planner emits the outline in batches; one 200-beat JSON is too much for a 7B model.
    planner_batch_size: int = 20

    # Workflow resilience.
    max_auto_retries: int = 1  # guard/critic-triggered rewrites per approval cycle (V1: 1)
    llm_max_attempts: int = 4  # transient provider errors per call
    llm_backoff_base_s: float = 2.0
    llm_backoff_max_s: float = 30.0

    # Repetition guard thresholds (see app/evals/guards.py).
    repetition_ngram_size: int = 5
    repetition_max_overlap: float = 0.12
    # Calibrated on V1's 15 real episodes: genuine echoes of the previous ending were
    # 18-27 words; incidental shared phrasing was <=13.
    repetition_max_verbatim_run: int = 15
    repetition_max_similarity: float = 0.5


@lru_cache
def get_settings() -> Settings:
    return Settings()
