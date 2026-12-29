from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.config import Settings
from app.db.repositories import StoryRepository
from app.db.session import make_engine, make_session_factory, session_scope
from app.schemas import StoryCreate

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    eng = make_engine(url)
    yield eng
    eng.dispose()


@pytest.fixture
def factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def story_id(factory):
    with session_scope(factory) as s:
        return StoryRepository(s).create(StoryCreate(premise="p")).id


@pytest.fixture
def settings() -> Settings:
    """Small, fast limits so fake episodes can be a few words long."""
    return Settings(
        _env_file=None,
        total_episodes=5,
        planner_batch_size=2,
        episode_min_words=5,
        episode_max_words=20,
        max_auto_retries=1,
        llm_max_attempts=3,
        llm_backoff_base_s=1.0,
        llm_backoff_max_s=4.0,
    )
