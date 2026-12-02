"""ABOUTME: Backoffice routes for CRUD operations on assembly targets
ABOUTME: Provides target viewing, editing, CSV upload, and deletion under /backoffice/project/*/targets"""

import contextlib
import uuid
from typing import Any

import structlog
from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue
from flask_login import current_user, login_required

from opendlp import bootstrap
from opendlp.adapters.tabular_export import AbstractGSheetExportTarget, CsvExportTarget
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.assembly_export_gsheet import default_worksheet_name
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.value_objects import SelectionTaskType
from opendlp.entrypoints.context_processors import get_service_account_email
from opendlp.entrypoints.data_source_urls import data_source_return_url
from opendlp.entrypoints.decorators import require_project_permission
from opendlp.entrypoints.gsheet_export_flow import run_gsheet_export_flow
from opendlp.entrypoints.save_all_parser import errors_by_field, parse_save_all_targets, pending_categories
from opendlp.entrypoints.scroll_utils import redirect_preserving_scroll
from opendlp.service_layer.assembly_service import (
    CSVUploadStatus,
    determine_data_source,
    get_assembly_gsheet,
    get_assembly_with_permissions,
    get_csv_upload_status,
    get_tab_enabled_states,
    stored_data_source,
)
from opendlp.service_layer.constants import MAX_DISTINCT_VALUES_FOR_AUTO_ADD
from opendlp.service_layer.exceptions import (
    FieldDefinitionConflictError,
    InsufficientPermissions,
    InvalidSelection,
    NotFoundError,
    ServiceLayerError,
)
from opendlp.service_layer.permissions import project_permissions_for
from opendlp.service_layer.respondent_service import get_respondent_attribute_value_counts
from opendlp.service_layer.sortition import get_selection_to_rerun, start_db_select_task
from opendlp.service_layer.target_checking import check_targets_detailed
from opendlp.service_layer.target_export_service import (
    EXPORT_KIND,
    export_targets,
    export_targets_to_gsheet,
    get_targets_gsheet_config,
)
from opendlp.service_layer.target_respondent_helpers import (
    build_respondent_counts,
    build_selected_counts,
    get_assembly_respondent_attribute_columns,
    get_column_distinct_counts,
)
from opendlp.service_layer.target_service import (
    TargetEditError,
    TargetLinkedError,
    TargetsNotSaved,
    add_target_value,
    create_target_category,
    delete_targets_for_assembly,
    get_targets_for_assembly,
    save_all_targets,
)
from opendlp.service_layer.target_suggestions import accept_all_suggestions, accept_suggestion
from opendlp.service_layer.task_runner import TaskDispatchError
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import gettext as _

from ..forms import (
    SaveAllTargetsForm,
    TargetValueForm,
)

targets_bp = Blueprint("targets", __name__)

logger = structlog.get_logger(__name__)


def _percentage_from(form: TargetValueForm) -> float | None:
    """The submitted percentage as a float, or None when the field was cleared."""
    return None if form.percentage.data is None else float(form.percentage.data)


def _is_htmx() -> bool:
    return request.headers.get("HX-Request") == "true"


def _project_perms(assembly_id: uuid.UUID) -> frozenset[ProjectPermission]:
    uow = bootstrap.get_flask_uow()
    with uow:
        user = uow.users.get(current_user.id)
        assembly = uow.assemblies.get(assembly_id)
        if user and assembly:
            return project_permissions_for(user, assembly)
    return frozenset()


def _target_counts(
    project_perms: frozenset[ProjectPermission],
    assembly_id: uuid.UUID,
    target_categories: list,
    attribute_columns: list[str],
) -> tuple[dict, dict]:
    """Respondent and selected counts for each target value, or none for whoever may not see statistics."""
    if ProjectPermission.VIEW_RESPONDENT_STATISTICS not in project_perms:
        return {}, {}
    return (
        build_respondent_counts(assembly_id, target_categories, attribute_columns),
        build_selected_counts(assembly_id, target_categories, attribute_columns),
    )


def _page_mode(can_manage: bool) -> dict[str, bool]:
    """Which mode the targets page opens in, read from the query string.

    The read-only view and the edit form are different URLs, so the back button
    leaves the form for the view and a reload keeps you where you were. ?edit=1
    opens the form; ?add=1 on top of it opens the "Add target" dialog too, which
    is how "Add target" on the read-only view gets into the form.
    """
    editing_all = can_manage and request.args.get("edit") == "1"
    return {
        "editing_all": editing_all,
        "add_target_on_load": editing_all and request.args.get("add") == "1",
    }


def _get_assembly_context(assembly_id: uuid.UUID) -> dict:
    """Get common assembly context needed for the targets page layout (tabs, data source)."""
    uow = bootstrap.get_flask_uow()
    with uow:
        gsheet = None
        # No gsheet config exists is expected for new assemblies.
        with contextlib.suppress(ServiceLayerError):
            gsheet = get_assembly_gsheet(uow, assembly_id, current_user.id)

        csv_status: CSVUploadStatus | None = None
        # No CSV data is expected for new assemblies.
        with contextlib.suppress(ServiceLayerError):
            csv_status = get_csv_upload_status(uow, current_user.id, assembly_id)

        stored = stored_data_source(uow, assembly_id)

    data_source, _locked = determine_data_source(gsheet, csv_status, stored)
    targets_enabled, respondents_enabled, selection_enabled = get_tab_enabled_states(data_source, gsheet, csv_status)

    return {
        "data_source": data_source,
        "gsheet": gsheet,
        "targets_enabled": targets_enabled,
        "respondents_enabled": respondents_enabled,
        "selection_enabled": selection_enabled,
    }


@targets_bp.route("/project/<uuid:assembly_id>/targets")
@login_required
def view_assembly_targets(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Backoffice assembly targets page."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
            target_categories = get_targets_for_assembly(uow, current_user.id, assembly_id)
            # The id column identifies a respondent rather than describing
            # them, so it is never offered as a target.
            csv_id_column = assembly.csv.csv_id_column if assembly.csv else ""

        value_form = TargetValueForm()
        project_perms = _project_perms(assembly_id)
        can_manage = ProjectPermission.EDIT_TARGETS in project_perms

        attribute_columns = get_assembly_respondent_attribute_columns(assembly_id)
        # What the "Create from respondent data" dialog needs: the columns it
        # can offer, and how many distinct answers each holds.
        creatable_columns = [column for column in attribute_columns if column != csv_id_column]
        column_distinct_counts = (
            get_column_distinct_counts(assembly_id, creatable_columns) if can_manage and creatable_columns else {}
        )
        respondent_counts, selected_counts = _target_counts(
            project_perms, assembly_id, target_categories, attribute_columns
        )
        has_selected = any(selected_counts.values())

        context = _get_assembly_context(assembly_id)

        return render_template(
            "backoffice/assembly_targets.html",
            assembly=assembly,
            assembly_id=assembly_id,
            target_categories=target_categories,
            value_form=value_form,
            project_perms=project_perms,
            all_respondent_counts=respondent_counts,
            all_selected_counts=selected_counts,
            has_selected=has_selected,
            has_respondents=bool(attribute_columns),
            respondent_attribute_columns=creatable_columns,
            column_distinct_counts=column_distinct_counts,
            **_page_mode(can_manage),
            **context,
        ), 200
    except NotFoundError as e:
        logger.warning("Assembly not found", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to view this project"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "View assembly targets error", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("An error occurred while loading project targets"), "error")
        return redirect(url_for("backoffice.dashboard"))


@targets_bp.route("/project/<uuid:assembly_id>/data/delete-targets", methods=["POST"])
@login_required
def delete_targets(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Delete all targets for an assembly, asking first when questions are linked to them."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            count = delete_targets_for_assembly(
                uow=uow,
                user_id=current_user.id,
                assembly_id=assembly_id,
                force_unlink=request.form.get("force_unlink") == "1",
            )

        flash(_("Targets deleted: %(count)d", count=count), "success")
        return redirect_preserving_scroll(data_source_return_url(assembly_id))

    except TargetLinkedError as e:
        return _render_force_unlink_confirm(
            assembly_id,
            request.form,
            e.blocks,
            confirm_url=url_for("targets.delete_targets", assembly_id=assembly_id),
            cancel_url=data_source_return_url(assembly_id),
            deleting_all=True,
        )
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to delete targets",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to delete targets"), "error")
        return redirect_preserving_scroll(data_source_return_url(assembly_id))
    except NotFoundError as e:
        logger.warning("Assembly not found for targets deletion", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Delete targets error", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("An error occurred while deleting targets"), "error")
        return redirect_preserving_scroll(data_source_return_url(assembly_id))


@targets_bp.route(
    "/project/<uuid:assembly_id>/targets/categories/add-from-columns",
    methods=["POST"],
)
@login_required
def add_categories_from_columns(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Bulk-create target categories from selected respondent attribute columns."""
    try:
        selected_columns = request.form.getlist("columns")
        if not selected_columns:
            flash(_("No columns selected"), "warning")
            return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))

        attribute_columns = get_assembly_respondent_attribute_columns(assembly_id)
        column_distinct_counts = get_column_distinct_counts(assembly_id, attribute_columns)

        created = []
        values_added_count = 0
        uow = bootstrap.get_flask_uow()
        # The whole bulk create is one unit of work: either every category the
        # organiser selected lands or none does.
        with uow:
            for column_name in selected_columns:
                try:
                    category = create_target_category(
                        uow=uow,
                        user_id=current_user.id,
                        assembly_id=assembly_id,
                        name=column_name,
                    )
                    created.append(column_name)

                    # Auto-add all distinct values for low-cardinality columns
                    distinct_count = column_distinct_counts.get(column_name, 0)
                    if distinct_count > 0 and distinct_count < MAX_DISTINCT_VALUES_FOR_AUTO_ADD:
                        value_counts = get_respondent_attribute_value_counts(uow, assembly_id, column_name)
                        for value_name in sorted(value_counts.keys()):
                            add_target_value(
                                uow=uow,
                                user_id=current_user.id,
                                assembly_id=assembly_id,
                                category_id=category.id,
                                value=value_name,
                                min_count=0,
                                max_count=0,
                            )
                            values_added_count += 1
                except ValueError:
                    # Category with this name may already exist; skip it
                    continue

        if not created:
            flash(_("No new targets were created"), "warning")
            return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))

        if values_added_count > 0:
            flash(
                _(
                    "Created %(count)s targets with %(values)s values: %(names)s",
                    count=len(created),
                    values=values_added_count,
                    names=", ".join(created),
                ),
                "success",
            )
        else:
            flash(
                _("Created %(count)s targets: %(names)s", count=len(created), names=", ".join(created)),
                "success",
            )

        # The new categories carry no percentages, minimums or maximums yet, so
        # the targets page is where the organiser needs to be next.
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))

    except (NotFoundError, InsufficientPermissions) as e:
        flash(str(e), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))


@targets_bp.route("/project/<uuid:assembly_id>/targets/check", methods=["GET"])
@login_required
def check_targets(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Run detailed target validation and display results."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
            check_result = check_targets_detailed(uow, current_user.id, assembly_id)
            target_categories = get_targets_for_assembly(uow, current_user.id, assembly_id)
            rerun = _selection_to_rerun(uow, assembly_id, request.args)

        value_form = TargetValueForm()
        project_perms = _project_perms(assembly_id)
        can_manage = ProjectPermission.EDIT_TARGETS in project_perms

        attribute_columns = get_assembly_respondent_attribute_columns(assembly_id)
        respondent_counts, selected_counts = _target_counts(
            project_perms, assembly_id, target_categories, attribute_columns
        )
        has_selected = any(selected_counts.values())

        context = _get_assembly_context(assembly_id)

        return render_template(
            "backoffice/assembly_targets.html",
            assembly=assembly,
            assembly_id=assembly_id,
            target_categories=target_categories,
            value_form=value_form,
            project_perms=project_perms,
            all_respondent_counts=respondent_counts,
            all_selected_counts=selected_counts,
            has_selected=has_selected,
            has_respondents=bool(attribute_columns),
            check_result=check_result,
            # Carried through from a failed selection run (see accept_suggestions),
            # so the page offers to re-run and keeps the link alive across rechecks.
            selection_provenance=_provenance_params(rerun),
            rerun_is_test=_is_test_run(rerun),
            # "Adjust targets" on a failed run opens straight into the editor,
            # with each suggestion under the row it would change.
            **_page_mode(can_manage),
            **context,
        ), 200

    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except InsufficientPermissions:
        flash(_("You don't have permission to view this project"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception("Error checking targets", assembly_id=str(assembly_id), error=str(e))
        flash(_("An unexpected error occurred while checking targets"), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))


def _accept_from_form(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, form: Any) -> bool:
    """Accept what the form asks for - every suggestion, or the one it names."""
    if form.get("scope") == "all":
        return accept_all_suggestions(uow, current_user.id, assembly_id)
    try:
        category_id = uuid.UUID(form.get("category_id", ""))
        value_id = uuid.UUID(form.get("value_id", ""))
    except ValueError:
        return False
    return accept_suggestion(
        uow,
        current_user.id,
        assembly_id,
        category_id,
        value_id,
        form.get("field", ""),
        comment=form.get("comment", ""),
    )


def _start_rerun(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, run: SelectionRunRecord) -> uuid.UUID | None:
    """Re-run the kind of selection that failed.

    A failed test selection is re-run as a test selection, never as the real one.

    A refused start - another task writing to the assembly, or settings the
    selection cannot use - is reported and swallowed rather than raised: the
    target changes are in the same unit of work, and raising would roll them back.
    """
    try:
        task_id: uuid.UUID = start_db_select_task(
            uow,
            current_user.id,
            assembly_id,
            test_selection=_is_test_run(run),
            task_runner=bootstrap.get_task_runner(),
        )
    except InvalidSelection as e:
        # SelectionAlreadyRunning is an InvalidSelection too. Both are raised before
        # the run record is written, so the session is clean and the targets commit.
        flash(_("Could not start selection task: %(error)s", error=str(e)), "error")
        return None
    except TaskDispatchError as e:
        # The run record and the target changes are committed, and the record
        # is marked failed, so there is nothing to roll back.
        flash(e.user_msg(), "error")
        return None
    return task_id


def _redirect_after_save(assembly_id: uuid.UUID, task_id: uuid.UUID | None, recheck_url: str) -> ResponseReturnValue:
    """To the new selection run if one was started, otherwise back to the check."""
    if task_id is not None:
        return redirect(
            url_for("selection.view_assembly_selection", assembly_id=assembly_id, current_selection=task_id)
        )
    return redirect_preserving_scroll(recheck_url)


def _selection_to_rerun(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, params: Any) -> SelectionRunRecord | None:
    """The failed selection run a visit came from, if the targets page may re-run it.

    ``from=selection`` and a ``run_id``, as url or form params, mark a visit that
    "Adjust targets" on a failed run sent here. The run is looked up, so what
    matters about it - whether it was a test selection - comes from the run
    itself rather than the request. None for any other visit, and for a
    ``run_id`` naming no such run: which also keeps anything but a UUID out of
    the Alpine expression the targets page puts the url in.
    """
    if params.get("from") != "selection":
        return None
    try:
        run_id = uuid.UUID(params.get("run_id", ""))
    except ValueError:
        return None
    return get_selection_to_rerun(uow, assembly_id, run_id)


def _provenance_params(run: SelectionRunRecord | None) -> dict[str, Any]:
    """The params that carry a failed run through every form and link back here.

    Empty without one, so it can be splatted into ``url_for`` or rendered as
    hidden fields either way.
    """
    if run is None:
        return {}
    return {"from": "selection", "run_id": str(run.task_id)}


def _is_test_run(run: SelectionRunRecord | None) -> bool:
    return run is not None and run.task_type == SelectionTaskType.TEST_SELECT_FROM_DB


@targets_bp.route("/project/<uuid:assembly_id>/targets/accept-suggestions", methods=["POST"])
@login_required
@require_project_permission(ProjectPermission.EDIT_TARGETS)
def accept_suggestions(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Apply one or all of the algorithm's recommended target changes.

    The suggestions are re-derived from a fresh check rather than trusted from
    the form, so a stale page cannot apply a number the check no longer
    recommends (see `target_suggestions`). Each applied
    value gets a comment recording where the change came from; for a single
    accept the organiser may have edited that comment before saving.

    ``then=run`` re-runs the failed selection after saving - a test run as a test
    run - and is only honoured when the organiser arrived from one
    (``from=selection`` and the ``run_id`` of a run that may be re-run).
    """
    try:
        uow = bootstrap.get_flask_uow()
        task_id = None
        with uow:
            run = _selection_to_rerun(uow, assembly_id, request.form)
            recheck_url = url_for("targets.check_targets", assembly_id=assembly_id, **_provenance_params(run))
            if not _accept_from_form(uow, assembly_id, request.form):
                flash(_("That suggestion is no longer available. The targets have been re-checked."), "warning")
                return redirect_preserving_scroll(recheck_url)

            if run is not None and request.form.get("then") == "run":
                task_id = _start_rerun(uow, assembly_id, run)

        flash(_("Recommended changes applied."), "success")
        return _redirect_after_save(assembly_id, task_id, recheck_url)

    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except InsufficientPermissions:
        flash(_("You don't have permission to manage this project"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception("Error accepting target suggestions", assembly_id=str(assembly_id), error=str(e))
        flash(_("An unexpected error occurred while applying the recommended changes"), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))


def _render_targets_edit_errors(
    assembly_id: uuid.UUID,
    form_data: Any,
    errors: list[TargetEditError],
) -> ResponseReturnValue:
    """Re-render the bulk edit form as submitted, each error against its field.

    Redirecting instead would land the user on the read-only page having thrown
    away every edit they had made, leaving the message in a toast with nothing
    to point at.
    """
    uow = bootstrap.get_flask_uow()
    with uow:
        assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
        target_categories = get_targets_for_assembly(uow, current_user.id, assembly_id)
        rerun = _selection_to_rerun(uow, assembly_id, form_data)

    attribute_columns = get_assembly_respondent_attribute_columns(assembly_id)
    project_perms = _project_perms(assembly_id)
    respondent_counts, selected_counts = _target_counts(
        project_perms, assembly_id, target_categories, attribute_columns
    )
    context = _get_assembly_context(assembly_id)

    flash(_("Your targets were not saved. Please correct the errors below."), "error")
    return render_template(
        "backoffice/assembly_targets.html",
        assembly=assembly,
        assembly_id=assembly_id,
        target_categories=target_categories,
        pending_categories=pending_categories(form_data),
        field_errors=errors_by_field(errors),
        editing_all=True,
        selection_provenance=_provenance_params(rerun),
        rerun_is_test=_is_test_run(rerun),
        value_form=TargetValueForm(),
        project_perms=project_perms,
        all_respondent_counts=respondent_counts,
        all_selected_counts=selected_counts,
        has_selected=any(selected_counts.values()),
        has_respondents=bool(attribute_columns),
        **context,
    ), 200


def _render_force_unlink_confirm(
    assembly_id: uuid.UUID,
    form_data: Any,
    blocks: list[Any],
    confirm_url: str = "",
    cancel_url: str = "",
    deleting_all: bool = False,
) -> ResponseReturnValue:
    """Ask before a rename/delete unlinks the fields feeding those targets.

    The whole submission is echoed back as hidden inputs so confirming
    resubmits exactly what was typed, plus force_unlink=1. It goes back to the
    save-all route unless ``confirm_url`` says otherwise.
    """
    uow = bootstrap.get_flask_uow()
    with uow:
        assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
    resubmit_fields = [(key, value) for key in form_data for value in form_data.getlist(key) if key != "csrf_token"]
    return render_template(
        "backoffice/targets_force_unlink_confirm.html",
        assembly=assembly,
        assembly_id=assembly_id,
        blocks=blocks,
        resubmit_fields=resubmit_fields,
        confirm_url=confirm_url or url_for("targets.save_all", assembly_id=assembly_id),
        cancel_url=cancel_url or url_for("targets.view_assembly_targets", assembly_id=assembly_id),
        deleting_all=deleting_all,
    ), 200


@targets_bp.route("/project/<uuid:assembly_id>/targets/save-all", methods=["POST"])
@login_required
def save_all(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Apply every edit on the targets page in one operation."""
    form = SaveAllTargetsForm()
    if not form.validate_on_submit():
        flash(_("Please try again"), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))

    try:
        edits, errors = parse_save_all_targets(request.form)
        if errors:
            return _render_targets_edit_errors(assembly_id, request.form, errors)

        task_id = None
        uow = bootstrap.get_flask_uow()
        with uow:
            run = _selection_to_rerun(uow, assembly_id, request.form)
            save_all_targets(
                uow,
                current_user.id,
                assembly_id,
                edits,
                force_unlink=request.form.get("force_unlink") == "1",
            )
            if run is not None and request.form.get("then") == "run":
                task_id = _start_rerun(uow, assembly_id, run)

        flash(_("Targets saved"), "success")
        # The detailed check is the whole point of saving: land on the page that
        # runs it, so its annotations arrive without anyone asking for them.
        return _redirect_after_save(
            assembly_id, task_id, url_for("targets.check_targets", assembly_id=assembly_id, **_provenance_params(run))
        )

    except TargetLinkedError as e:
        return _render_force_unlink_confirm(assembly_id, request.form, e.blocks)
    except TargetsNotSaved as e:
        return _render_targets_edit_errors(assembly_id, request.form, e.errors)
    except FieldDefinitionConflictError as e:
        # Renaming a target re-keys its computed question, which can collide with an existing one.
        flash(e.user_msg(), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))
    except (ValueError, NotFoundError) as e:
        flash(_("Error: %(error)s", error=str(e)), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))
    except InsufficientPermissions:
        flash(_("You don't have permission to edit these targets"), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))
    except Exception as e:
        # A whole page of edits is at stake, so an unexpected failure gets a
        # flash and the page back, not a stack trace.
        logger.exception(
            "Save all targets error", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("An error occurred while saving the targets"), "error")
        return redirect(url_for("targets.view_assembly_targets", assembly_id=assembly_id))


@targets_bp.route("/project/<uuid:assembly_id>/targets/export/modal")
@login_required
def export_modal(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Render the targets export modal fragment (HTMX-loaded)."""
    targets_url = url_for("targets.view_assembly_targets", assembly_id=assembly_id)
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            gsheet_config = get_targets_gsheet_config(uow, current_user.id, assembly_id)
    except InsufficientPermissions:
        flash(_("You don't have permission to export these targets"), "error")
        return redirect(targets_url)
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))

    worksheet_name = gsheet_config.worksheet_name if gsheet_config else default_worksheet_name(EXPORT_KIND)
    return render_template(
        "backoffice/targets/export_modal.html",
        assembly_id=assembly_id,
        worksheet_name=worksheet_name,
        gsheet_url=gsheet_config.url if gsheet_config else "",
        service_account_email=get_service_account_email(),
    ), 200


@targets_bp.route("/project/<uuid:assembly_id>/targets/export/run", methods=["POST"])
@login_required
def run_export(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Run a targets export from the modal: CSV download or Google Sheets write."""
    targets_url = url_for("targets.view_assembly_targets", assembly_id=assembly_id)
    file_type = request.form.get("file_type", "csv")
    if file_type not in ("csv", "gsheet"):
        flash(_("Only CSV and Google Sheets exports are available for now"), "error")
        return redirect(targets_url)

    try:
        if file_type == "gsheet":
            return _run_gsheet_export(assembly_id, targets_url)
        # The CSV target is built inline rather than injected: pure in-memory work,
        # no seam needed. The Google Sheets target is injected via an app factory
        # instead (see _run_gsheet_export).
        target = CsvExportTarget()
        uow = bootstrap.get_flask_uow()
        with uow:
            export_targets(uow, current_user.id, assembly_id, target=target)
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to export targets",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to export these targets"), "error")
        return redirect(targets_url)
    except NotFoundError as e:
        logger.warning("Assembly not found for targets export", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))

    filename = f"targets-{str(assembly_id)[:8]}.csv"
    return Response(
        target.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _run_gsheet_export(assembly_id: uuid.UUID, targets_url: str) -> ResponseReturnValue:
    """Export the targets as a tab of a caller-supplied Google Spreadsheet.

    The shared flow handles the credentials guard, the URL requirement and the
    error flashes; permission and not-found errors propagate to the caller's
    handlers.
    """

    def export(spreadsheet_url: str, worksheet_name: str, target: AbstractGSheetExportTarget) -> None:
        uow = bootstrap.get_flask_uow()
        with uow:
            export_targets_to_gsheet(
                uow,
                current_user.id,
                assembly_id,
                spreadsheet_url=spreadsheet_url,
                worksheet_name=worksheet_name,
                target=target,
            )

    return run_gsheet_export_flow(
        redirect_url=targets_url,
        export=export,
        success_message=_("Targets exported to Google Sheets"),
        log_event="Google Sheets targets export failed",
        log_context={"assembly_id": str(assembly_id), "user_id": str(current_user.id)},
    )
