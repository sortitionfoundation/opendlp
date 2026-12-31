"""ABOUTME: Records what happens to a selection run in the project's activity log
ABOUTME: Decides which runs are logged: those that write to the project, and never the monitor's"""

from typing import TYPE_CHECKING

from opendlp import config
from opendlp.domain.activity_events import (
    OldTabsDeleted,
    RunFailureReason,
    SelectionCancelled,
    SelectionCompleted,
    SelectionFailed,
    SelectionStarted,
)
from opendlp.domain.value_objects import WRITING_TASK_TYPES, SelectionTaskType

if TYPE_CHECKING:
    from opendlp.domain.assembly import SelectionRunRecord
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


def _is_logged(record: SelectionRunRecord) -> bool:
    return record.task_type in WRITING_TASK_TYPES and record.assembly_id != config.get_monitor_assembly_id()


def record_run_started(uow: AbstractUnitOfWork, record: SelectionRunRecord) -> None:
    """Deleting old tabs is over in moments, so only how it ended is logged."""
    if _is_logged(record) and record.task_type is not SelectionTaskType.DELETE_OLD_TABS:
        address_check = record.settings_used.get("address_check")
        uow.record(
            SelectionStarted(
                record.assembly_id,
                run_id=record.task_id,
                task_type=record.task_type,
                has_comment=bool(record.comment),
                address_check_left_out=address_check is not None and not address_check.get("applied", False),
            )
        )


def record_selection_completed(uow: AbstractUnitOfWork, record: SelectionRunRecord, selected_count: int) -> None:
    if _is_logged(record):
        uow.record(
            SelectionCompleted(
                record.assembly_id, run_id=record.task_id, task_type=record.task_type, selected_count=selected_count
            )
        )


def record_old_tabs_deleted(uow: AbstractUnitOfWork, record: SelectionRunRecord, count: int) -> None:
    if _is_logged(record):
        uow.record(OldTabsDeleted(record.assembly_id, run_id=record.task_id, count=count))


def record_run_failed(uow: AbstractUnitOfWork, record: SelectionRunRecord, reason: RunFailureReason) -> None:
    if _is_logged(record):
        uow.record(
            SelectionFailed(record.assembly_id, run_id=record.task_id, task_type=record.task_type, reason=reason)
        )


def record_run_cancelled(uow: AbstractUnitOfWork, record: SelectionRunRecord) -> None:
    if _is_logged(record):
        uow.record(SelectionCancelled(record.assembly_id, run_id=record.task_id, task_type=record.task_type))
