"""Shared repository plumbing: errors, optimistic locking, idempotent inserts.

Repositories take a `Session`, flush but never commit (the caller's unit of
work does), and return Pydantic schemas rather than ORM rows.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

RowT = TypeVar("RowT")


class RepositoryError(Exception):
    code = "REPOSITORY_ERROR"


class NotFoundError(RepositoryError):
    code = "NOT_FOUND"


class ConcurrentModificationError(RepositoryError):
    """The row changed since the caller read it (stale `version`)."""

    code = "VERSION_CONFLICT"


class InvalidTransitionError(RepositoryError):
    code = "INVALID_TRANSITION"


class BaseRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def _check_version(row: object, expected_version: int | None) -> None:
        current = getattr(row, "version")
        if expected_version is not None and current != expected_version:
            raise ConcurrentModificationError(
                f"{type(row).__name__} is at version {current}, expected {expected_version}"
            )

    def _flush(self) -> None:
        try:
            self.session.flush()
        except StaleDataError as exc:  # concurrent writer won the UPDATE
            raise ConcurrentModificationError(str(exc)) from exc

    def _insert_idempotent(
        self, row: RowT, find_existing: Callable[[], RowT | None]
    ) -> tuple[RowT, bool]:
        """Insert `row`; if a unique constraint rejects it and `find_existing`
        locates the conflicting row, return that instead. Returns (row, inserted)."""
        try:
            with self.session.begin_nested():
                self.session.add(row)
                self.session.flush()
            return row, True
        except IntegrityError:
            existing = find_existing()
            if existing is None:
                raise
            return existing, False
