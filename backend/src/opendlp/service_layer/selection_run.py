"""ABOUTME: The steps of a selection run: claim its record, load the data, run the algorithm, record the outcome
ABOUTME: A Celery task opens a UnitOfWork around each step that touches the database; messages go to a RunLog"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sortition_algorithms import RunReport, adapters, errors, run_stratification, settings
from sortition_algorithms.features import FeatureCollection, maximum_selection, minimum_selection
from sortition_algorithms.people import People
from sortition_algorithms.progress import ProgressReporter
from sortition_algorithms.utils import ReportLevel
from sqlalchemy.orm.attributes import flag_modified

from opendlp.adapters.sortition_data_adapter import OpenDLPDataAdapter
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.events import RespondentsChanged
from opendlp.domain.value_objects import SelectionRunStatus
from opendlp.service_layer.error_translation import translate_sortition_error, translate_sortition_error_to_html
from opendlp.service_layer.exceptions import SelectionRunRecordNotFoundError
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
    record = uow.selection_run_records.get_for_update(task_id)
    if record is None:
        raise SelectionRunRecordNotFoundError(f"SelectionRunRecord with task_id {task_id} not found")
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
        uow.commit()
        return False

    record.status = SelectionRunStatus.RUNNING
    uow.commit()
    return True


def load_db_selection_data(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    settings: settings.Settings,
    report: RunReport,
    *,
    run_log: RunLog,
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

    Only reads. The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    run_log.add(_("Starting database data load"))
    try:
        data_source = OpenDLPDataAdapter(uow, assembly_id, targets_snapshot=targets_snapshot)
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
    uow.commit()
