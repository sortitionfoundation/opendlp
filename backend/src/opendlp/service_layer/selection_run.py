"""ABOUTME: The steps of a selection run, from the database or a Google Sheet: claim, load, select, record the outcome
ABOUTME: A Celery task opens a UnitOfWork around each step that touches the database; messages go to a RunLog"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import gspread
import structlog
from markupsafe import escape
from sortition_algorithms import RunReport, adapters, errors, run_stratification, selected_remaining_tables, settings
from sortition_algorithms.features import FeatureCollection, maximum_selection, minimum_selection
from sortition_algorithms.people import People
from sortition_algorithms.progress import ProgressReporter
from sortition_algorithms.utils import ReportLevel
from sqlalchemy.orm.attributes import flag_modified

from opendlp.adapters.sortition_algorithms import CSVGSheetDataSource
from opendlp.adapters.sortition_data_adapter import OpenDLPDataAdapter
from opendlp.domain.activity_events import RunFailureReason
from opendlp.domain.activity_log import Actor
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.events import RespondentsChanged
from opendlp.domain.value_objects import SelectionRunStatus
from opendlp.service_layer.error_translation import (
    translate_not_native_gsheet,
    translate_sortition_error,
    translate_sortition_error_to_html,
)
from opendlp.service_layer.exceptions import SelectionRunRecordNotFoundError
from opendlp.service_layer.run_activity import record_old_tabs_deleted, record_run_failed, record_selection_completed
from opendlp.service_layer.run_log import RunLog
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.service_layer.writing_guard import unfinished_writing_runs
from opendlp.translations import gettext as _
from opendlp.translations import ngettext

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class RunFailure:
    """Why a step of a run failed: a line for its log, and the message the user is shown."""

    log_message: str
    error_message: str


@dataclass(frozen=True)
class LoadedData:
    """What a selection runs on."""

    features: FeatureCollection
    people: People
    # The people already holding a place, for a replacement selection; None otherwise.
    already_selected: People | None


def _add_report(record: SelectionRunRecord, report: RunReport) -> None:
    """Add to the record's report, which is changed in place, so SQLAlchemy has to be told."""
    record.add_report(report)
    if hasattr(record, "_sa_instance_state"):
        flag_modified(record, "run_report")


def _locked_record(uow: AbstractUnitOfWork, task_id: uuid.UUID) -> SelectionRunRecord:
    """The run's record, locked. From here on the work is put down to whoever started the run."""
    record = uow.selection_run_records.get_for_update(task_id)
    if record is None:
        raise SelectionRunRecordNotFoundError(f"SelectionRunRecord with task_id {task_id} not found")
    if record.user_id is not None:
        uow.act_as(Actor.user(record.user_id))
    return record


def _refuse_if_no_longer_pending(record: SelectionRunRecord, report: RunReport, kind: str) -> bool:
    """Return True, having said why in ``report`` and the log, if the record has left PENDING.

    A record leaves PENDING before its task starts when the user cancels it,
    when the cleanup job fails it as stuck, or when the publish was reported
    as failed but reached the broker anyway. The task must then not run.
    """
    if record.is_pending:
        return False
    logger.warning(
        f"{kind} task not started: its record is no longer pending",
        task_id=str(record.task_id),
        assembly_id=str(record.assembly_id),
        status=record.status.value,
    )
    report.add_line(_("This task was cancelled or failed before it started"))
    return True


def start_unclaimed_run(uow: AbstractUnitOfWork, task_id: uuid.UUID, report: RunReport) -> bool:
    """Mark a read-only run RUNNING, unless its record is no longer PENDING.

    A task that only reads (a load, a listing of old tabs) does not claim the
    assembly, but it must still not run - or move a FAILED or CANCELLED record
    to RUNNING and on to COMPLETED - once its record has been finished. Returns
    False, leaving the record alone, in that case. Call it before the run log
    handler is installed, for the same reason as the claim.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    record = _locked_record(uow, task_id)
    if _refuse_if_no_longer_pending(record, report, "Read-only"):
        return False
    record.status = SelectionRunStatus.RUNNING
    uow.commit()
    return True


def claim_assembly_for_writing(uow: AbstractUnitOfWork, task_id: uuid.UUID, report: RunReport) -> bool:
    """Mark this run RUNNING unless another writing run on its assembly is unfinished.

    Returns False, having marked the record FAILED and added the reason to
    ``report``, when something else holds the assembly. Also returns False,
    leaving the record alone, when the record is no longer PENDING: the user
    cancelled it, or the cleanup job failed it as stuck, before the worker
    picked the task up. Call it before the run log handler is installed, so
    nothing logged here can move a record that has just been failed back to
    RUNNING.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    record = _locked_record(uow, task_id)
    if _refuse_if_no_longer_pending(record, report, "Writing"):
        return False

    blocking = unfinished_writing_runs(uow, record.assembly_id, exclude_task_id=task_id)
    if blocking:
        error_msg = _(
            "Another task was already writing to this project when this one started: %(task)s",
            task=blocking[0].task_type_verbose,
        )
        logger.warning(
            "Writing task refused: assembly held by another run",
            task_id=str(task_id),
            assembly_id=str(record.assembly_id),
            blocking_task_id=str(blocking[0].task_id),
        )
        report.add_line(error_msg)
        record.status = SelectionRunStatus.FAILED
        uow.selection_run_records.append_log(task_id, error_msg)
        record.error_message = error_msg
        record.completed_at = datetime.now(UTC)
        record_run_failed(uow, record, RunFailureReason.BLOCKED)
        uow.commit()
        return False

    record.status = SelectionRunStatus.RUNNING
    uow.commit()
    return True


def run_applies_address_check(uow: AbstractUnitOfWork, task_id: uuid.UUID) -> bool:
    """Whether this run leaves out respondents whose address check is not OK.

    Read from the run record, which is the one statement of what the run did:
    it was decided, from the project's switch and the choice of the person
    starting the run, when the run was started.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    record = uow.selection_run_records.get_by_task_id(task_id)
    if record is None:
        return False
    return bool((record.settings_used.get("address_check") or {}).get("applied", False))


def load_db_selection_data(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    settings: settings.Settings,
    report: RunReport,
    *,
    run_log: RunLog,
    address_check: bool,
    targets_snapshot: list[dict[str, Any]] | None = None,
    number_to_select: int = 0,
) -> LoadedData | RunFailure:
    """Load the targets, the pool, and the people already holding a place, from the database.

    With ``targets_snapshot`` the features come from that snapshot rather than
    the assembly's stored targets - a replacement selection runs on targets
    derived from them. Only then are the people already holding a place
    loaded, for the algorithm to keep their households out of the pool: an
    initial or test selection starts with nobody holding a place, so its
    already_selected is None.

    ``number_to_select`` is checked against the targets' mins and maxes as they
    load, so a target that cannot fit the selection is reported against that
    number rather than against another target.

    With ``address_check`` the pool is only the respondents whose address check
    is OK. The people already holding a place are loaded whatever theirs says.

    Only reads. The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    run_log.add(_("Starting database data load"))
    try:
        data_source = OpenDLPDataAdapter(
            uow, assembly_id, address_check=address_check, targets_snapshot=targets_snapshot
        )
        select_data = adapters.SelectionData(data_source)

        features, f_report = select_data.load_features(number_to_select)
        report.add_report(f_report)
        run_log.add(
            _(
                "Found %(num_features)s targets with %(num_values)s values.",
                num_features=len(features),
                num_values=sum(len(v) for v in features.values()),
            ),
            _(
                "Minimum selection for targets is %(min_select)s, maximum is %(max_select)s.",
                min_select=minimum_selection(features),
                max_select=maximum_selection(features),
            ),
            _("Loading respondents from database"),
        )

        loaded_people, p_report = select_data.load_people(settings, features)
        report.add_report(p_report)
        load_log = [_("Loaded %(count)s respondents.", count=loaded_people.count)]

        already_selected: People | None = None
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
        load_log.append(_("Database load completed successfully."))
        run_log.add(*load_log)
        return LoadedData(features=features, people=loaded_people, already_selected=already_selected)

    except errors.SortitionBaseError as error:
        translated_msg = translate_sortition_error(error)
        report.add_line(translated_msg)
        return RunFailure(log_message=translated_msg, error_message=translate_sortition_error_to_html(error))

    except Exception as err:
        error_msg = _("Failed to load data from database: %(error)s", error=str(err))
        report.add_line(error_msg)
        logger.exception("load_db failed", assembly_id=str(assembly_id))
        return RunFailure(log_message=error_msg, error_message=error_msg)


def run_selection(
    loaded: LoadedData,
    settings: settings.Settings,
    report: RunReport,
    *,
    number_people_wanted: int,
    test_selection: bool,
    run_log: RunLog,
    progress: ProgressReporter,
) -> list[frozenset[str]] | RunFailure:
    """Run the stratified selection algorithm and return its panels.

    Opens no UnitOfWork, and the caller must not hold one open: the algorithm
    can run for minutes.
    """
    log_suffix = _(": TEST only, do not use for real selection") if test_selection else ""
    run_log.add(
        _(
            "Starting selection algorithm for %(number)s people%(suffix)s",
            number=number_people_wanted,
            suffix=log_suffix,
        ),
        _(
            "Running stratified selection with %(people_count)s people and %(features_count)s targets%(suffix)s",
            people_count=loaded.people.count,
            features_count=len(loaded.features),
            suffix=log_suffix,
        ),
    )
    try:
        success, selected_panels, run_report = run_stratification(
            features=loaded.features,
            people=loaded.people,
            number_people_wanted=number_people_wanted,
            settings=settings,
            test_selection=test_selection,
            already_selected=loaded.already_selected,
            progress_reporter=progress,
        )
    except Exception as err:
        error_msg = _("Selection task failed: %(error)s", error=str(err))
        # TODO: just say "error occurred, contact admins" to the user, not str(err)
        report.add_line(error_msg, ReportLevel.IMPORTANT)
        logger.exception("selection algorithm failed")
        return RunFailure(log_message=error_msg, error_message=error_msg)

    report.add_report(run_report)
    if not success:
        error = run_report.last_error()
        if error is None:
            error_message = _("Selection algorithm could not find panels meeting the specified criteria")
        elif isinstance(error, errors.SortitionBaseError):
            error_message = translate_sortition_error_to_html(error)
        else:
            error_message = str(error)
        return RunFailure(
            log_message=_("Selection algorithm failed to find suitable panels"), error_message=error_message
        )

    run_log.add(
        _(
            "Selection completed successfully. Selected %(count)s panel(s).%(suffix)s",
            count=len(selected_panels),
            suffix=log_suffix,
        )
    )
    return selected_panels


def record_db_selection(
    uow: AbstractUnitOfWork,
    task_id: uuid.UUID,
    assembly_id: uuid.UUID,
    pool: People,
    selected_panels: list[frozenset[str]],
    report: RunReport,
) -> bool:
    """Mark the selected respondents and complete the run, in one transaction.

    Returns False, writing nothing but a line in the log, when the run has
    already finished - cancelled, or failed by the cleanup job or the health
    check while the algorithm ran - so its respondents are not marked as
    selected for a run the history shows as stopped.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    record = _locked_record(uow, task_id)
    if record.has_finished:
        uow.selection_run_records.append_log(
            task_id, _("The selection finished after this run was stopped, so its result was not saved.")
        )
        report.add_line(_("The selection finished after this run was stopped, so its result was not saved."))
        uow.commit()
        return False
    if record.user_id is None:
        raise SelectionRunRecordNotFoundError(f"Selection run {task_id} has no user_id")

    selected_ext_ids = list(selected_panels[0])
    remaining_ext_ids = [key for key in pool if key not in selected_panels[0]]
    uow.respondents.bulk_mark_as_selected(assembly_id, selected_ext_ids, task_id, record.user_id)
    uow.record(RespondentsChanged(assembly_id))
    record_selection_completed(uow, record, selected_count=len(selected_ext_ids))

    record.status = SelectionRunStatus.COMPLETED
    record.completed_at = datetime.now(UTC)
    record.selected_ids = [list(panel) for panel in selected_panels]
    record.remaining_ids = remaining_ext_ids
    _add_report(record, report)
    record.progress = None
    uow.selection_run_records.append_log(
        task_id,
        _(
            "Successfully selected %(selected_count)s people. %(remaining_count)s remain in pool.",
            selected_count=len(selected_ext_ids),
            remaining_count=len(remaining_ext_ids),
        ),
    )
    uow.commit()
    return True


def fail_run(uow: AbstractUnitOfWork, task_id: uuid.UUID, failure: RunFailure, report: RunReport) -> None:
    """Mark the run FAILED, unless it has already finished.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    record = _locked_record(uow, task_id)
    uow.selection_run_records.append_log(task_id, failure.log_message)
    if not record.has_finished:
        record.status = SelectionRunStatus.FAILED
        record.error_message = failure.error_message
        record.completed_at = datetime.now(UTC)
        _add_report(record, report)
        record.progress = None
        record_run_failed(uow, record, RunFailureReason.ERROR)
    uow.commit()


def complete_run(
    uow: AbstractUnitOfWork,
    task_id: uuid.UUID,
    report: RunReport,
    *,
    log_message: str = "",
    selected_ids: list[list[str]] | None = None,
    deleted_tab_count: int | None = None,
) -> bool:
    """Mark the run COMPLETED, unless it has already finished.

    The activity log gets how many people were selected or tabs deleted, for a
    run that did either.

    Returns False, adding only ``log_message`` to the log, when the run was
    cancelled or failed while the task worked. For a task whose work is
    outside the database - tabs written to a Google spreadsheet - that work is
    done by then, and the log says so.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    record = _locked_record(uow, task_id)
    if log_message:
        uow.selection_run_records.append_log(task_id, log_message)
    if record.has_finished:
        uow.commit()
        return False
    record.status = SelectionRunStatus.COMPLETED
    record.completed_at = datetime.now(UTC)
    if selected_ids is not None:
        record.selected_ids = selected_ids
        record_selection_completed(uow, record, selected_count=len(selected_ids[0]) if selected_ids else 0)
    if deleted_tab_count is not None:
        record_old_tabs_deleted(uow, record, count=deleted_tab_count)
    _add_report(record, report)
    record.progress = None
    uow.commit()
    return True


def gsheet_api_error_message(err: gspread.exceptions.APIError, service_account_email: str) -> str:
    """Turn a raw gspread APIError into a message a user can act on.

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
        email=service_account_email,
    )


def _permission_failure(service_account_email: str) -> RunFailure:
    # The PermissionError raised by gspread has no text, so it would give the
    # user no hint of what happened.
    error_msg = _(
        "Failed to load the spreadsheet due to permissions issues. Check the spreadsheet is shared with %(email)s",
        email=service_account_email,
    )
    return RunFailure(log_message=error_msg, error_message=error_msg)


def _open_gsheet(
    data_source: adapters.GSheetDataSource | CSVGSheetDataSource, service_account_email: str
) -> str | RunFailure:
    """Open the spreadsheet and return its title, or say why it cannot be used for a selection.

    Opening it is where every access problem surfaces: wrong URL, not shared,
    uploaded .xlsx, Google outage. A selection always writes output tabs, so a
    read-only share is refused now rather than after the selection has run.
    """
    try:
        title = data_source.get_title()
        data_source.require_writable()
        return title
    except errors.NotNativeGoogleSheetError as error:
        user_msg = translate_not_native_gsheet(
            file_name=error.file_name, common_name=error.common_name_for(error.mimetype)
        )
        return RunFailure(log_message=error.message, error_message=user_msg)
    except errors.SortitionBaseError as error:
        # get_title() wraps gspread's SpreadsheetNotFound as a SelectionError
        # with error_code "spreadsheet_not_found"
        return RunFailure(
            log_message=translate_sortition_error(error), error_message=translate_sortition_error_to_html(error)
        )
    except PermissionError:
        return _permission_failure(service_account_email)
    except gspread.exceptions.APIError as error:
        error_msg = gsheet_api_error_message(error, service_account_email)
        logger.warning("Google API error opening spreadsheet", error=str(error))
        return RunFailure(log_message=error_msg, error_message=str(escape(error_msg)))


def load_gsheet_selection_data(
    select_data: adapters.SelectionData,
    settings: settings.Settings,
    report: RunReport,
    *,
    run_log: RunLog,
    progress: ProgressReporter,
    service_account_email: str,
    number_to_select: int = 0,
) -> LoadedData | RunFailure:
    """Load the targets, the pool and the people already selected from a Google Sheet.

    ``number_to_select`` is checked against the targets' mins and maxes as they
    load. A load that only reads, with no selection to follow, leaves it at 0.
    Touches no database. Nothing may escape: a user would see only the Celery
    failure callback's "Task failed with exception".
    """
    progress.start_phase("read_gsheet", total=None)
    data_source = select_data.data_source
    assert isinstance(data_source, adapters.GSheetDataSource | CSVGSheetDataSource)
    run_log.add(_("Starting Google Sheets load task"))
    title = _open_gsheet(data_source, service_account_email)
    if isinstance(title, RunFailure):
        return title

    try:
        run_log.add(
            _("Loading spreadsheet with title: %(title)s", title=title),
            _("Loading targets from tab: %(tab_name)s", tab_name=data_source.feature_tab_name),
        )
        features, f_report = select_data.load_features(number_to_select)
        report.add_report(f_report)
        run_log.add(
            _(
                "Found %(num_features)s targets with a total of %(num_values)s values.",
                num_features=len(features),
                num_values=sum(len(v) for v in features.values()),
            ),
            _(
                "Minimum selection for targets is %(min_select)s, maximum is %(max_select)s.",
                min_select=minimum_selection(features),
                max_select=maximum_selection(features),
            ),
            _("Loading people from tab: %(tab_name)s", tab_name=data_source.people_tab_name),
        )

        loaded_people, p_report = select_data.load_people(settings, features)
        report.add_report(p_report)
        run_log.add(_("Loaded %(count)s people.", count=loaded_people.count))

        if data_source.already_selected_tab_name:
            run_log.add(
                _("Loading already selected from tab: %(tab_name)s", tab_name=data_source.already_selected_tab_name)
            )
        # always do this, as it gives a safe default
        already_selected, a_s_report = select_data.load_already_selected(settings)
        if data_source.already_selected_tab_name:
            report.add_report(a_s_report)
            run_log.add(_("Loaded %(count)s already selected people.", count=already_selected.count))

        run_log.add(_("Google Sheets load completed successfully."))
        return LoadedData(features=features, people=loaded_people, already_selected=already_selected)

    except errors.SortitionBaseError as error:
        translated_msg = translate_sortition_error(error)
        report.add_line(translated_msg)
        return RunFailure(log_message=translated_msg, error_message=translate_sortition_error_to_html(error))
    except PermissionError:
        return _permission_failure(service_account_email)
    except Exception as err:
        error_msg = _("Failed to load the spreadsheet: %(error)s", error=str(err))
        # TODO: just say "error occurred, contact admins" to the user, not str(err)
        report.add_line(error_msg)
        logger.exception("load_gsheet failed")
        return RunFailure(log_message=error_msg, error_message=error_msg)


def write_gsheet_selection(
    select_data: adapters.SelectionData,
    loaded: LoadedData,
    selected_panels: list[frozenset[str]],
    settings: settings.Settings,
    report: RunReport,
    *,
    run_log: RunLog,
    progress: ProgressReporter,
) -> str | RunFailure:
    """Write the selected and remaining tabs to the spreadsheet; return the line saying so for the log."""
    progress.start_phase("write_gsheet", total=None)
    run_log.add(_("About to write selected and remaining tabs"))
    try:
        selected_table, remaining_table, _o = selected_remaining_tables(
            full_people=loaded.people,
            people_selected=selected_panels[0],
            features=loaded.features,
            settings=settings,
            already_selected=loaded.already_selected,
            exclude_matching_addresses=False,
        )
        dupes, write_report = select_data.output_selected_remaining(
            people_selected_rows=selected_table,
            people_remaining_rows=remaining_table,
            settings=settings,
            already_selected=loaded.already_selected,
        )
        report.add_report(write_report)
    except Exception as err:
        error_msg = _("Writing results failed: %(error)s", error=str(err))
        # TODO: just say "error occurred, contact admins" to the user, not str(err)
        report.add_line(error_msg, ReportLevel.IMPORTANT)
        logger.exception("write_selected failed")
        return RunFailure(log_message=error_msg, error_message=error_msg)

    if dupes:
        run_log.add(
            _(
                "In the remaining tab there are %(count)s people who share an address with "
                "someone else selected or remaining. They are highlighted in orange.",
                count=len(dupes),
            )
        )
    return _(
        "Successfully written %(selected_count)s selected and %(remaining_count)s remaining to spreadsheet.",
        selected_count=len(selected_table) - 1,
        remaining_count=len(remaining_table) - 1,
    )


def manage_gsheet_old_tabs(
    data_source: adapters.GSheetDataSource | CSVGSheetDataSource,
    report: RunReport,
    *,
    dry_run: bool,
    run_log: RunLog,
    service_account_email: str,
) -> tuple[list[str], str] | RunFailure:
    """List, or with ``dry_run`` False delete, the old output tabs; return their names and a line for the log."""
    action = _("listing") if dry_run else _("deleting")
    run_log.add(_("Starting task to %(action)s old output tabs", action=action))
    try:
        if not dry_run:
            data_source.require_writable()
        tab_names = data_source.delete_old_output_tabs(dry_run=dry_run)
    except errors.SortitionBaseError as error:
        return RunFailure(
            log_message=translate_sortition_error(error), error_message=translate_sortition_error_to_html(error)
        )
    except gspread.exceptions.APIError as error:
        error_msg = gsheet_api_error_message(error, service_account_email)
        logger.warning("Google API error managing old tabs", error=str(error))
        return RunFailure(log_message=error_msg, error_message=str(escape(error_msg)))
    except PermissionError:
        return _permission_failure(service_account_email)
    except Exception as err:
        error_msg = _("Failed to %(action)s old tabs: %(error)s", action=action, error=str(err))
        report.add_line(error_msg)
        logger.exception("manage_old_tabs failed")
        return RunFailure(log_message=error_msg, error_message=error_msg)

    if not tab_names:
        return tab_names, _("No old output tabs found")
    if dry_run:
        return tab_names, _("Found %(count)s old output tab(s) that can be deleted", count=len(tab_names))
    return tab_names, _("Successfully deleted %(count)s old output tab(s)", count=len(tab_names))
