"""ABOUTME: Service layer for the activity log - writing entries, reading them and commenting
ABOUTME: record_entry is the event handler that turns every ActivityEvent into a log entry"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from opendlp.domain.activity_log import MAX_COMMENT_LENGTH, ActivityLogEntry, Actor, ActorKind
from opendlp.domain.permissions import ProjectPermission
from opendlp.service_layer.activity_log_text import COMMENT_ADDED, COMMENT_REDACTED, Names, describe, describe_changes
from opendlp.service_layer.exceptions import ActivityCommentError, ActivityLogEntryNotFoundError
from opendlp.service_layer.permissions import (
    has_project_permission,
    require_project_permission,
    require_project_permission_for,
)
from opendlp.service_layer.repositories import ActivityCursor
from opendlp.service_layer.unit_of_work_events import MissingActorError
from opendlp.translations import gettext as _

if TYPE_CHECKING:
    from opendlp.domain.activity_events import ActivityEvent
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


@dataclass(frozen=True)
class ActivityItem:
    """One entry of the log, ready to show."""

    id: uuid.UUID
    activity_type: str
    occurred_at: datetime
    sentence: str
    changes: list[str]
    subject_id: uuid.UUID | None
    comment_text: str
    in_reply_to: uuid.UUID | None
    is_redacted: bool


@dataclass(frozen=True)
class ActivityPage:
    """Some of the log, the latest first. ``next_page`` is None at the end of it."""

    items: list[ActivityItem]
    next_page: ActivityCursor | None


@dataclass(frozen=True)
class LastUpdated:
    """When a project was last worked on, and by whom."""

    when: datetime
    who: str


def record_entry(event: ActivityEvent, uow: AbstractUnitOfWork) -> None:
    """Write the log entry for an event, in the same transaction as the change it describes."""
    if uow.actor is None:
        raise MissingActorError(
            f"{type(event).__name__} was recorded without an actor. The entrypoint must call uow.act_as()."
        )
    # The entry refers to the project by id alone, which tells the session
    # nothing about which row to insert first when the project is new too.
    uow.flush()
    uow.activity_log.add(entry_for(event, uow.actor))


def entry_for(event: ActivityEvent, actor: Actor, occurred_at: datetime | None = None) -> ActivityLogEntry:
    """The log entry that describes an event, as having happened now unless told otherwise."""
    return ActivityLogEntry(
        assembly_id=event.assembly_id,
        activity_type=event.activity_type,
        actor=actor,
        occurred_at=occurred_at,
        subject_id=event.subject_id,
        details=event.activity_details(),
        personal_data=event.personal_data,
    )


def list_activity(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    *,
    types: Collection[str] = (),
    subject_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    before: ActivityCursor | None = None,
    limit: int = 50,
) -> ActivityPage:
    """A page of the project's log, the latest activity first.

    Entries about one respondent, and comments, are left out for someone who
    may not view respondents.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    entries = uow.activity_log.list_for_assembly(
        assembly_id,
        include_personal_data=has_project_permission(user, assembly, ProjectPermission.VIEW_RESPONDENTS),
        types=types,
        subject_id=subject_id,
        actor_user_id=actor_user_id,
        before=before,
        limit=limit + 1,
    )
    shown = entries[:limit]
    names = Names(uow)
    next_page = None
    if len(entries) > limit and shown[-1].seq is not None:
        next_page = ActivityCursor(shown[-1].occurred_at, shown[-1].seq)
    return ActivityPage(
        items=[
            ActivityItem(
                id=entry.id,
                activity_type=entry.activity_type,
                occurred_at=entry.occurred_at,
                sentence=describe(entry, names),
                changes=describe_changes(entry),
                subject_id=entry.subject_id,
                comment_text=entry.comment_text,
                in_reply_to=entry.in_reply_to,
                is_redacted=entry.is_redacted,
            )
            for entry in shown
        ],
        next_page=next_page,
    )


def has_happened(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    activity_type: str,
    subject_id: uuid.UUID | None = None,
) -> bool:
    """Whether the log shows this ever happening to the project, or to one thing in it.

    Something the user may not see in the log counts as not having happened.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    return uow.activity_log.exists(
        assembly_id,
        activity_type,
        include_personal_data=has_project_permission(user, assembly, ProjectPermission.VIEW_RESPONDENTS),
        subject_id=subject_id,
    )


def last_updated(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_ids: Collection[uuid.UUID],
    actor_kinds: Collection[ActorKind] = (ActorKind.USER,),
) -> dict[uuid.UUID, LastUpdated]:
    """When each project was last worked on, and by whom. By default only the team's own work counts.

    Projects the user may not see, and those with no activity, are left out.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if user is None:
        return {}
    visible = [
        assembly.id
        for assembly in (uow.assemblies.get(assembly_id) for assembly_id in assembly_ids)
        if assembly and has_project_permission(user, assembly, ProjectPermission.VIEW_PROJECT)
    ]
    names = Names(uow)
    return {
        assembly_id: LastUpdated(when=last.occurred_at, who=names.actor(last))
        for assembly_id, last in uow.activity_log.last_activity(visible, actor_kinds).items()
    }


def _checked_comment(text: str) -> str:
    text = text.strip()
    if not text:
        raise ActivityCommentError(_("Write something first"))
    if len(text) > MAX_COMMENT_LENGTH:
        raise ActivityCommentError(_("A comment can have at most %(limit)s characters", limit=MAX_COMMENT_LENGTH))
    return text


@require_project_permission(ProjectPermission.COMMENT_ON_PROJECT)
def add_comment(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    text: str,
    in_reply_to: uuid.UUID | None = None,
) -> ActivityLogEntry:
    """Leave a comment on the project, or in reply to an entry of its log.

    Written straight to the log rather than recorded as an event: an event never
    carries what someone typed, which may be personal data.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    text = _checked_comment(text)
    if in_reply_to is not None:
        _entry_of(uow, assembly_id, in_reply_to)
    entry = ActivityLogEntry(
        assembly_id=assembly_id,
        activity_type=COMMENT_ADDED,
        actor=Actor.user(user_id),
        comment_text=text,
        in_reply_to=in_reply_to,
        personal_data=True,
    )
    uow.activity_log.add(entry)
    return entry


@require_project_permission(ProjectPermission.REDACT_PROJECT_COMMENTS)
def redact_comment(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, entry_id: uuid.UUID, reason: str
) -> None:
    """Blank a comment's text for good, and record who did it and why. The comment's place in the log stays.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    reason = _checked_comment(reason)
    entry = _entry_of(uow, assembly_id, entry_id)
    if not entry.comment_text:
        raise ActivityCommentError(_("There is no text to remove"))
    entry.redact()
    uow.activity_log.add(
        ActivityLogEntry(
            assembly_id=assembly_id,
            activity_type=COMMENT_REDACTED,
            actor=Actor.user(user_id),
            subject_id=entry_id,
            comment_text=reason,
            personal_data=True,
        )
    )


def _entry_of(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, entry_id: uuid.UUID) -> ActivityLogEntry:
    entry: ActivityLogEntry | None = uow.activity_log.get(entry_id)
    if entry is None or entry.assembly_id != assembly_id:
        raise ActivityLogEntryNotFoundError(f"Activity log entry {entry_id} not found in assembly {assembly_id}")
    return entry
