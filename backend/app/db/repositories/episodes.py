from __future__ import annotations

from sqlalchemy import select

from app.db.models import EpisodeRow
from app.db.repositories.base import BaseRepository, NotFoundError
from app.schemas.domain import Episode, EpisodeCreate
from app.schemas.enums import EpisodeStatus


class EpisodeRepository(BaseRepository):
    def _row(self, story_id: str, episode_num: int) -> EpisodeRow | None:
        return self.session.scalar(
            select(EpisodeRow).where(
                EpisodeRow.story_id == story_id, EpisodeRow.episode_num == episode_num
            )
        )

    def _require(self, story_id: str, episode_num: int) -> EpisodeRow:
        row = self._row(story_id, episode_num)
        if row is None:
            raise NotFoundError(f"episode {episode_num} not found for story {story_id}")
        return row

    def save_draft(
        self,
        story_id: str,
        data: EpisodeCreate,
        idempotency_key: str | None = None,
        expected_version: int | None = None,
    ) -> tuple[Episode, bool]:
        """Insert the episode, or overwrite it in place (regeneration).

        Returns (episode, applied). Replaying the key of the latest write is a
        no-op (applied=False), which is what stops duplicate generation."""
        if idempotency_key:
            replay = self.session.scalar(
                select(EpisodeRow).where(
                    EpisodeRow.story_id == story_id,
                    EpisodeRow.idempotency_key == idempotency_key,
                )
            )
            if replay is not None:
                return Episode.model_validate(replay), False

        values = data.model_dump(exclude={"episode_num", "created_at"})
        row = self._row(story_id, data.episode_num)
        if row is None:
            extra = {"created_at": data.created_at} if data.created_at else {}
            row = EpisodeRow(
                story_id=story_id,
                episode_num=data.episode_num,
                idempotency_key=idempotency_key,
                **values,
                **extra,
            )
            self.session.add(row)
        else:
            self._check_version(row, expected_version)
            for field, value in values.items():
                setattr(row, field, value)
            row.idempotency_key = idempotency_key
        self._flush()
        return Episode.model_validate(row), True

    def find(self, story_id: str, episode_num: int) -> Episode | None:
        row = self._row(story_id, episode_num)
        return Episode.model_validate(row) if row else None

    def get(self, story_id: str, episode_num: int) -> Episode:
        return Episode.model_validate(self._require(story_id, episode_num))

    def list(self, story_id: str, status: EpisodeStatus | None = None) -> list[Episode]:
        stmt = select(EpisodeRow).where(EpisodeRow.story_id == story_id)
        if status is not None:
            stmt = stmt.where(EpisodeRow.status == status)
        return [
            Episode.model_validate(r)
            for r in self.session.scalars(stmt.order_by(EpisodeRow.episode_num))
        ]

    def set_status(
        self,
        story_id: str,
        episode_num: int,
        status: EpisodeStatus,
        expected_version: int | None = None,
    ) -> Episode:
        row = self._require(story_id, episode_num)
        self._check_version(row, expected_version)
        row.status = status
        self._flush()
        return Episode.model_validate(row)

    def update_content(
        self,
        story_id: str,
        episode_num: int,
        content: str,
        expected_version: int,
        idempotency_key: str | None = None,
    ) -> Episode:
        """Human text replacement. Replaying a key already applied is a no-op."""
        row = self._require(story_id, episode_num)
        if idempotency_key and row.idempotency_key == idempotency_key:
            return Episode.model_validate(row)
        self._check_version(row, expected_version)
        row.content = content
        row.word_count = len(content.split())
        row.idempotency_key = idempotency_key
        self._flush()
        return Episode.model_validate(row)

    def set_summary(self, story_id: str, episode_num: int, summary: str) -> Episode:
        row = self._require(story_id, episode_num)
        row.summary = summary
        self._flush()
        return Episode.model_validate(row)

    def mark_downstream_dirty(self, story_id: str, after_episode_num: int) -> list[int]:
        """APPROVED episodes after an edited one become DIRTY (never auto-regenerated)."""
        rows = self.session.scalars(
            select(EpisodeRow)
            .where(
                EpisodeRow.story_id == story_id,
                EpisodeRow.episode_num > after_episode_num,
                EpisodeRow.status == EpisodeStatus.APPROVED,
            )
            .order_by(EpisodeRow.episode_num)
        ).all()
        for row in rows:
            row.status = EpisodeStatus.DIRTY
        self._flush()
        return [r.episode_num for r in rows]
