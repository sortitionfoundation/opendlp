"""ABOUTME: Service-layer orchestration for the end-to-end selection-monitoring feature
ABOUTME: Wraps start_gsheet_select_task in a polled wrapper used by health checks, CLI, and Celery beat"""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import structlog
from flask import url_for

from opendlp import config
from opendlp.domain.value_objects import SelectionRunStatus, SelectionTaskType
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    GoogleSheetConfigNotFoundError,
    InsufficientPermissions,
    InvalidSelection,
)
from opendlp.service_layer.sortition import (
    check_and_update_task_health,
    start_gsheet_manage_tabs_task,
    start_gsheet_select_task,
)
from opendlp.service_layer.task_runner import TaskDispatchError

if TYPE_CHECKING:
    import uuid
    from collections.abc import Callable

    from opendlp.adapters.sortition_algorithms import GSheetSourceFactory
    from opendlp.domain.assembly import SelectionRunRecord
    from opendlp.service_layer.task_runner import TaskRunner
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)

MONITOR_CELERY_TIME_LIMIT_SECONDS = 300
MONITOR_WRAPPER_TIMEOUT_SECONDS = 360
_DEFAULT_POLL_INTERVAL_SECONDS = 2.0
_SOFT_TIME_LIMIT_GAP_SECONDS = 30


def _aware_utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class MonitorResult:
    success: bool
    task_id: uuid.UUID | None = None
    duration_seconds: float = 0.0
    message: str = ""
    error: str = ""
    not_configured: bool = False
    run_url: str = ""


@dataclass
class RecentFailure:
    """A single failed monitor run, summarised for the health payload."""

    error_class: str
    status: str
    at: datetime | None = None


@dataclass
class MonitorSelectionStatus:
    """Snapshot of the monitor assembly's current health.

    status:
        "NOT_CONFIGURED" - MONITOR_ASSEMBLY_ID is not set
        "OK"             - latest SELECT_GSHEET COMPLETED within max-age window
        "STALE"          - latest SELECT_GSHEET stale, pending too long, or absent
        "DEGRADED"       - latest SELECT_GSHEET failed, but fewer than
                           CONSECUTIVE_FAILURE_THRESHOLD runs have failed in a row
        "FAILED"         - the most recent runs have all failed (at least
                           CONSECUTIVE_FAILURE_THRESHOLD in a row), or latest
                           DELETE_OLD_TABS failed
        "PENDING"        - latest SELECT_GSHEET in flight within window
        "UNKNOWN"        - DB query failed

    consecutive_failures:
        Number of most-recent SELECT_GSHEET runs that failed in an unbroken run
        (0 if the latest run did not fail).

    recent_failures:
        One entry per run in the current failure streak, newest first, each
        carrying the class name of the underlying error.

    cleanup_status:
        "OK" or "FAILED" — based on the latest DELETE_OLD_TABS record (if any).
    """

    status: str
    last_run_at: datetime | None = None
    message: str = ""
    run_url: str = ""
    cleanup_status: str = "OK"
    consecutive_failures: int = 0
    recent_failures: list[RecentFailure] = field(default_factory=list)


# Number of consecutive failed monitor runs required before the check goes red.
# A single transient failure should not page anyone; a sustained run of
# failures should. Not yet configurable per error class — see the feature docs.
CONSECUTIVE_FAILURE_THRESHOLD = 3

_FAILED_TERMINAL_STATUSES = (SelectionRunStatus.FAILED, SelectionRunStatus.CANCELLED)


def truncate(text: str, limit: int = 200) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _error_class_for(record: SelectionRunRecord) -> str:
    """Class name of the record's underlying error, falling back to its status."""
    error = record.run_report.last_error()
    if error is not None:
        return type(error).__name__
    return record.status.value


def _failure_streak(recent: list[SelectionRunRecord]) -> list[SelectionRunRecord]:
    """The unbroken run of failed-terminal records at the head of ``recent`` (newest first)."""
    streak: list[SelectionRunRecord] = []
    for record in recent:
        if record.status in _FAILED_TERMINAL_STATUSES:
            streak.append(record)
        else:
            break
    return streak


def _classify_select_records(
    recent: list[SelectionRunRecord],
    max_age: timedelta,
    now: datetime,
) -> tuple[str, datetime | None, str, int, list[RecentFailure]]:
    """Classify the recent SELECT_GSHEET window (newest first).

    Returns (status, last_run_at, message, consecutive_failures, recent_failures).
    A single failure yields DEGRADED; only a streak of at least
    CONSECUTIVE_FAILURE_THRESHOLD failures yields FAILED.
    """
    if not recent:
        return "STALE", None, "no monitor selection runs recorded yet", 0, []

    latest = recent[0]
    last_run_at = latest.created_at

    if latest.status in _FAILED_TERMINAL_STATUSES:
        streak = _failure_streak(recent)
        recent_failures = [
            RecentFailure(error_class=_error_class_for(r), status=r.status.value, at=r.created_at) for r in streak
        ]
        message = truncate(latest.error_message or f"latest selection {latest.status.value}")
        status = "FAILED" if len(streak) >= CONSECUTIVE_FAILURE_THRESHOLD else "DEGRADED"
        return status, last_run_at, message, len(streak), recent_failures

    age = now - (latest.created_at or now)
    if latest.is_completed:
        if age > max_age:
            return "STALE", last_run_at, "latest successful selection is older than threshold", 0, []
        return "OK", last_run_at, "latest selection completed successfully", 0, []

    # PENDING or RUNNING
    if age > max_age:
        return "STALE", last_run_at, "selection has been pending/running longer than threshold", 0, []
    return "PENDING", last_run_at, f"selection is currently {latest.status.value}", 0, []


def _classify_cleanup_record(record: SelectionRunRecord | None) -> str:
    if record is None:
        return "OK"
    if record.status in _FAILED_TERMINAL_STATUSES:
        return "FAILED"
    return "OK"


def check_monitor_selection(uow: AbstractUnitOfWork) -> MonitorSelectionStatus:
    """Check the monitor assembly's most recent selection and cleanup runs.

    See ``MonitorSelectionStatus`` for the meaning of the returned values.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly_id = config.get_monitor_assembly_id()
    if assembly_id is None:
        return MonitorSelectionStatus(
            status="NOT_CONFIGURED",
            message="MONITOR_ASSEMBLY_ID is not set",
        )

    try:
        recent_selects = uow.selection_run_records.get_recent_for_assembly(
            assembly_id,
            task_type=SelectionTaskType.SELECT_GSHEET,
            limit=CONSECUTIVE_FAILURE_THRESHOLD,
        )
        cleanup_record = get_latest_monitor_run(uow, task_type=SelectionTaskType.DELETE_OLD_TABS)
    except Exception:
        return MonitorSelectionStatus(
            status="UNKNOWN",
            message="could not query monitor selection records",
        )

    max_age = timedelta(minutes=config.get_monitor_health_max_age_minutes())
    now = datetime.now(UTC)

    status, last_run_at, message, consecutive_failures, recent_failures = _classify_select_records(
        recent_selects, max_age, now
    )
    cleanup_status = _classify_cleanup_record(cleanup_record)

    if cleanup_status == "FAILED" and status == "OK":
        # Cleanup failure overrides the otherwise-clean SELECT result for the
        # aggregate status, since the operator needs to see the failure.
        status = "FAILED"
        message = "tab cleanup failed after latest selection"
        if cleanup_record is not None and cleanup_record.error_message:
            message = truncate(cleanup_record.error_message)

    run_url = ""
    if recent_selects:
        latest = recent_selects[0]
        run_url = _safe_run_url(latest.assembly_id, latest.task_id)

    return MonitorSelectionStatus(
        status=status,
        last_run_at=last_run_at,
        message=message,
        run_url=run_url,
        cleanup_status=cleanup_status,
        consecutive_failures=consecutive_failures,
        recent_failures=recent_failures,
    )


def _safe_run_url(assembly_id: uuid.UUID, task_id: uuid.UUID) -> str:
    try:
        return url_for(
            "selection.view_assembly_selection_with_run",
            assembly_id=assembly_id,
            run_id=task_id,
            _external=True,
        )
    except Exception:
        # No Flask app/request context, or SERVER_NAME unset — degrade gracefully.
        return ""


def _poll_until_finished(
    uow: AbstractUnitOfWork,
    task_id: uuid.UUID,
    *,
    start_time: datetime,
    wrapper_timeout_seconds: int,
    poll_interval_seconds: float,
    health_check_fn: Callable[..., None],
    task_runner: TaskRunner,
    now_fn: Callable[[], datetime],
    sleep_fn: Callable[[float], None],
) -> tuple[SelectionRunRecord | None, float, bool]:
    """Poll until the record is finished or wrapper times out.

    Returns (record, elapsed_seconds, timed_out).

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    half_budget_hit = False
    while True:
        elapsed = (now_fn() - start_time).total_seconds()
        if elapsed >= wrapper_timeout_seconds:
            try:
                health_check_fn(uow, task_id, task_runner=task_runner)
            except Exception as exc:
                logger.warning("monitor health check on timeout failed", error=str(exc))
            return None, elapsed, True

        if not half_budget_hit and elapsed >= wrapper_timeout_seconds / 2:
            half_budget_hit = True
            try:
                health_check_fn(uow, task_id, task_runner=task_runner)
            except Exception as exc:
                logger.warning("monitor mid-run health check failed", error=str(exc))

        # Drop the session's identity-map cache so the next read picks up
        # writes made by the Celery worker process. Without this, the
        # SelectionRunRecord instance loaded on the first poll would keep
        # its initial PENDING attributes forever (the session factory uses
        # expire_on_commit=False).
        uow.expire_all()
        record = uow.selection_run_records.get_by_task_id(task_id)
        if record is not None and record.has_finished:
            return record, elapsed, False

        sleep_fn(poll_interval_seconds)


def _start_select_or_failure(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    *,
    start_select_fn: Callable[..., uuid.UUID],
    task_runner: TaskRunner,
    gsheet_source_factory: GSheetSourceFactory,
    time_limits: dict[str, int],
    start_time: datetime,
    now_fn: Callable[[], datetime],
) -> tuple[uuid.UUID | None, MonitorResult | None]:
    try:
        task_id = start_select_fn(
            uow,
            user_id,
            assembly_id,
            task_runner=task_runner,
            gsheet_source_factory=gsheet_source_factory,
            **time_limits,
        )
    except (
        AssemblyNotFoundError,
        GoogleSheetConfigNotFoundError,
        InvalidSelection,
        InsufficientPermissions,
        TaskDispatchError,
    ) as exc:
        elapsed = (now_fn() - start_time).total_seconds()
        cls_name = type(exc).__name__
        logger.warning("monitor selection failed to start", error=cls_name, message=str(exc))
        return None, MonitorResult(
            success=False,
            duration_seconds=elapsed,
            message=f"failed to start monitor selection ({cls_name})",
            error=str(exc),
        )
    return task_id, None


def run_monitoring_selection(
    uow: AbstractUnitOfWork,
    task_runner: TaskRunner,
    gsheet_source_factory: GSheetSourceFactory,
    *,
    start_select_fn: Callable[..., uuid.UUID] = start_gsheet_select_task,
    start_cleanup_fn: Callable[..., uuid.UUID] = start_gsheet_manage_tabs_task,
    health_check_fn: Callable[..., None] = check_and_update_task_health,
    now_fn: Callable[[], datetime] = _aware_utcnow,
    sleep_fn: Callable[[float], None] = time.sleep,
    wrapper_timeout_seconds: int = MONITOR_WRAPPER_TIMEOUT_SECONDS,
    celery_time_limit_seconds: int = MONITOR_CELERY_TIME_LIMIT_SECONDS,
    poll_interval_seconds: float = _DEFAULT_POLL_INTERVAL_SECONDS,
) -> MonitorResult:
    """Run one full monitor selection (start → poll → cleanup) end-to-end.

    Production callers (CLI, beat) call without overriding the injected
    dependencies; tests substitute fakes for the boundary calls.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly_id = config.get_monitor_assembly_id()
    user_id = config.get_monitor_user_id()
    if assembly_id is None or user_id is None:
        return MonitorResult(
            success=False,
            not_configured=True,
            message="monitoring not configured",
        )

    start_time = now_fn()
    time_limits = {
        "time_limit": celery_time_limit_seconds,
        "soft_time_limit": max(1, celery_time_limit_seconds - _SOFT_TIME_LIMIT_GAP_SECONDS),
    }

    task_id, failure = _start_select_or_failure(
        uow,
        user_id,
        assembly_id,
        start_select_fn=start_select_fn,
        task_runner=task_runner,
        gsheet_source_factory=gsheet_source_factory,
        time_limits=time_limits,
        start_time=start_time,
        now_fn=now_fn,
    )
    if failure is not None:
        return failure
    assert task_id is not None

    record, elapsed, timed_out = _poll_until_finished(
        uow,
        task_id,
        start_time=start_time,
        wrapper_timeout_seconds=wrapper_timeout_seconds,
        poll_interval_seconds=poll_interval_seconds,
        health_check_fn=health_check_fn,
        task_runner=task_runner,
        now_fn=now_fn,
        sleep_fn=sleep_fn,
    )

    run_url = _safe_run_url(assembly_id, task_id)

    if timed_out:
        return MonitorResult(
            success=False,
            task_id=task_id,
            duration_seconds=elapsed,
            message="monitor exceeded wall-clock timeout",
            run_url=run_url,
        )

    if record is None:
        return MonitorResult(
            success=False,
            task_id=task_id,
            duration_seconds=elapsed,
            message="monitor selection record not found after dispatch",
            run_url=run_url,
        )

    if record.is_completed:
        try:
            start_cleanup_fn(
                uow,
                user_id,
                assembly_id,
                dry_run=False,
                task_runner=task_runner,
                gsheet_source_factory=gsheet_source_factory,
            )
        except Exception as exc:
            logger.warning("monitor cleanup dispatch failed", error=str(exc))
        return MonitorResult(
            success=True,
            task_id=task_id,
            duration_seconds=elapsed,
            message="monitor selection completed successfully",
            run_url=run_url,
        )

    return MonitorResult(
        success=False,
        task_id=task_id,
        duration_seconds=elapsed,
        message=f"monitor selection finished with status {record.status.value}",
        error=record.error_message,
        run_url=run_url,
    )


def get_latest_monitor_run(
    uow: AbstractUnitOfWork,
    task_type: SelectionTaskType = SelectionTaskType.SELECT_GSHEET,
) -> SelectionRunRecord | None:
    """Most recent SelectionRunRecord of a given type for the monitor assembly.

    Defaults to SELECT_GSHEET because that is the heartbeat. Pass
    DELETE_OLD_TABS to inspect the latest cleanup pass.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly_id = config.get_monitor_assembly_id()
    if assembly_id is None:
        return None
    return uow.selection_run_records.get_latest_for_assembly(assembly_id, task_type=task_type)
