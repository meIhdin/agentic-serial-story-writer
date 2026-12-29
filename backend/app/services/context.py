"""Reads canon from the database into the agents' memory snapshot."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.memory import MemorySnapshot
from app.db.repositories import (
    ArcBeatRepository,
    CharacterRepository,
    DirectiveRepository,
    EpisodeRepository,
    NotFoundError,
    PlotThreadRepository,
    StoryRepository,
)
from app.schemas.enums import DirectiveStatus, ThreadStatus
from app.services.errors import PreconditionError


def load_memory_snapshot(session: Session, story_id: str, episode_num: int) -> MemorySnapshot:
    story = StoryRepository(session).get(story_id)
    try:
        beat = ArcBeatRepository(session).get(story_id, episode_num)
    except NotFoundError as exc:
        raise PreconditionError(f"No arc beat for episode {episode_num}; plan and approve the arc first.") from exc
    previous = EpisodeRepository(session).find(story_id, episode_num - 1) if episode_num > 1 else None
    return MemorySnapshot(
        beat=beat,
        characters=CharacterRepository(session).list(story_id),
        open_threads=PlotThreadRepository(session).list(story_id, ThreadStatus.OPEN),
        previous_episode_text=previous.content if previous else "",
        rolling_summary=story.rolling_summary,
        active_directives=DirectiveRepository(session).list(story_id, DirectiveStatus.ACTIVE),
    )
