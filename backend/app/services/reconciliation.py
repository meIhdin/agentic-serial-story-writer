"""Applies a Reconciler result to canon in the caller's transaction.

This is the only code path (besides human approval) that mutates canon, which is
what keeps failed/rejected drafts from ever corrupting approved state.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.db.repositories import (
    CharacterRepository,
    DirectiveRepository,
    EpisodeRepository,
    NotFoundError,
    PlotThreadRepository,
    StoryRepository,
)
from app.schemas.agents import ReconcilerOutput
from app.schemas.domain import Character, CharacterCreate, PlotThreadCreate
from app.schemas.enums import DirectiveStatus, ThreadStatus


@dataclass
class ReconcileReport:
    characters_updated: list[str] = field(default_factory=list)
    threads_added: list[str] = field(default_factory=list)
    threads_resolved: list[str] = field(default_factory=list)
    directives_fulfilled: list[str] = field(default_factory=list)
    directives_expired: list[str] = field(default_factory=list)

    def as_payload(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self.__dict__.items()}


def merge_character(existing: Character | None, update: CharacterCreate) -> CharacterCreate:
    """The model returns partial records; never let it erase known secrets/relationships."""
    if existing is None:
        return update
    return CharacterCreate(
        name=existing.name,
        role=update.role or existing.role,
        status=update.status,
        last_known_location=update.last_known_location
        if update.last_known_location != "unknown"
        else existing.last_known_location,
        known_secrets=list(dict.fromkeys([*existing.known_secrets, *update.known_secrets])),
        relationships={**existing.relationships, **update.relationships},
    )


def _next_thread_key(existing: set[str]) -> str:
    numbers = [int(m.group(1)) for k in existing if (m := re.fullmatch(r"T(\d+)", k))]
    return f"T{max(numbers, default=0) + 1}"


def apply_reconciliation(
    session: Session, story_id: str, episode_num: int, out: ReconcilerOutput
) -> ReconcileReport:
    report = ReconcileReport()

    characters = CharacterRepository(session)
    by_name = {c.name: c for c in characters.list(story_id)}
    for update in out.character_updates:
        merged = merge_character(by_name.get(update.name), update)
        characters.upsert(story_id, merged)
        report.characters_updated.append(update.name)

    threads = PlotThreadRepository(session)
    existing = {t.key: t for t in threads.list(story_id)}
    for new in out.new_threads:
        key = new.key if new.key not in existing else _next_thread_key(set(existing))
        created = threads.upsert(
            story_id,
            PlotThreadCreate(key=key, description=new.description, introduced_ep=episode_num),
        )
        existing[key] = created
        report.threads_added.append(key)
    for key in out.resolved_thread_keys:
        thread = existing.get(key)
        if thread is not None and thread.status == ThreadStatus.OPEN:
            threads.resolve(story_id, key, resolved_ep=episode_num)
            report.threads_resolved.append(key)

    directives = DirectiveRepository(session)
    for directive_id in out.fulfilled_directive_ids:
        try:
            directive = directives.get(story_id, directive_id)
        except NotFoundError:
            continue  # hallucinated id
        if directive.status == DirectiveStatus.ACTIVE:
            directives.transition(story_id, directive_id, DirectiveStatus.FULFILLED, at_ep=episode_num)
            report.directives_fulfilled.append(directive_id)
    report.directives_expired = directives.expire_due(story_id, approved_ep=episode_num)

    EpisodeRepository(session).set_summary(story_id, episode_num, out.episode_summary)
    stories = StoryRepository(session)
    story = stories.get(story_id)
    stories.update_progress(
        story_id,
        rolling_summary=out.updated_rolling_summary,
        current_ep_index=max(story.current_ep_index, episode_num + 1),
    )
    return report
