from __future__ import annotations

from sqlalchemy import select

from app.db.models import CharacterRow, DirectiveRow, PlotThreadRow
from app.db.repositories.base import BaseRepository, InvalidTransitionError, NotFoundError
from app.schemas.domain import (
    Character,
    CharacterCreate,
    Directive,
    DirectiveCreate,
    PlotThread,
    PlotThreadCreate,
)
from app.schemas.enums import (
    CharacterStatus,
    DirectiveStatus,
    ThreadStatus,
    can_transition_directive,
)


class CharacterRepository(BaseRepository):
    def _row(self, story_id: str, name: str) -> CharacterRow | None:
        return self.session.scalar(
            select(CharacterRow).where(CharacterRow.story_id == story_id, CharacterRow.name == name)
        )

    def upsert(self, story_id: str, data: CharacterCreate) -> Character:
        row = self._row(story_id, data.name)
        if row is None:
            row = CharacterRow(story_id=story_id, **data.model_dump())
            self.session.add(row)
        else:
            for field, value in data.model_dump().items():
                setattr(row, field, value)
        self._flush()
        return Character.model_validate(row)

    def list(self, story_id: str, status: CharacterStatus | None = None) -> list[Character]:
        stmt = select(CharacterRow).where(CharacterRow.story_id == story_id)
        if status is not None:
            stmt = stmt.where(CharacterRow.status == status)
        return [Character.model_validate(r) for r in self.session.scalars(stmt.order_by(CharacterRow.id))]

    def set_status(
        self,
        story_id: str,
        name: str,
        status: CharacterStatus,
        expected_version: int | None = None,
    ) -> Character:
        row = self._row(story_id, name)
        if row is None:
            raise NotFoundError(f"character {name!r} not found for story {story_id}")
        self._check_version(row, expected_version)
        row.status = status
        self._flush()
        return Character.model_validate(row)


class PlotThreadRepository(BaseRepository):
    def _row(self, story_id: str, key: str) -> PlotThreadRow | None:
        return self.session.scalar(
            select(PlotThreadRow).where(PlotThreadRow.story_id == story_id, PlotThreadRow.key == key)
        )

    def upsert(self, story_id: str, data: PlotThreadCreate) -> PlotThread:
        row = self._row(story_id, data.key)
        if row is None:
            row = PlotThreadRow(story_id=story_id, **data.model_dump())
            self.session.add(row)
        else:
            for field, value in data.model_dump().items():
                setattr(row, field, value)
        self._flush()
        return PlotThread.model_validate(row)

    def list(self, story_id: str, status: ThreadStatus | None = None) -> list[PlotThread]:
        stmt = select(PlotThreadRow).where(PlotThreadRow.story_id == story_id)
        if status is not None:
            stmt = stmt.where(PlotThreadRow.status == status)
        return [PlotThread.model_validate(r) for r in self.session.scalars(stmt.order_by(PlotThreadRow.id))]

    def resolve(
        self, story_id: str, key: str, resolved_ep: int, expected_version: int | None = None
    ) -> PlotThread:
        row = self._row(story_id, key)
        if row is None:
            raise NotFoundError(f"plot thread {key!r} not found for story {story_id}")
        self._check_version(row, expected_version)
        row.status = ThreadStatus.RESOLVED
        row.resolved_ep = resolved_ep
        self._flush()
        return PlotThread.model_validate(row)


class DirectiveRepository(BaseRepository):
    def _find_existing(self, story_id: str, data: DirectiveCreate) -> DirectiveRow | None:
        if data.id:
            row = self.session.get(DirectiveRow, data.id)
            if row is not None:
                return row
        if data.idempotency_key:
            return self.session.scalar(
                select(DirectiveRow).where(
                    DirectiveRow.story_id == story_id,
                    DirectiveRow.idempotency_key == data.idempotency_key,
                )
            )
        return None

    def create(self, story_id: str, data: DirectiveCreate) -> tuple[Directive, bool]:
        """Returns (directive, created); an existing id/idempotency_key is returned untouched."""
        existing = self._find_existing(story_id, data)
        if existing is not None:
            return Directive.model_validate(existing), False
        values = data.model_dump(exclude_none=True)
        row, created = self._insert_idempotent(
            DirectiveRow(story_id=story_id, **values),
            lambda: self._find_existing(story_id, data),
        )
        return Directive.model_validate(row), created

    def get(self, story_id: str, directive_id: str) -> Directive:
        row = self.session.get(DirectiveRow, directive_id)
        if row is None or row.story_id != story_id:
            raise NotFoundError(f"directive {directive_id} not found for story {story_id}")
        return Directive.model_validate(row)

    def list(self, story_id: str, status: DirectiveStatus | None = None) -> list[Directive]:
        stmt = select(DirectiveRow).where(DirectiveRow.story_id == story_id)
        if status is not None:
            stmt = stmt.where(DirectiveRow.status == status)
        return [
            Directive.model_validate(r)
            for r in self.session.scalars(stmt.order_by(DirectiveRow.issued_at_ep, DirectiveRow.created_at))
        ]

    def transition(
        self,
        story_id: str,
        directive_id: str,
        new_status: DirectiveStatus,
        at_ep: int | None = None,
        expected_version: int | None = None,
    ) -> Directive:
        row = self.session.get(DirectiveRow, directive_id)
        if row is None or row.story_id != story_id:
            raise NotFoundError(f"directive {directive_id} not found for story {story_id}")
        self._check_version(row, expected_version)
        if not can_transition_directive(row.status, new_status):
            raise InvalidTransitionError(f"directive {row.status} -> {new_status} is not allowed")
        row.status = new_status
        if new_status == DirectiveStatus.FULFILLED:
            row.fulfilled_at_ep = at_ep
        self._flush()
        return Directive.model_validate(row)

    def expire_due(self, story_id: str, approved_ep: int) -> list[str]:
        """Expire ACTIVE directives whose `expires_after_ep` has been reached."""
        rows = self.session.scalars(
            select(DirectiveRow).where(
                DirectiveRow.story_id == story_id,
                DirectiveRow.status == DirectiveStatus.ACTIVE,
                DirectiveRow.expires_after_ep.is_not(None),
                DirectiveRow.expires_after_ep <= approved_ep,
            )
        ).all()
        for row in rows:
            row.status = DirectiveStatus.EXPIRED
        self._flush()
        return [r.id for r in rows]
