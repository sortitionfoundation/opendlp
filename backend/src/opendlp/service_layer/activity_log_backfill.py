"""ABOUTME: Writes activity log entries for what happened to a project before it had a log
ABOUTME: Reads the project, its selection runs and its registration pages; run once, by `opendlp projects`"""

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from opendlp import config
from opendlp.domain.activity_events import (
    ActivityEvent,
    CreatedFrom,
    OldTabsDeleted,
    ProjectCloned,
    ProjectCreated,
    RegistrationPageClosed,
    RegistrationPageCreated,
    RegistrationPageEdited,
    RegistrationPagePublished,
    RegistrationPageReopened,
    RegistrationPageUnpublished,
    RespondentsReset,
    RunFailureReason,
    SelectionCancelled,
    SelectionCompleted,
    SelectionFailed,
    SelectionStarted,
)
from opendlp.domain.activity_log import ActivityLogEntry, Actor
from opendlp.domain.registration_page import RegistrationPageAction
from opendlp.domain.value_objects import WRITING_TASK_TYPES, SelectionRunStatus, SelectionTaskType
from opendlp.service_layer.activity_log_service import entry_for
from opendlp.service_layer.exceptions import AssemblyNotFoundError

if TYPE_CHECKING:
    from opendlp.domain.assembly import Assembly, SelectionRunRecord
    from opendlp.domain.registration_page import RegistrationPage
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork

#: A page's own history and the log are stamped moments apart by one request.
SAME_REQUEST = timedelta(seconds=10)

#: More entries than any project has.
_ALL = 1_000_000


@dataclass(frozen=True)
class _Past:
    """Something that happened, when, and who did it. ``user_id`` is None if nothing says who."""

    event: ActivityEvent
    occurred_at: datetime
    user_id: uuid.UUID | None


def backfill_activity_log(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> int:
    """Write the entries the project would have, had the log existed. Returns how many were written.

    Running it again writes nothing more. What the log already holds is left
    out, and a project created since the log began has nothing to add.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly = uow.assemblies.get(assembly_id)
    if assembly is None:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    past = [
        _created(assembly),
        *(item for record in uow.selection_run_records.get_by_assembly_id(assembly_id) for item in _run(uow, record)),
        *(item for page in uow.registration_pages.list_by_assembly_id(assembly_id) for item in _page(page)),
    ]
    # Read last: anything that finished while this was reading has its entry by now.
    logged = uow.activity_log.list_for_assembly(assembly_id, include_personal_data=True, limit=_ALL)
    if any(_is_live(entry) and entry.activity_type in _CREATION_TYPES for entry in logged):
        return 0

    missing = [item for item in past if not _is_logged(item, logged)]
    for item in missing:
        known = item.user_id is not None and uow.users.get(item.user_id) is not None
        entry = entry_for(item.event, Actor.user(item.user_id if known else None), occurred_at=item.occurred_at)
        entry.details["backfilled"] = True
        uow.activity_log.add(entry)
    return len(missing)


_CREATION_TYPES = (ProjectCreated.activity_type, ProjectCloned.activity_type)


def _is_live(entry: ActivityLogEntry) -> bool:
    return not entry.details.get("backfilled")


def _is_logged(item: _Past, logged: list[ActivityLogEntry]) -> bool:
    about_it = [entry for entry in logged if entry.subject_id == item.event.subject_id]
    if isinstance(item.event, _PAGE_EVENTS):
        # A page can be edited many times, so only the time tells one from another.
        # Once the log holds one live entry about a page, it holds all that follow.
        live = [entry.occurred_at for entry in about_it if _is_live(entry)]
        if live and item.occurred_at >= min(live) - SAME_REQUEST:
            return True
        about_it = [entry for entry in about_it if entry.occurred_at == item.occurred_at]
    return any(entry.activity_type == item.event.activity_type for entry in about_it)


def _created(assembly: Assembly) -> _Past:
    return _Past(
        ProjectCreated(assembly.id, how=CreatedFrom.BLANK), assembly.created_at, user_id=assembly.created_by_user_id
    )


def _run(uow: AbstractUnitOfWork, record: SelectionRunRecord) -> Iterator[_Past]:
    if record.created_at is None or record.assembly_id == config.get_monitor_assembly_id():
        return
    ended_at = record.completed_at or record.created_at
    if record.task_type is SelectionTaskType.RESET_TO_POOL:
        yield _Past(
            RespondentsReset(record.assembly_id, run_id=record.task_id, count=_count_in_log(record)),
            ended_at,
            record.user_id,
        )
    if record.task_type not in WRITING_TASK_TYPES:
        return
    if record.task_type is not SelectionTaskType.DELETE_OLD_TABS:
        address_check = record.settings_used.get("address_check")
        started = SelectionStarted(
            record.assembly_id,
            run_id=record.task_id,
            task_type=record.task_type,
            has_comment=bool(record.comment),
            address_check_left_out=address_check is not None and not address_check.get("applied", False),
        )
        yield _Past(started, record.created_at, record.user_id)
    ending = _run_ending(record)
    if ending is not None:
        who = _canceller(uow, record) if record.status is SelectionRunStatus.CANCELLED else record.user_id
        yield _Past(ending, ended_at, who)


def _run_ending(record: SelectionRunRecord) -> ActivityEvent | None:
    match record.status:
        case SelectionRunStatus.COMPLETED if record.task_type is SelectionTaskType.DELETE_OLD_TABS:
            return OldTabsDeleted(record.assembly_id, run_id=record.task_id, count=_count_in_log(record))
        case SelectionRunStatus.COMPLETED:
            selected = record.selected_ids[0] if record.selected_ids else []
            return SelectionCompleted(
                record.assembly_id, run_id=record.task_id, task_type=record.task_type, selected_count=len(selected)
            )
        case SelectionRunStatus.FAILED:
            return SelectionFailed(
                record.assembly_id, run_id=record.task_id, task_type=record.task_type, reason=RunFailureReason.ERROR
            )
        case SelectionRunStatus.CANCELLED:
            return SelectionCancelled(record.assembly_id, run_id=record.task_id, task_type=record.task_type)
        case _:
            return None


def _count_in_log(record: SelectionRunRecord) -> int:
    """How many were reset or deleted, which only the last line of the run's own log says."""
    found = re.search(r"\d+", record.log_messages[-1]) if record.log_messages else None
    return int(found.group()) if found else 0


def _canceller(uow: AbstractUnitOfWork, record: SelectionRunRecord) -> uuid.UUID | None:
    """Whoever started the run, if its log says they cancelled it too. It names people, so nobody else can be told."""
    starter = uow.users.get(record.user_id) if record.user_id else None
    if starter is None:
        return None
    cancelled_by_starter = f"Task cancelled by {starter.display_name} at "
    return starter.id if any(line.startswith(cancelled_by_starter) for line in record.log_messages) else None


_PAGE_EVENTS = (
    RegistrationPageCreated,
    RegistrationPageEdited,
    RegistrationPagePublished,
    RegistrationPageUnpublished,
    RegistrationPageClosed,
    RegistrationPageReopened,
)


def _page(page: RegistrationPage) -> Iterator[_Past]:
    for position, activity in enumerate(page.activity):
        yield _Past(_page_event(page, position), activity.created_at, activity.author_id)


def _page_event(page: RegistrationPage, position: int) -> ActivityEvent:
    match page.activity[position].action:
        case RegistrationPageAction.CREATE:
            return RegistrationPageCreated(page.assembly_id, page_id=page.id, page_name=page.name)
        case RegistrationPageAction.PUBLISH:
            return RegistrationPagePublished(page.assembly_id, page_id=page.id, page_name=page.name)
        case RegistrationPageAction.UNPUBLISH:
            return RegistrationPageUnpublished(page.assembly_id, page_id=page.id, page_name=page.name)
        case RegistrationPageAction.CLOSE:
            return RegistrationPageClosed(page.assembly_id, page_id=page.id, page_name=page.name)
        case RegistrationPageAction.REOPEN:
            as_it_was = page.create_detached_copy()
            as_it_was.activity = page.activity[:position]
            return RegistrationPageReopened(
                page.assembly_id, page_id=page.id, page_name=page.name, to_test=as_it_was.was_closed_from_test()
            )
        case RegistrationPageAction.EDIT:
            return RegistrationPageEdited(page.assembly_id, page_id=page.id, page_name=page.name, changes={})
