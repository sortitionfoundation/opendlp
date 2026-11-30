import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import gspread
import structlog
from celery import Task
from celery.signals import setup_logging
from markupsafe import escape
from redis import Redis
from redis.exceptions import LockError
from sortition_algorithms import (
    RunReport,
    adapters,
    errors,
    people,
    run_stratification,
    selected_remaining_tables,
    settings,
)
from sortition_algorithms.features import FeatureCollection, maximum_selection, minimum_selection
from sortition_algorithms.progress import NullProgressReporter, ProgressReporter
from sortition_algorithms.utils import ReportLevel, override_logging_handlers
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.attributes import flag_modified

import opendlp.logging
from opendlp import config
from opendlp.adapters.gsheet_export import GSheetExportTarget
from opendlp.adapters.sortition_algorithms import CSVGSheetDataSource
from opendlp.adapters.sortition_data_adapter import OpenDLPDataAdapter
from opendlp.adapters.sortition_progress import DatabaseProgressReporter
from opendlp.adapters.tabular_export import AbstractGSheetExportTarget, ExportTargetError
from opendlp.bootstrap import bootstrap, get_task_runner
from opendlp.config import RedisCfg
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.events import RespondentsChanged
from opendlp.domain.value_objects import SelectionRunStatus
from opendlp.entrypoints.celery.app import app
from opendlp.entrypoints.context_processors import get_service_account_email
from opendlp.service_layer import password_reset_service, respondent_auto_export
from opendlp.service_layer.error_translation import (
    translate_not_native_gsheet,
    translate_sortition_error,
    translate_sortition_error_to_html,
)
from opendlp.service_layer.exceptions import SelectionRunRecordNotFoundError
from opendlp.service_layer.monitoring import run_monitoring_selection
from opendlp.service_layer.sortition import check_and_update_task_health
from opendlp.service_layer.writing_guard import unfinished_writing_runs
from opendlp.translations import gettext as _
from opendlp.translations import ngettext

logger = logging.getLogger()
struct_logger = structlog.get_logger(__name__)


@setup_logging.connect
def config_loggers(*args: Any, **kwargs: Any) -> None:
    global logger
    opendlp.logging.logging_setup(config.get_log_level())
    logger = logging.getLogger()


class SelectionRunRecordHandler(logging.Handler):
    """
    A logger that sends the log messages through Celery to the AsyncResult
    object.
    """

    def __init__(self, task_id: uuid.UUID, session_factory: sessionmaker | None = None) -> None:
        super().__init__()
        self.task_id = task_id
        self.setFormatter(logging.Formatter(fmt="%(message)s"))
        self.session_factory = session_factory

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record)
        _append_run_log(self.task_id, [msg], session_factory=self.session_factory)


def _set_up_celery_logging(task_id: uuid.UUID, session_factory: sessionmaker | None = None) -> None:
    global logger
    # get log messages written back as we go
    handler = SelectionRunRecordHandler(task_id, session_factory=session_factory)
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

    session_factory = kwargs.get("session_factory")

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
        with bootstrap(session_factory=session_factory) as uow:
            record = uow.selection_run_records.get_for_update(our_task_id)
            if record and not record.has_finished:
                record.status = SelectionRunStatus.FAILED
                record.error_message = f"{error_msg}. " + _(
                    "Please contact the administrators if this problem persists."
                )
                record.completed_at = datetime.now(UTC)
                uow.selection_run_records.append_log(our_task_id, f"ERROR: {error_msg}")
                uow.commit()
    except Exception as update_exc:
        logger.error(f"Failed to update task record in failure callback: {update_exc}")


def _update_selection_record(
    task_id: uuid.UUID,
    status: SelectionRunStatus | None = None,
    log_message: str = "",
    log_messages: list[str] | None = None,
    error_message: str = "",
    completed_at: datetime | None = None,
    run_report: RunReport | None = None,
    selected_ids: list[list[str]] | None = None,
    remaining_ids: list[str] | None = None,
    session_factory: sessionmaker | None = None,
) -> None:
    """Update an existing SelectionRunRecord with progress information.

    The messages are always added to the log. Nothing else is written to a run
    that has already finished - cancelled, or failed by the cleanup job or the
    health check while this task carried on - so a late write cannot undo it.
    """
    assert not (log_message and log_messages), "only use log_message or log_messages, not both"
    with bootstrap(session_factory=session_factory) as uow:
        # Get existing record (should always exist since created at submit time)
        record = uow.selection_run_records.get_for_update(task_id)

        if record is None:
            raise SelectionRunRecordNotFoundError(f"SelectionRunRecord with task_id {task_id} not found")

        new_messages = log_messages or ([log_message] if log_message else [])
        if new_messages:
            uow.selection_run_records.append_log(task_id, *new_messages)
        if record.has_finished:
            logger.warning(
                "Run already finished; only its log was updated. task_id=%s status=%s",
                task_id,
                record.status.value,
            )
        else:
            _write_run_fields(
                record,
                status=status,
                error_message=error_message,
                completed_at=completed_at,
                run_report=run_report,
                selected_ids=selected_ids,
                remaining_ids=remaining_ids,
            )
        uow.commit()


def _write_run_fields(
    record: SelectionRunRecord,
    *,
    status: SelectionRunStatus | None,
    error_message: str,
    completed_at: datetime | None,
    run_report: RunReport | None,
    selected_ids: list[list[str]] | None,
    remaining_ids: list[str] | None,
) -> None:
    """Set the fields given on a run that has not finished; a field left as None or empty is left alone."""
    if status is not None:
        record.status = status
    if error_message:
        record.error_message = error_message
    if completed_at:
        record.completed_at = completed_at
    if run_report is not None:
        record.add_report(run_report)
        flag_modified(record, "run_report")
    if selected_ids is not None:
        record.selected_ids = selected_ids
        flag_modified(record, "selected_ids")
    if remaining_ids is not None:
        record.remaining_ids = remaining_ids
        flag_modified(record, "remaining_ids")
    if status in (SelectionRunStatus.COMPLETED, SelectionRunStatus.FAILED, SelectionRunStatus.CANCELLED):
        record.progress = None
        flag_modified(record, "progress")


def _append_run_log(task_id: uuid.UUID, log_messages: list[str], session_factory: sessionmaker | None = None) -> None:
    """Add to the log while running. The status is left alone: the claim moved the run to RUNNING."""
    with bootstrap(session_factory=session_factory) as uow:
        uow.selection_run_records.append_log(task_id, *log_messages)
        uow.commit()


def _refuse_if_no_longer_pending(record: SelectionRunRecord, report: RunReport, kind: str) -> bool:
    """Return True, having said why in ``report`` and the log, if the record has left PENDING.

    A record leaves PENDING before its task starts when the user cancels it,
    when the cleanup job fails it as stuck, or when the publish was reported
    as failed but reached the broker anyway. The task must then not run.
    """
    if record.is_pending:
        return False
    logger.warning(
        "%s task not started: its record is no longer pending. task_id=%s assembly_id=%s status=%s",
        kind,
        record.task_id,
        record.assembly_id,
        record.status.value,
    )
    report.add_line(_("This task was cancelled or failed before it started"))
    return True


def _start_unclaimed_run(task_id: uuid.UUID, report: RunReport, session_factory: sessionmaker | None = None) -> bool:
    """Mark a read-only run RUNNING, unless its record is no longer PENDING.

    A task that only reads (a load, a listing of old tabs) does not claim the
    assembly, but it must still not run - or move a FAILED or CANCELLED record
    to RUNNING and on to COMPLETED - once its record has been finished. Returns
    False, leaving the record alone, in that case. Call it before the run log
    handler is installed, for the same reason as the claim.
    """
    with bootstrap(session_factory=session_factory) as uow:
        record = uow.selection_run_records.get_for_update(task_id)
        if record is None:
            raise SelectionRunRecordNotFoundError(f"SelectionRunRecord with task_id {task_id} not found")
        if _refuse_if_no_longer_pending(record, report, "Read-only"):
            return False
        record.status = SelectionRunStatus.RUNNING
        uow.commit()
        return True


def _claim_assembly_for_writing(
    task_id: uuid.UUID, report: RunReport, session_factory: sessionmaker | None = None
) -> bool:
    """Mark this run RUNNING unless another writing run on its assembly is unfinished.

    Returns False, having marked the record FAILED and added the reason to
    ``report``, when something else holds the assembly. Also returns False,
    leaving the record alone, when the record is no longer PENDING: the user
    cancelled it, or the cleanup job failed it as stuck, before the worker
    picked the task up. Call it before the run log handler is installed, so
    nothing logged here can move a record that has just been failed back to
    RUNNING.
    """
    with bootstrap(session_factory=session_factory) as uow:
        record = uow.selection_run_records.get_for_update(task_id)
        if record is None:
            raise SelectionRunRecordNotFoundError(f"SelectionRunRecord with task_id {task_id} not found")

        if _refuse_if_no_longer_pending(record, report, "Writing"):
            return False

        blocking = unfinished_writing_runs(uow, record.assembly_id, exclude_task_id=task_id)
        if blocking:
            error_msg = _(
                "Another task was already writing to this project when this one started: %(task)s",
                task=blocking[0].task_type_verbose,
            )
            logger.warning(
                "Writing task refused: assembly held by another run. task_id=%s assembly_id=%s blocking_task_id=%s",
                task_id,
                record.assembly_id,
                blocking[0].task_id,
            )
            report.add_line(error_msg)
            record.status = SelectionRunStatus.FAILED
            uow.selection_run_records.append_log(task_id, error_msg)
            record.error_message = error_msg
            record.completed_at = datetime.now(UTC)
            uow.commit()
            return False

        record.status = SelectionRunStatus.RUNNING
        uow.commit()
        return True


def _gsheet_api_error_message(err: gspread.exceptions.APIError) -> str:
    """
    Turn a raw gspread APIError into a message a user can act on.

    The library classifies the common access failures (wrong URL, not shared,
    read-only, uploaded .xlsx) into SelectionErrors before this is reached, so
    what arrives here is Google's own status and message for anything else.
    Returns plain text; callers escape it before storing it as error_message,
    which templates render with ``| safe``.
    """
    return _(
        "Google returned an error reading the spreadsheet (%(code)s: %(detail)s). "
        "Check the URL is correct and that the spreadsheet is shared with %(email)s.",
        code=err.code,
        detail=str(err.error.get("message", "")),
        email=get_service_account_email(),
    )


def _internal_load_gsheet(
    task_id: uuid.UUID,
    select_data: adapters.SelectionData,
    settings: settings.Settings,
    final_task: bool = True,
    session_factory: sessionmaker | None = None,
    progress_reporter: ProgressReporter | None = None,
    number_to_select: int = 0,
) -> tuple[bool, FeatureCollection | None, people.People | None, people.People | None, RunReport]:
    """Load the targets, the pool and the people already selected from a Google Sheet.

    ``number_to_select`` is checked against the targets' mins and maxes as they
    load. A load that only reads, with no selection to follow, leaves it at 0.
    """
    reporter = progress_reporter or NullProgressReporter()
    reporter.start_phase("read_gsheet", total=None)
    data_source = select_data.data_source
    assert isinstance(data_source, adapters.GSheetDataSource | CSVGSheetDataSource)
    report = RunReport()
    _update_selection_record(
        task_id=task_id,
        log_message=_("Starting Google Sheets load task"),
        session_factory=session_factory,
    )
    # check if we can even get the title. Opening the spreadsheet is where every
    # access problem surfaces: wrong URL, not shared, uploaded .xlsx, Google
    # outage. Nothing may escape here, or the user sees only the Celery
    # failure callback's "Task failed with exception" message.
    try:
        spreadsheet_title = data_source.get_title()
        # a selection always writes output tabs, so refuse a read-only share
        # now rather than after the selection has run
        data_source.require_writable()
    except errors.NotNativeGoogleSheetError as error:
        user_msg = translate_not_native_gsheet(
            file_name=error.file_name, common_name=error.common_name_for(error.mimetype)
        )
        _update_selection_record(
            task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error.message,
            error_message=user_msg,
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )
        return False, None, None, None, report
    except errors.SortitionBaseError as error:
        # get_title() wraps gspread's SpreadsheetNotFound as a SelectionError
        # with error_code "spreadsheet_not_found"
        translated_msg = translate_sortition_error(error)
        _update_selection_record(
            task_id,
            status=SelectionRunStatus.FAILED,
            log_message=translated_msg,
            error_message=translate_sortition_error_to_html(error),
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )
        return False, None, None, None, report
    except PermissionError:
        # the PermissionError raised by gspread has no text, so appears to be blank, leading to
        # no hint to the user as to what happened, so we deal with it differently here.
        error_msg = _(
            "Failed to load the spreadsheet due to permissions issues. Check the spreadsheet is shared with %(email)s",
            email=get_service_account_email(),
        )
        _update_selection_record(
            task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )
        return False, None, None, None, report
    except gspread.exceptions.APIError as error:
        error_msg = _gsheet_api_error_message(error)
        logger.warning(f"Google API error opening spreadsheet for task_id={task_id}: {error}")
        _update_selection_record(
            task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=str(escape(error_msg)),
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )
        return False, None, None, None, report

    try:
        _append_run_log(
            task_id,
            [
                _("Loading spreadsheet with title: %(title)s", title=spreadsheet_title),
                _("Loading targets from tab: %(tab_name)s", tab_name=data_source.feature_tab_name),
            ],
            session_factory=session_factory,
        )

        features, f_report = select_data.load_features(number_to_select)
        # print(f_report.as_text())
        report.add_report(f_report)
        assert features is not None

        num_features = len(features)
        num_values = sum(len(v) for v in features.values())
        min_select, max_select = minimum_selection(features), maximum_selection(features)
        _append_run_log(
            task_id,
            [
                _(
                    "Found %(num_features)s targets with a total of %(num_values)s values.",
                    num_features=num_features,
                    num_values=num_values,
                ),
                _(
                    "Minimum selection for targets is %(min_select)s, maximum is %(max_select)s.",
                    min_select=min_select,
                    max_select=max_select,
                ),
                _("Loading people from tab: %(tab_name)s", tab_name=data_source.people_tab_name),
            ],
            session_factory=session_factory,
        )

        people, p_report = select_data.load_people(settings, features)
        report.add_report(p_report)
        assert people is not None
        _append_run_log(
            task_id,
            [
                _("Loaded %(count)s people.", count=people.count),
            ],
            session_factory=session_factory,
        )

        if data_source.already_selected_tab_name:
            _append_run_log(
                task_id,
                [
                    _(
                        "Loading already selected from tab: %(tab_name)s",
                        tab_name=data_source.already_selected_tab_name,
                    ),
                ],
                session_factory=session_factory,
            )
        # always do this, as it gives a safe default
        already_selected, a_s_report = select_data.load_already_selected(settings)
        if data_source.already_selected_tab_name:
            report.add_report(a_s_report)
            _append_run_log(
                task_id,
                [
                    _("Loaded %(count)s already selected people.", count=already_selected.count),
                ],
                session_factory=session_factory,
            )

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED if final_task else SelectionRunStatus.RUNNING,
            log_messages=[
                _("Google Sheets load completed successfully."),
            ],
            completed_at=datetime.now(UTC) if final_task else None,
            run_report=report,
            session_factory=session_factory,
        )

        return True, features, people, already_selected, report
    except errors.SortitionBaseError as error:
        # Translate the error message using error codes and parameters
        translated_msg = translate_sortition_error(error)
        translated_html = translate_sortition_error_to_html(error)
        report.add_line(translated_msg)
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=translated_msg,
            error_message=translated_html,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return False, None, None, None, report

    except PermissionError:
        # the PermissionError raised by gspread has no text, so appears to be blank, leading to
        # no hint to the user as to what happened, so we deal with it differently here.
        service_account_email = get_service_account_email()
        error_msg = _(
            "Failed to load the spreadsheet due to permissions issues. Check the spreadsheet is shared with %(email)s",
            email=service_account_email,
        )
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return False, None, None, None, report
    except Exception as err:
        error_msg = _("Failed to load the spreadsheet: %(error)s", error=str(err))

        # TODO: just say "error occurred, contact admins" to the user, not str(err)
        report.add_line(error_msg)
        struct_logger.exception("load_gsheet failed", task_id=str(task_id))

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )

        return False, None, None, None, report


def _internal_run_select(
    task_id: uuid.UUID,
    features: FeatureCollection,
    people: people.People,
    settings: settings.Settings,
    number_people_wanted: int,
    test_selection: bool = False,
    already_selected: people.People | None = None,
    final_task: bool = True,
    session_factory: sessionmaker | None = None,
    progress_reporter: ProgressReporter | None = None,
) -> tuple[bool, list[frozenset[str]], RunReport]:
    report = RunReport()
    # Update SelectionRunRecord to running status
    log_suffix = _(": TEST only, do not use for real selection") if test_selection else ""
    _append_run_log(
        task_id,
        [
            _(
                "Starting selection algorithm for %(number)s people%(suffix)s",
                number=number_people_wanted,
                suffix=log_suffix,
            )
        ],
        session_factory=session_factory,
    )

    try:
        _append_run_log(
            task_id,
            [
                _(
                    "Running stratified selection with %(people_count)s people and %(features_count)s targets%(suffix)s",
                    people_count=people.count,
                    features_count=len(features),
                    suffix=log_suffix,
                )
            ],
            session_factory=session_factory,
        )

        success, selected_panels, report = run_stratification(
            features=features,
            people=people,
            number_people_wanted=number_people_wanted,
            settings=settings,
            test_selection=test_selection,
            already_selected=already_selected,
            progress_reporter=progress_reporter,
        )

        if success:
            # Convert frozensets to lists for JSON serialization
            selected_ids = [list(panel) for panel in selected_panels]
            _update_selection_record(
                task_id=task_id,
                status=SelectionRunStatus.COMPLETED if final_task else SelectionRunStatus.RUNNING,
                log_message=_(
                    "Selection completed successfully. Selected %(count)s panel(s).%(suffix)s",
                    count=len(selected_panels),
                    suffix=log_suffix,
                ),
                completed_at=datetime.now(UTC) if final_task else None,
                run_report=report,
                selected_ids=selected_ids,
                session_factory=session_factory,
            )
        else:
            error = report.last_error()
            if error:
                if isinstance(error, errors.SortitionBaseError):
                    error_message = translate_sortition_error_to_html(error)
                else:
                    error_message = str(error)
            else:
                error_message = _("Selection algorithm could not find panels meeting the specified criteria")
            _update_selection_record(
                task_id=task_id,
                status=SelectionRunStatus.FAILED,
                log_message=_("Selection algorithm failed to find suitable panels"),
                error_message=error_message,
                completed_at=datetime.now(UTC),
                run_report=report,
                session_factory=session_factory,
            )
        return success, selected_panels, report

    except Exception as err:
        error_msg = _("Selection task failed: %(error)s", error=str(err))

        # TODO: just say "error occurred, contact admins" to the user, not str(err)
        report.add_line(error_msg, ReportLevel.IMPORTANT)
        struct_logger.exception("run_gsheet_select failed", task_id=str(task_id))

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return False, [], report


def _internal_write_gsheet_results(
    task_id: uuid.UUID,
    select_data: adapters.SelectionData,
    features: FeatureCollection,
    people: people.People,
    already_selected: people.People | None,
    settings: settings.Settings,
    selected_panels: list[frozenset[str]],
    session_factory: sessionmaker | None = None,
    progress_reporter: ProgressReporter | None = None,
) -> RunReport:
    reporter = progress_reporter or NullProgressReporter()
    reporter.start_phase("write_gsheet", total=None)
    report = RunReport()
    _append_run_log(task_id, [_("About to write selected and remaining tabs")], session_factory=session_factory)
    try:
        # Format results
        selected_table, remaining_table, _o = selected_remaining_tables(
            full_people=people,
            people_selected=selected_panels[0],
            features=features,
            settings=settings,
            already_selected=already_selected,
            exclude_matching_addresses=False,
        )

        # Export to Google Sheets
        dupes, report = select_data.output_selected_remaining(
            people_selected_rows=selected_table,
            people_remaining_rows=remaining_table,
            settings=settings,
            already_selected=already_selected,
        )
        if dupes:
            # TODO: do something more with dupes? Maybe save to run record extra_info JSON???
            _append_run_log(
                task_id,
                [
                    _(
                        "In the remaining tab there are %(count)s people who share an address with "
                        "someone else selected or remaining. They are highlighted in orange.",
                        count=len(dupes),
                    ),
                ],
                session_factory=session_factory,
            )

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            log_message=_(
                "Successfully written %(selected_count)s selected and %(remaining_count)s remaining to spreadsheet.",
                selected_count=len(selected_table) - 1,
                remaining_count=len(remaining_table) - 1,
            ),
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )

        return report
    except Exception as err:
        error_msg = _("Writing results failed: %(error)s", error=str(err))

        # TODO: just say "error occurred, contact admins" to the user, not str(err)
        report.add_line(error_msg, ReportLevel.IMPORTANT)
        struct_logger.exception("write_selected failed", task_id=str(task_id))

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return report


def _internal_load_db(
    task_id: uuid.UUID,
    assembly_id: uuid.UUID,
    settings: settings.Settings,
    final_task: bool = True,
    session_factory: sessionmaker | None = None,
    targets_snapshot: list[dict[str, Any]] | None = None,
    number_to_select: int = 0,
) -> tuple[bool, FeatureCollection | None, people.People | None, people.People | None, RunReport]:
    """Load features, the pool, and the people already holding a place.

    With ``targets_snapshot`` the features come from that snapshot rather than
    the assembly's stored targets - a replacement selection runs on targets
    derived from them. Only then are the people already holding a place
    loaded, for the algorithm to keep their households out of the pool: an
    initial or test selection starts with nobody holding a place, so its
    already_selected is None.

    ``number_to_select`` is checked against the targets' mins and maxes as they
    load, so a target that cannot fit the selection is reported against that
    number rather than against another target.

    Returns (success, features, pool, already_selected, report).
    """
    report = RunReport()
    _update_selection_record(
        task_id=task_id,
        log_message=_("Starting database data load"),
        session_factory=session_factory,
    )
    try:
        with bootstrap(session_factory=session_factory) as uow:
            data_source = OpenDLPDataAdapter(uow, assembly_id, targets_snapshot=targets_snapshot)
            select_data = adapters.SelectionData(data_source)

            features, f_report = select_data.load_features(number_to_select)
            report.add_report(f_report)

            num_features = len(features)
            num_values = sum(len(v) for v in features.values())
            min_select, max_select = minimum_selection(features), maximum_selection(features)
            _append_run_log(
                task_id,
                [
                    _(
                        "Found %(num_features)s targets with %(num_values)s values.",
                        num_features=num_features,
                        num_values=num_values,
                    ),
                    _(
                        "Minimum selection for targets is %(min_select)s, maximum is %(max_select)s.",
                        min_select=min_select,
                        max_select=max_select,
                    ),
                    _("Loading respondents from database"),
                ],
                session_factory=session_factory,
            )

            loaded_people, p_report = select_data.load_people(settings, features)
            report.add_report(p_report)

            load_log = [_("Loaded %(count)s respondents.", count=loaded_people.count)]

            already_selected: people.People | None = None
            if targets_snapshot is not None:
                already_selected, a_report = select_data.load_already_selected(settings)
                report.add_report(a_report)
                load_log.append(
                    ngettext(
                        "%(num)s person already holds a place.",
                        "%(num)s people already hold a place.",
                        already_selected.count,
                    )
                )

            _append_run_log(task_id, load_log, session_factory=session_factory)

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED if final_task else SelectionRunStatus.RUNNING,
            log_messages=[_("Database load completed successfully.")],
            completed_at=datetime.now(UTC) if final_task else None,
            run_report=report,
            session_factory=session_factory,
        )
        return True, features, loaded_people, already_selected, report

    except errors.SortitionBaseError as error:
        translated_msg = translate_sortition_error(error)
        translated_html = translate_sortition_error_to_html(error)
        report.add_line(translated_msg)
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=translated_msg,
            error_message=translated_html,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return False, None, None, None, report

    except Exception as err:
        error_msg = _("Failed to load data from database: %(error)s", error=str(err))
        report.add_line(error_msg)
        struct_logger.exception("load_db failed", task_id=str(task_id))
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return False, None, None, None, report


def _internal_write_db_results(
    task_id: uuid.UUID,
    assembly_id: uuid.UUID,
    full_people: people.People,
    selected_panels: list[frozenset[str]],
    session_factory: sessionmaker | None = None,
) -> RunReport:
    report = RunReport()
    _append_run_log(
        task_id,
        [_("Writing selection results to database")],
        session_factory=session_factory,
    )
    try:
        selected_ext_ids = list(selected_panels[0])
        remaining_ext_ids = [key for key in full_people if key not in selected_panels[0]]

        selected_count = len(selected_ext_ids)
        remaining_count = len(remaining_ext_ids)

        with bootstrap(session_factory=session_factory) as uow:
            run_record = uow.selection_run_records.get_by_task_id(task_id)
            if run_record is None or run_record.user_id is None:
                raise SelectionRunRecordNotFoundError(f"Selection run {task_id} not found or has no user_id")
            uow.respondents.bulk_mark_as_selected(assembly_id, selected_ext_ids, task_id, run_record.user_id)
            uow.record(RespondentsChanged(assembly_id))
            uow.commit()

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            log_message=_(
                "Successfully selected %(selected_count)s people. %(remaining_count)s remain in pool.",
                selected_count=selected_count,
                remaining_count=remaining_count,
            ),
            completed_at=datetime.now(UTC),
            run_report=report,
            remaining_ids=remaining_ext_ids,
            session_factory=session_factory,
        )
        return report

    except Exception as err:
        error_msg = _("Writing results to database failed: %(error)s", error=str(err))
        report.add_line(error_msg, ReportLevel.IMPORTANT)
        struct_logger.exception("write_db_results failed", task_id=str(task_id))
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            run_report=report,
            session_factory=session_factory,
        )
        return report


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
    session_factory: sessionmaker | None = None,
    targets_snapshot: list[dict[str, Any]] | None = None,
) -> tuple[bool, list[frozenset[str]], RunReport]:
    report = RunReport()
    if not _claim_assembly_for_writing(task_id, report, session_factory=session_factory):
        return False, [], report
    _set_up_celery_logging(task_id, session_factory=session_factory)
    reporter = DatabaseProgressReporter(task_id=task_id, session_factory=session_factory)

    success, features, loaded_people, already_selected, load_report = _internal_load_db(
        task_id=task_id,
        assembly_id=assembly_id,
        settings=settings,
        final_task=False,
        session_factory=session_factory,
        targets_snapshot=targets_snapshot,
        number_to_select=number_people_wanted,
    )
    report.add_report(load_report)
    if not success:
        return False, [], report
    assert features is not None
    assert loaded_people is not None

    success, selected_panels, select_report = _internal_run_select(
        task_id=task_id,
        features=features,
        people=loaded_people,
        settings=settings,
        number_people_wanted=number_people_wanted,
        test_selection=test_selection,
        already_selected=already_selected,
        final_task=False,
        session_factory=session_factory,
        progress_reporter=reporter,
    )
    report.add_report(select_report)
    if not success:
        return False, [], report

    write_report = _internal_write_db_results(
        task_id=task_id,
        assembly_id=assembly_id,
        full_people=loaded_people,
        selected_panels=selected_panels,
        session_factory=session_factory,
    )
    report.add_report(write_report)

    return success, selected_panels, report


@app.task(bind=True, on_failure=_on_task_failure)
def load_gsheet(
    self: Task,
    task_id: uuid.UUID,
    data_source: adapters.GSheetDataSource | CSVGSheetDataSource,
    settings: settings.Settings,
    session_factory: sessionmaker | None = None,
) -> tuple[bool, FeatureCollection | None, people.People | None, people.People | None, RunReport]:
    # A load only reads, so it is not claimed, but it still must not run for a
    # record that was cancelled or failed before a worker picked it up.
    report = RunReport()
    if not _start_unclaimed_run(task_id, report, session_factory=session_factory):
        return False, None, None, None, report
    _set_up_celery_logging(task_id, session_factory=session_factory)
    reporter = DatabaseProgressReporter(task_id=task_id, session_factory=session_factory)
    select_data = adapters.SelectionData(data_source)
    return _internal_load_gsheet(
        task_id=task_id,
        select_data=select_data,
        settings=settings,
        final_task=True,
        session_factory=session_factory,
        progress_reporter=reporter,
    )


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
    session_factory: sessionmaker | None = None,
) -> tuple[bool, list[frozenset[str]], RunReport]:
    report = RunReport()
    if not _claim_assembly_for_writing(task_id, report, session_factory=session_factory):
        return False, [], report
    _set_up_celery_logging(task_id, session_factory=session_factory)
    reporter = DatabaseProgressReporter(task_id=task_id, session_factory=session_factory)
    select_data = adapters.SelectionData(data_source, gen_rem_tab=gen_rem_tab)
    success, features, people, already_selected, load_report = _internal_load_gsheet(
        task_id=task_id,
        select_data=select_data,
        settings=settings,
        final_task=False,
        session_factory=session_factory,
        progress_reporter=reporter,
        number_to_select=number_people_wanted,
    )
    report.add_report(load_report)
    if not success:
        return False, [], report
    assert features is not None
    assert people is not None

    success, selected_panels, select_report = _internal_run_select(
        task_id=task_id,
        features=features,
        people=people,
        settings=settings,
        number_people_wanted=number_people_wanted,
        test_selection=test_selection,
        already_selected=already_selected,
        final_task=False,
        session_factory=session_factory,
        progress_reporter=reporter,
    )
    report.add_report(select_report)
    if not success:
        return False, [], report

    # write back to the spreadsheet
    write_report = _internal_write_gsheet_results(
        task_id=task_id,
        select_data=select_data,
        features=features,
        people=people,
        already_selected=already_selected,
        settings=settings,
        selected_panels=selected_panels,
        session_factory=session_factory,
        progress_reporter=reporter,
    )
    report.add_report(write_report)

    return success, selected_panels, report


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
    session_factory: sessionmaker | None = None,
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
        with bootstrap(session_factory=session_factory) as uow:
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
    session_factory: sessionmaker | None = None,
) -> tuple[bool, list[str], RunReport]:
    """
    Manage (list or delete) old output tabs in the spreadsheet.

    Args:
        self: Celery task instance (auto-injected when bind=True)
        task_id: UUID of the task for tracking
        data_source: Data source with access to spreadsheet
        dry_run: If True, list tabs without deleting. If False, delete them.
        session_factory: Optional session factory for database operations

    Returns:
        Tuple of (success: bool, tab_names: list[str], report: RunReport)
    """
    report = RunReport()
    # A listing only reads, so it is not claimed; a delete writes, so it is.
    # Either way the record has moved to RUNNING if this returns True.
    started = (
        _start_unclaimed_run(task_id, report, session_factory=session_factory)
        if dry_run
        else _claim_assembly_for_writing(task_id, report, session_factory=session_factory)
    )
    if not started:
        return False, [], report
    _set_up_celery_logging(task_id, session_factory=session_factory)

    action = _("listing") if dry_run else _("deleting")
    _update_selection_record(
        task_id=task_id,
        log_message=_("Starting task to %(action)s old output tabs", action=action),
        session_factory=session_factory,
    )

    try:
        if not dry_run:
            data_source.require_writable()
        # Call delete_old_output_tabs method
        tab_names = data_source.delete_old_output_tabs(dry_run=dry_run)

        # Log what was found/deleted
        if len(tab_names) == 0:
            log_message = _("No old output tabs found")
        elif dry_run:
            log_message = _("Found %(count)s old output tab(s) that can be deleted", count=len(tab_names))
        else:
            log_message = _("Successfully deleted %(count)s old output tab(s)", count=len(tab_names))

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            log_message=log_message,
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )

        return True, tab_names, report

    except errors.SortitionBaseError as error:
        translated_msg = translate_sortition_error(error)
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=translated_msg,
            error_message=translate_sortition_error_to_html(error),
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )
        return False, [], report

    except gspread.exceptions.APIError as error:
        error_msg = _gsheet_api_error_message(error)
        logger.warning(f"Google API error managing old tabs for task_id={task_id}: {error}")
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=str(escape(error_msg)),
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )
        return False, [], report

    except PermissionError:
        # the PermissionError raised by gspread has no text, so appears to be blank, leading to
        # no hint to the user as to what happened, so we deal with it differently here.
        service_account_email = get_service_account_email()
        error_msg = _(
            "Failed to load the spreadsheet due to permissions issues. Check the spreadsheet is shared with %(email)s",
            email=service_account_email,
        )
        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )

        return False, [], report

    except Exception as err:
        error_msg = _("Failed to %(action)s old tabs: %(error)s", action=action, error=str(err))

        report.add_line(error_msg)
        struct_logger.exception("manage_old_tabs failed", task_id=str(task_id))

        _update_selection_record(
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            log_message=error_msg,
            error_message=error_msg,
            completed_at=datetime.now(UTC),
            session_factory=session_factory,
        )

        return False, [], report


@app.task
def cleanup_orphaned_tasks(session_factory: sessionmaker | None = None) -> dict[str, int]:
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
        with bootstrap(session_factory=session_factory) as uow:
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
def monitor_selection_periodic(session_factory: sessionmaker | None = None) -> dict[str, Any]:
    """Periodic heartbeat — run one full monitor selection (every 15 minutes)."""
    with bootstrap(session_factory=session_factory) as uow:
        result = run_monitoring_selection(uow, get_task_runner())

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
    session_factory: sessionmaker | None = None,
    keep_successful: int = 500,
    keep_failed: int = 40,
) -> int:
    """Prune monitor SelectionRunRecords, keeping the newest ``keep_successful`` completed
    and ``keep_failed`` failed/cancelled runs (in-flight runs are always kept)."""
    assembly_id = config.get_monitor_assembly_id()
    if assembly_id is None:
        return 0

    with bootstrap(session_factory=session_factory) as uow:
        deleted = uow.selection_run_records.prune_by_status(
            assembly_id, keep_successful=keep_successful, keep_failed=keep_failed
        )
        uow.commit()
    logger.info(f"prune_monitor_run_records: deleted {deleted} record(s)")
    return deleted
