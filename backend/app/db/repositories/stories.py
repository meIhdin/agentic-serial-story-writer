from __future__ import annotations

from sqlalchemy import select

from app.db.models import ArcBeatRow, StoryRow
from app.db.repositories.base import BaseRepository, NotFoundError
from app.schemas.domain import ArcBeat, ArcBeatCreate, Story, StoryCreate


class StoryRepository(BaseRepository):
    def create(self, data: StoryCreate) -> Story:
        row = StoryRow(**data.model_dump(exclude_none=True))
        self.session.add(row)
        self._flush()
        return Story.model_validate(row)

    def find(self, story_id: str) -> Story | None:
        row = self.session.get(StoryRow, story_id)
        return Story.model_validate(row) if row else None

    def get(self, story_id: str) -> Story:
        story = self.find(story_id)
        if story is None:
            raise NotFoundError(f"story {story_id} not found")
        return story

    def list(self) -> list[Story]:
        rows = self.session.scalars(select(StoryRow).order_by(StoryRow.created_at))
        return [Story.model_validate(r) for r in rows]

    def update_progress(
        self,
        story_id: str,
        *,
        expected_version: int | None = None,
        title: str | None = None,
        arc_approved: bool | None = None,
        current_ep_index: int | None = None,
        rolling_summary: str | None = None,
    ) -> Story:
        row = self.session.get(StoryRow, story_id)
        if row is None:
            raise NotFoundError(f"story {story_id} not found")
        self._check_version(row, expected_version)
        for field, value in (
            ("title", title),
            ("arc_approved", arc_approved),
            ("current_ep_index", current_ep_index),
            ("rolling_summary", rolling_summary),
        ):
            if value is not None:
                setattr(row, field, value)
        self._flush()
        return Story.model_validate(row)


class ArcBeatRepository(BaseRepository):
    def replace_all(self, story_id: str, beats: list[ArcBeatCreate]) -> list[ArcBeat]:
        """Make the stored outline equal `beats`: upsert by episode_num, delete the rest.
        Re-applying an identical outline changes nothing."""
        existing = {
            r.episode_num: r
            for r in self.session.scalars(select(ArcBeatRow).where(ArcBeatRow.story_id == story_id))
        }
        wanted = {b.episode_num for b in beats}
        for beat in beats:
            row = existing.get(beat.episode_num)
            if row is None:
                self.session.add(ArcBeatRow(story_id=story_id, **beat.model_dump()))
            else:
                for field, value in beat.model_dump().items():
                    setattr(row, field, value)
        for num, row in existing.items():
            if num not in wanted:
                self.session.delete(row)
        self._flush()
        return self.list(story_id)

    def upsert_many(self, story_id: str, beats: list[ArcBeatCreate]) -> list[ArcBeat]:
        """Add/update only the given beats (used to persist planner batches incrementally)."""
        existing = {
            r.episode_num: r
            for r in self.session.scalars(select(ArcBeatRow).where(ArcBeatRow.story_id == story_id))
        }
        for beat in beats:
            row = existing.get(beat.episode_num)
            if row is None:
                self.session.add(ArcBeatRow(story_id=story_id, **beat.model_dump()))
            else:
                for field, value in beat.model_dump().items():
                    setattr(row, field, value)
        self._flush()
        return self.list(story_id)

    def list(self, story_id: str) -> list[ArcBeat]:
        rows = self.session.scalars(
            select(ArcBeatRow)
            .where(ArcBeatRow.story_id == story_id)
            .order_by(ArcBeatRow.episode_num)
        )
        return [ArcBeat.model_validate(r) for r in rows]

    def get(self, story_id: str, episode_num: int) -> ArcBeat:
        row = self.session.scalar(
            select(ArcBeatRow).where(
                ArcBeatRow.story_id == story_id, ArcBeatRow.episode_num == episode_num
            )
        )
        if row is None:
            raise NotFoundError(f"arc beat {episode_num} not found for story {story_id}")
        return ArcBeat.model_validate(row)

    def update(
        self,
        story_id: str,
        episode_num: int,
        *,
        expected_version: int | None = None,
        title: str | None = None,
        core_conflict: str | None = None,
        cliffhanger_hook: str | None = None,
    ) -> ArcBeat:
        row = self.session.scalar(
            select(ArcBeatRow).where(
                ArcBeatRow.story_id == story_id, ArcBeatRow.episode_num == episode_num
            )
        )
        if row is None:
            raise NotFoundError(f"arc beat {episode_num} not found for story {story_id}")
        self._check_version(row, expected_version)
        for field, value in (
            ("title", title),
            ("core_conflict", core_conflict),
            ("cliffhanger_hook", cliffhanger_hook),
        ):
            if value is not None:
                setattr(row, field, value)
        self._flush()
        return ArcBeat.model_validate(row)
