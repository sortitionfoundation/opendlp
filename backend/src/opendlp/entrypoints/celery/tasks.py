import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from celery import Task
from celery.signals import setup_logging
from redis import Redis
from redis.exceptions import LockError
from sortition_algorithms import (
    RunReport,
    adapters,
    people,
    settings,
)
from sortition_algorithms.features import FeatureCollection
from sortition_algorithms.utils import ReportLevel, override_logging_handlers

import opendlp.logging
from opendlp import config
from opendlp.adapters.gsheet_export import GSheetExportTarget
from opendlp.adapters.sortition_algorithms import CSVGSheetDataSource
from opendlp.adapters.sortition_progress import DatabaseProgressReporter, DatabaseRunLog
from opendlp.adapters.tabular_export import AbstractGSheetExportTarget, ExportTargetError
from opendlp.bootstrap import UowFactory, bootstrap, default_uow_factory, get_gsheet_source_factory, get_task_runner
from opendlp.config import RedisCfg
from opendlp.domain.activity_events import RunFailureReason
from opendlp.domain.activity_log import Actor
from opendlp.domain.value_objects import SelectionRunStatus
from opendlp.entrypoints.celery.app import app
from opendlp.entrypoints.context_processors import get_service_account_email
from opendlp.service_layer import password_reset_service, respondent_auto_export, selection_run
from opendlp.service_layer.monitoring import run_monitoring_selection
from opendlp.service_layer.run_activity import record_run_failed
from opendlp.service_layer.run_log import RunLog
from opendlp.service_layer.sortition import check_and_update_task_health
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import gettext as _

logger = logging.getLogger()
struct_logger = structlog.get_logger(__name__)


def _uow(uow_factory: UowFactory | None) -> AbstractUnitOfWork:
    """A UnitOfWork from the factory a test passed in, or production's.

    Every task takes ``uow_factory``, never a session, so a test can run one
    on a FakeUnitOfWork as well as on the database. The system is the actor
    until a selection step has read whose run it is working on.
    """
    uow = (uow_factory or default_uow_factory)()
    uow.act_as(Actor.system())
    return uow


@setup_logging.connect
def config_loggers(*args: Any, **kwargs: Any) -> None:
    global logger
    opendlp.logging.logging_setup(config.get_log_level())
    logger = logging.getLogger()


class SelectionRunRecordHandler(logging.Handler):
    """A logging handler that adds each message to a run's log, for the user watching the run."""

    def __init__(self, run_log: RunLog) -> None:
        super().__init__()
        self.run_log = run_log
        self.setFormatter(logging.Formatter(fmt="%(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        self.run_log.add(self.format(record))


def _set_up_celery_logging(run_log: RunLog) -> None:
    global logger
    # get log messages written back as we go
    handler = SelectionRunRecordHandler(run_log)
    handler.setLevel(logging.DEBUG)
    override_logging_handlers([handler], [handler])
    logger = logging.getLogger()


def _on_task_failure(self: Task | None, exc: Exception, task_id: str, args: tuple, kwargs: dict, einfo: Any) -> None:
    """
    Callback executed when a Celery task fails.

    Note: This only fires if the worker process is alive when the exception occurs.
    Hard crashes (SIGKILL, OOM) won't trigger this callback.

    Args:
        self: Task instance (can be None in tests)
        exc: The exception that caused the failure
        task_id: Celery task ID (not our task_id UUID)
        args: Task positional arguments
        kwargs: Task keyword arguments
        einfo: Exception info object
    """
    # Extract our task_id from kwargs (the SelectionRunRecord task_id)
    our_task_id = kwargs.get("task_id")
    if not our_task_id:
        logger.error(f"Task {task_id} failed but no task_id in kwargs")
        return

    uow_factory = kwargs.get("uow_factory")

    # Format error details
    error_msg = f"Task failed with exception: {type(exc).__name__}"
    technical_msg = f"{type(exc).__name__}: {exc}"
    if einfo:
        technical_msg += f"\n{einfo}"

    logger.error(
        f"Celery task failure callback: our_task_id={our_task_id}, celery_task_id={task_id}, exception={technical_msg}"
    )

    # Update the database record
    try:
        with _uow(uow_factory) as uow:
            record = uow.selection_run_records.get_for_update(our_task_id)
            if record and not record.has_finished:
                if record.user_id is not None:
                    uow.act_as(Actor.user(record.user_id))
                record.status = SelectionRunStatus.FAILED
                record.error_message = f"{error_msg}. " + _(
                    "Please contact the administrators if this problem persists."
                )
                record.completed_at = datetime.now(UTC)
                uow.selection_run_records.append_log(our_task_id, f"ERROR: {error_msg}")
                record_run_failed(uow, record, RunFailureReason.ERROR)
                uow.commit()
    except Exception as update_exc:
        logger.error(f"Failed to update task record in failure callback: {update_exc}")


def _start_unclaimed_run(task_id: uuid.UUID, report: RunReport, uow_factory: UowFactory | None = None) -> bool:
    """Mark a read-only run RUNNING unless its record has left PENDING; see selection_run.start_unclaimed_run."""
    with _uow(uow_factory) as uow:
        return selection_run.start_unclaimed_run(uow, task_id, report)


def _claim_assembly_for_writing(task_id: uuid.UUID, report: RunReport, uow_factory: UowFactory | None = None) -> bool:
    """Claim the assembly for this writing run; see selection_run.claim_assembly_for_writing."""
    with _uow(uow_factory) as uow:
        return selection_run.claim_assembly_for_writing(uow, task_id, report)


# A task's name is what travels in the broker message, so it outlives the
# function's: changing it would leave a message queued by the code before a
# deploy unrecognised by the worker after it.
@app.task(bind=True, on_failure=_on_task_failure, name="opendlp.entrypoints.celery.tasks.run_select_from_db")
def run_db_select(
    self: Task,
    task_id: uuid.UUID,
    assembly_id: uuid.UUID,
    number_people_wanted: int,
    settings: settings.Settings,
    test_selection: bool = False,
    uow_factory: UowFactory | None = None,
    targets_snapshot: list[dict[str, Any]] | None = None,
) -> tuple[bool, list[frozenset[str]], RunReport]:
    report = RunReport()
    if not _claim_assembly_for_writing(task_id, report, uow_factory=uow_factory):
        return False, [], report
    run_log = DatabaseRunLog(task_id, uow_factory=uow_factory)
    _set_up_celery_logging(run_log)
    progress = DatabaseProgressReporter(task_id=task_id, uow_factory=uow_factory)

    # Each step that touches the database has a context of its own, and none
    # is open while the algorithm runs: that can take minutes.
    with _uow(uow_factory) as uow:
        loaded = selection_run.load_db_selection_data(
            uow,
            assembly_id,
            settings,
            report,
            run_log=run_log,
            address_check=selection_run.run_applies_address_check(uow, task_id),
            targets_snapshot=targets_snapshot,
            number_to_select=number_people_wanted,
        )
    if isinstance(loaded, selection_run.RunFailure):
        return _fail_run(task_id, loaded, report, uow_factory)

    panels = selection_run.run_selection(
        loaded,
        settings,
        report,
        number_people_wanted=number_people_wanted,
        test_selection=test_selection,
        run_log=run_log,
        progress=progress,
    )
    if isinstance(panels, selection_run.RunFailure):
        return _fail_run(task_id, panels, report, uow_factory)

    run_log.add(_("Writing selection results to database"))
    try:
        with _uow(uow_factory) as uow:
            saved = selection_run.record_db_selection(uow, task_id, assembly_id, loaded.people, panels, report)
    except Exception as err:
        error_msg = _("Writing results to database failed: %(error)s", error=str(err))
        report.add_line(error_msg, ReportLevel.IMPORTANT)
        struct_logger.exception("write_db_results failed", task_id=str(task_id))
        return _fail_run(task_id, selection_run.RunFailure(error_msg, error_msg), report, uow_factory)
    return (True, panels, report) if saved else (False, [], report)


def _fail_run(
    task_id: uuid.UUID,
    failure: selection_run.RunFailure,
    report: RunReport,
    uow_factory: UowFactory | None,
) -> tuple[bool, list[frozenset[str]], RunReport]:
    with _uow(uow_factory) as uow:
        selection_run.fail_run(uow, task_id, failure, report)
    return False, [], report


@app.task(bind=True, on_failure=_on_task_failure)
def load_gsheet(
    self: Task,
    task_id: uuid.UUID,
    data_source: adapters.GSheetDataSource | CSVGSheetDataSource,
    settings: settings.Settings,
    uow_factory: UowFactory | None = None,
) -> tuple[bool, FeatureCollection | None, people.People | None, people.People | None, RunReport]:
    # A load only reads, so it is not claimed, but it still must not run for a
    # record that was cancelled or failed before a worker picked it up.
    report = RunReport()
    if not _start_unclaimed_run(task_id, report, uow_factory=uow_factory):
        return False, None, None, None, report
    run_log = DatabaseRunLog(task_id, uow_factory=uow_factory)
    _set_up_celery_logging(run_log)
    loaded = selection_run.load_gsheet_selection_data(
        adapters.SelectionData(data_source),
        settings,
        report,
        run_log=run_log,
        progress=DatabaseProgressReporter(task_id=task_id, uow_factory=uow_factory),
        service_account_email=get_service_account_email(),
    )
    if isinstance(loaded, selection_run.RunFailure):
        _fail_run(task_id, loaded, report, uow_factory)
        return False, None, None, None, report
    with _uow(uow_factory) as uow:
        if not selection_run.complete_run(uow, task_id, report):
            return False, None, None, None, report
    return True, loaded.features, loaded.people, loaded.already_selected, report


# Named for what travels in the broker message; see run_db_select.
@app.task(bind=True, on_failure=_on_task_failure, name="opendlp.entrypoints.celery.tasks.run_select")
def run_gsheet_select(
    self: Task,
    task_id: uuid.UUID,
    data_source: adapters.GSheetDataSource | CSVGSheetDataSource,
    number_people_wanted: int,
    settings: settings.Settings,
    test_selection: bool = False,
    gen_rem_tab: bool = True,
    for_replacements: bool = False,
    uow_factory: UowFactory | None = None,
) -> tuple[bool, list[frozenset[str]], RunReport]:
    report = RunReport()
    if not _claim_assembly_for_writing(task_id, report, uow_factory=uow_factory):
        return False, [], report
    run_log = DatabaseRunLog(task_id, uow_factory=uow_factory)
    _set_up_celery_logging(run_log)
    progress = DatabaseProgressReporter(task_id=task_id, uow_factory=uow_factory)
    select_data = adapters.SelectionData(data_source, gen_rem_tab=gen_rem_tab)

    loaded = selection_run.load_gsheet_selection_data(
        select_data,
        settings,
        report,
        run_log=run_log,
        progress=progress,
        service_account_email=get_service_account_email(),
        number_to_select=number_people_wanted,
    )
    if isinstance(loaded, selection_run.RunFailure):
        return _fail_run(task_id, loaded, report, uow_factory)

    panels = selection_run.run_selection(
        loaded,
        settings,
        report,
        number_people_wanted=number_people_wanted,
        test_selection=test_selection,
        run_log=run_log,
        progress=progress,
    )
    if isinstance(panels, selection_run.RunFailure):
        return _fail_run(task_id, panels, report, uow_factory)

    written = selection_run.write_gsheet_selection(
        select_data, loaded, panels, settings, report, run_log=run_log, progress=progress
    )
    if isinstance(written, selection_run.RunFailure):
        return _fail_run(task_id, written, report, uow_factory)

    with _uow(uow_factory) as uow:
        completed = selection_run.complete_run(
            uow,
            task_id,
            report,
            log_message=written,
            # Lists, not frozensets, for the JSON column
            selected_ids=[list(panel) for panel in panels],
        )
    return (True, panels, report) if completed else (False, [], report)


def _background_gsheet_export_target_factory(spreadsheet_url: str) -> AbstractGSheetExportTarget:
    """A real Google Sheets target with the retrying client and longer timeout a background export can afford."""
    return GSheetExportTarget(spreadsheet_url=spreadsheet_url, background=True)


# Retries cover the Google API's occasional errors and rate limits; a permanent
# failure (sheet unshared or deleted) costs a handful of cheap attempts and ends
# in the logs. Backoff is exponential (1s, 2s, 4s before jitter).
AUTO_EXPORT_MAX_RETRIES = 3


@app.task(
    bind=True,
    autoretry_for=(ExportTargetError,),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=AUTO_EXPORT_MAX_RETRIES,
)
def auto_export_respondents(
    self: Task,
    assembly_id: uuid.UUID,
    uow_factory: UowFactory | None = None,
    target_factory: Callable[[str], AbstractGSheetExportTarget] = _background_gsheet_export_target_factory,
    redis_client: Redis | None = None,
) -> bool:
    """Rewrite an assembly's respondent export sheet after its respondents changed.

    Queued by ``respondent_auto_export.schedule_auto_export`` with a countdown.
    Holds a per-assembly lock while writing so two runs cannot interleave; if
    the lock is taken, asks for another run and returns. Clears the pending
    key before reading, so a change that lands mid-export schedules a follow-up
    rather than being lost. Returns whether a write happened.
    """
    r = redis_client or RedisCfg.from_env().create_client()
    lock = r.lock(respondent_auto_export.lock_key(assembly_id), timeout=respondent_auto_export.LOCK_TIMEOUT_SECONDS)
    if not lock.acquire(blocking=False):
        r.delete(respondent_auto_export.pending_key(assembly_id))
        respondent_auto_export.schedule_auto_export(assembly_id, get_task_runner(), redis_client=r)
        return False
    try:
        r.delete(respondent_auto_export.pending_key(assembly_id))
        with _uow(uow_factory) as uow:
            return respondent_auto_export.run_auto_export(uow, assembly_id, target_factory)
    except ExportTargetError as exc:
        attempt = self.request.retries + 1
        if attempt > AUTO_EXPORT_MAX_RETRIES:
            struct_logger.error(
                "Automatic export failed and will not be retried",
                assembly_id=str(assembly_id),
                attempt=attempt,
                error=str(exc),
            )
            with _uow(uow_factory) as uow:
                respondent_auto_export.record_auto_export_failure(uow, assembly_id)
            return False
        struct_logger.warning(
            "Automatic export failed; will retry", assembly_id=str(assembly_id), attempt=attempt, error=str(exc)
        )
        raise
    finally:
        try:
            lock.release()
        except LockError:
            # The lock expired before the write finished, so another run may
            # have interleaved with this one. Not worth failing the task over,
            # but worth a trace: it means LOCK_TIMEOUT_SECONDS is too short.
            struct_logger.warning("Automatic export lock expired before release", assembly_id=str(assembly_id))


@app.task
def cleanup_old_password_reset_tokens(days_old: int = 30) -> int:
    """
    Cleanup old password reset tokens from the database.

    This task should be run periodically (e.g., daily) to remove old
    expired and used tokens and prevent database bloat.

    Args:
        days_old: Delete tokens older than this many days (default 30)

    Returns:
        Number of tokens deleted
    """
    with bootstrap() as uow:
        count = password_reset_service.cleanup_expired_tokens(uow, days_old=days_old)
    logger.info(f"Cleaned up {count} old password reset tokens (older than {days_old} days)")
    return count


@app.task(bind=True, on_failure=_on_task_failure)
def manage_old_tabs(
    self: Task,
    task_id: uuid.UUID,
    data_source: adapters.GSheetDataSource | CSVGSheetDataSource,
    dry_run: bool = True,
    uow_factory: UowFactory | None = None,
) -> tuple[bool, list[str], RunReport]:
    """
    Manage (list or delete) old output tabs in the spreadsheet.

    Args:
        self: Celery task instance (auto-injected when bind=True)
        task_id: UUID of the task for tracking
        data_source: Data source with access to spreadsheet
        dry_run: If True, list tabs without deleting. If False, delete them.
        uow_factory: Makes the UnitOfWork for each step; production's when None

    Returns:
        Tuple of (success: bool, tab_names: list[str], report: RunReport)
    """
    report = RunReport()
    # A listing only reads, so it is not claimed; a delete writes, so it is.
    # Either way the record has moved to RUNNING if this returns True.
    started = (
        _start_unclaimed_run(task_id, report, uow_factory=uow_factory)
        if dry_run
        else _claim_assembly_for_writing(task_id, report, uow_factory=uow_factory)
    )
    if not started:
        return False, [], report
    run_log = DatabaseRunLog(task_id, uow_factory=uow_factory)
    _set_up_celery_logging(run_log)

    outcome = selection_run.manage_gsheet_old_tabs(
        data_source,
        report,
        dry_run=dry_run,
        run_log=run_log,
        service_account_email=get_service_account_email(),
    )
    if isinstance(outcome, selection_run.RunFailure):
        _fail_run(task_id, outcome, report, uow_factory)
        return False, [], report
    tab_names, log_message = outcome
    with _uow(uow_factory) as uow:
        completed = selection_run.complete_run(
            uow,
            task_id,
            report,
            log_message=log_message,
            deleted_tab_count=None if dry_run else len(tab_names),
        )
    return (True, tab_names, report) if completed else (False, [], report)


@app.task
def cleanup_orphaned_tasks(uow_factory: UowFactory | None = None) -> dict[str, int]:
    """
    Periodic task to find and mark orphaned selection tasks as FAILED.

    Scans all PENDING and RUNNING tasks and checks their health status
    against Celery. Marks tasks as FAILED if they have died, timed out,
    or were forgotten by Celery.

    This is a safety net that runs periodically (e.g., every 5 minutes)
    to catch tasks that died hard (SIGKILL, OOM) and didn't trigger
    the failure callback.

    Returns:
        Dict with counts: {'checked': int, 'marked_failed': int, 'errors': int}
    """
    checked = 0
    marked_failed = 0
    errors = 0

    logger.info("Starting cleanup_orphaned_tasks periodic job")

    try:
        with _uow(uow_factory) as uow:
            # Get all unfinished tasks (PENDING or RUNNING)
            unfinished_tasks = uow.selection_run_records.get_all_unfinished()
            logger.info(f"Found {len(unfinished_tasks)} unfinished task(s) to check")

            for record in unfinished_tasks:
                try:
                    # Record status before health check
                    status_before = record.status

                    # Check and update task health (will mark as FAILED if needed)
                    check_and_update_task_health(uow, record.task_id, task_runner=get_task_runner())
                    checked += 1

                    # Reload record to see if it was updated
                    uow.commit()  # Commit any changes made by check_and_update_task_health
                    updated_record = uow.selection_run_records.get_by_task_id(record.task_id)

                    # If status changed to FAILED, increment counter
                    if updated_record and status_before != updated_record.status and updated_record.is_failed:
                        marked_failed += 1
                        logger.info(
                            f"Marked orphaned task as FAILED: task_id={record.task_id}, "
                            f"celery_task_id={record.celery_task_id}"
                        )

                except Exception as exc:
                    errors += 1
                    logger.exception(f"Error checking task health for task_id={record.task_id}: {exc}")

    except Exception as exc:
        errors += 1
        logger.exception(f"Error in cleanup_orphaned_tasks: {exc}")

    result = {"checked": checked, "marked_failed": marked_failed, "errors": errors}
    logger.info(f"Cleanup completed: {result}")
    return result


@app.task
def monitor_selection_periodic(uow_factory: UowFactory | None = None) -> dict[str, Any]:
    """Periodic heartbeat — run one full monitor selection (every 15 minutes)."""
    with _uow(uow_factory) as uow:
        result = run_monitoring_selection(uow, get_task_runner(), get_gsheet_source_factory())

    logger.info(
        "monitor selection completed: success=%s, message=%s",
        result.success,
        result.message,
    )
    return {
        "success": result.success,
        "duration_seconds": result.duration_seconds,
        "message": result.message,
        "task_id": str(result.task_id) if result.task_id else None,
    }


@app.task
def prune_monitor_run_records(
    uow_factory: UowFactory | None = None,
    keep_successful: int = 500,
    keep_failed: int = 40,
) -> int:
    """Prune monitor SelectionRunRecords, keeping the newest ``keep_successful`` completed
    and ``keep_failed`` failed/cancelled runs (in-flight runs are always kept)."""
    assembly_id = config.get_monitor_assembly_id()
    if assembly_id is None:
        return 0

    with _uow(uow_factory) as uow:
        deleted = uow.selection_run_records.prune_by_status(
            assembly_id, keep_successful=keep_successful, keep_failed=keep_failed
        )
        uow.commit()
    logger.info(f"prune_monitor_run_records: deleted {deleted} record(s)")
    return deleted
