"""ABOUTME: Backoffice routes for CRUD operations on assembly respondents
ABOUTME: Provides respondent viewing, CSV upload, and deletion under /backoffice/project/*/respondents"""

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue
from flask_login import current_user, login_required

from opendlp import bootstrap
from opendlp.adapters.tabular_export import AbstractGSheetExportTarget, CsvExportTarget
from opendlp.config import get_max_csv_upload_mb
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.respondent_field_schema import CHOICE_TYPES, FieldType
from opendlp.domain.respondents import _UNSET as _RESPONDENT_UNSET
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import (
    GENERATED_SELECTION_COMMENT,
    DataSource,
    RespondentAction,
    RespondentsSource,
    RespondentStatus,
    respondent_status_labels,
)
from opendlp.entrypoints.context_processors import get_service_account_email
from opendlp.entrypoints.data_source_urls import data_source_return_url
from opendlp.entrypoints.decorators import require_project_permission
from opendlp.entrypoints.edit_respondent_form import (
    ATTR_FIELD_PREFIX,
    build_edit_respondent_form,
    build_error_summary,
    radio_or_none_to_bool,
    radio_to_bool,
)
from opendlp.entrypoints.gsheet_export_flow import run_gsheet_export_flow
from opendlp.entrypoints.scroll_utils import redirect_preserving_scroll
from opendlp.service_layer.assembly_service import (
    CSVUploadStatus,
    delete_respondents_for_assembly,
    determine_data_source,
    get_assembly_gsheet,
    get_assembly_with_permissions,
    get_csv_upload_status,
    get_tab_enabled_states,
    set_data_sources,
    stored_data_source,
    update_csv_config,
)
from opendlp.service_layer.csv_upload_stash import clear as clear_stashed_upload
from opendlp.service_layer.csv_upload_stash import fetch as fetch_stashed_upload
from opendlp.service_layer.exceptions import (
    InsufficientPermissions,
    InvalidSelection,
    NotFoundError,
    RespondentNotFoundError,
    ServiceLayerError,
)
from opendlp.service_layer.permissions import project_permissions_for
from opendlp.service_layer.respondent_export_service import (
    EXPORT_KIND as RESPONDENT_EXPORT_KIND,
)
from opendlp.service_layer.respondent_export_service import (
    disable_auto_export,
    export_respondents,
    export_respondents_to_gsheet,
    get_respondent_gsheet_config,
    resolve_status_filter,
)
from opendlp.service_layer.respondent_field_schema_service import (
    compute_diff_for_pending_csv,
    get_respondent_sections,
    get_schema,
)
from opendlp.service_layer.respondent_service import (
    delete_respondent,
    get_respondent,
    get_respondent_with_comment_authors,
    get_respondents_for_assembly_paginated,
    get_selection_round_name,
    get_selection_rounds,
    get_selection_run_names,
    import_respondents_from_csv,
    status_transitions_open_to,
    transition_respondent_status,
    update_respondent,
)
from opendlp.service_layer.selection_history import SelectionRound, round_name_for, unknown_round_name
from opendlp.translations import gettext as _

respondents_bp = Blueprint("respondents", __name__)

logger = structlog.get_logger(__name__)

# Cap how many per-row import warnings we list in the flash message; the full
# list always goes to the logs. Beyond this a bottom-right alert is unwieldy.
_MAX_FLASH_ERROR_LINES = 20


def _run_csv_import(
    assembly_id: uuid.UUID,
    csv_content: str,
    filename: str,
    id_column: str | None,
    replace_existing: bool,
) -> ResponseReturnValue:
    """Apply a respondent CSV import and redirect to the project details page.

    The import a confirmed diff allows. The data source dialog imports a file
    whose columns match the project's questions itself; one whose columns
    differ comes through the confirm-diff page, and then here.
    """
    uow = bootstrap.get_flask_uow()
    with uow:
        respondents, errors, resolved_id_column = import_respondents_from_csv(
            uow=uow,
            user_id=current_user.id,
            assembly_id=assembly_id,
            csv_content=csv_content,
            replace_existing=replace_existing,
            id_column=id_column,
            filename=filename,
        )

    # Reuse the same UnitOfWork: the import block above has committed and the
    # session is reusable for this second, separate unit of work.
    with uow:
        update_csv_config(
            uow=uow,
            user_id=current_user.id,
            assembly_id=assembly_id,
            last_import_filename=filename,
            last_import_timestamp=datetime.now(UTC),
            csv_id_column=resolved_id_column,
        )
        set_data_sources(
            uow, current_user.id, assembly_id, data_source=DataSource.OPENDLP, respondents_source=RespondentsSource.CSV
        )

    if errors:
        logger.warning(
            "respondent CSV import completed with warnings",
            assembly_id=str(assembly_id),
            imported=len(respondents),
            error_count=len(errors),
            errors=errors,
        )
        summary = _(
            "Respondents uploaded with warnings: %(count)d imported, %(errors)d errors",
            count=len(respondents),
            errors=len(errors),
        )
        # Render the summary and each per-row warning on its own line, capped so
        # a bottom-right alert stays usable; the full list is in the logs above.
        # The alert renders newlines as line breaks (white-space: pre-line) and
        # auto-escapes the CSV-supplied values, so this stays a plain string:
        # flask-session serialises flashes with msgspec, which rejects Markup.
        lines = [summary, *errors[:_MAX_FLASH_ERROR_LINES]]
        if len(errors) > _MAX_FLASH_ERROR_LINES:
            lines.append(
                _(
                    "… and %(count)d more (see the server logs for the full list)",
                    count=len(errors) - _MAX_FLASH_ERROR_LINES,
                )
            )
        flash("\n".join(lines), "warning")
    else:
        flash(
            _("Respondents uploaded successfully: %(count)d imported", count=len(respondents)),
            "success",
        )
    return redirect(url_for("backoffice.view_assembly", assembly_id=assembly_id, _anchor="data-source"))


@respondents_bp.route("/project/<uuid:assembly_id>/data/upload-respondents/confirm-diff", methods=["GET"])
@login_required
def confirm_upload_diff(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Render the schema-diff confirmation page for a pending CSV upload."""
    pending = fetch_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
    if pending is None:
        flash(_("Upload session expired. Please upload the CSV again."), "warning")
        return redirect(data_source_return_url(assembly_id))

    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            diff = compute_diff_for_pending_csv(
                uow,
                current_user.id,
                assembly_id,
                pending.csv_content,
                pending.id_column,
            )
    except InvalidSelection as e:
        flash(_("Invalid CSV format: %(error)s", error=e.user_msg()), "error")
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
        return redirect(data_source_return_url(assembly_id))
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to confirm respondents upload",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to upload respondents"), "error")
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
        return redirect(data_source_return_url(assembly_id))
    except NotFoundError as e:
        logger.warning("Assembly not found confirming respondents upload", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Confirm upload diff error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while uploading respondents"), "error")
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
        return redirect(data_source_return_url(assembly_id))

    # diff should not be None here — we only redirect to this page when the
    # schema exists. Defensive: if it is, treat as empty diff and proceed.
    if diff is None or not diff.has_changes:
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
        return _run_csv_import(
            assembly_id=assembly_id,
            csv_content=pending.csv_content,
            filename=pending.filename,
            id_column=pending.id_column,
            replace_existing=pending.replace_existing,
        )

    # Reuse the UnitOfWork from the diff computation above.
    with uow:
        assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)

    new_keys = list(diff.new_keys)
    return render_template(
        "backoffice/respondents/confirm_upload_diff.html",
        assembly=assembly,
        filename=pending.filename,
        diff=diff,
        new_keys=new_keys,
        max_csv_upload_mb=get_max_csv_upload_mb(),
    ), 200


@respondents_bp.route("/project/<uuid:assembly_id>/data/upload-respondents/confirm-diff", methods=["POST"])
@login_required
def apply_upload_diff(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Apply a previously-stashed CSV upload, or cancel it."""
    pending = fetch_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
    if pending is None:
        flash(_("Upload session expired. Please upload the CSV again."), "warning")
        return redirect(data_source_return_url(assembly_id))

    if request.form.get("action") == "cancel":
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
        flash(_("Upload cancelled"), "info")
        return redirect(data_source_return_url(assembly_id))

    try:
        response = _run_csv_import(
            assembly_id=assembly_id,
            csv_content=pending.csv_content,
            filename=pending.filename,
            id_column=pending.id_column,
            replace_existing=pending.replace_existing,
        )
    except InvalidSelection as e:
        # compute_diff_for_pending_csv validates the same things before we get
        # here, so this is a backstop rather than the expected route. Without it
        # the raise escapes to the 500 page, and the finally below has already
        # discarded the upload the organiser would need to retry.
        logger.warning("Invalid CSV format applying upload diff", assembly_id=str(assembly_id), error=str(e))
        flash(_("Invalid CSV format: %(error)s", error=e.user_msg()), "error")
        return redirect(data_source_return_url(assembly_id))
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to apply respondents upload",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to upload respondents"), "error")
        return redirect(data_source_return_url(assembly_id))
    except NotFoundError as e:
        logger.warning("Assembly not found applying respondents upload", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Apply upload diff error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while uploading respondents"), "error")
        return redirect(data_source_return_url(assembly_id))
    finally:
        clear_stashed_upload(user_id=current_user.id, assembly_id=assembly_id)
    return response


@respondents_bp.route("/project/<uuid:assembly_id>/data/delete-respondents", methods=["POST"])
@login_required
def delete_respondents(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Delete all respondents for an assembly."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            count = delete_respondents_for_assembly(
                uow=uow,
                user_id=current_user.id,
                assembly_id=assembly_id,
            )

        flash(_("Respondents deleted: %(count)d", count=count), "success")
        return redirect_preserving_scroll(data_source_return_url(assembly_id))

    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to delete respondents for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to delete respondents"), "error")
        return redirect_preserving_scroll(data_source_return_url(assembly_id))
    except NotFoundError as e:
        logger.warning("Assembly not found for respondents deletion", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Delete respondents error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while deleting respondents"), "error")
        return redirect_preserving_scroll(data_source_return_url(assembly_id))


@respondents_bp.route("/project/<uuid:assembly_id>/respondents/export")
@login_required
def export_respondents_csv(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Export respondents as a CSV download, filtered by selection status and round."""
    respondents_url = url_for("respondents.view_assembly_respondents", assembly_id=assembly_id)
    try:
        status_filter = resolve_status_filter(request.args.get("status", ""))
        selection_run_id = _resolve_round_filter(request.args.get("round", ""))
    except InvalidSelection as e:
        flash(_("Invalid export filter: %(error)s", error=str(e)), "error")
        return redirect(respondents_url)

    # The CSV target is built inline rather than injected through an app factory:
    # it is pure in-memory work with no external service, so it needs no fake and
    # no seam. The Google Sheets target (see _run_gsheet_export) is injected
    # instead, because exercising it means calling the real Google Sheets API.
    target = CsvExportTarget()
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            export_respondents(
                uow,
                current_user.id,
                assembly_id,
                status_filter=status_filter,
                target=target,
                selection_run_id=selection_run_id,
            )
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to export respondents",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to export respondents"), "error")
        return redirect(respondents_url)
    except NotFoundError as e:
        logger.warning("Assembly not found for respondents export", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))

    return _csv_download_response(assembly_id, target)


def _csv_download_response(assembly_id: uuid.UUID, target: CsvExportTarget) -> Response:
    filename = f"respondents-{str(assembly_id)[:8]}.csv"
    return Response(
        target.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _resolve_round_filter(raw: str) -> uuid.UUID | None:
    """The selection run an export is narrowed to, or None for every round.

    Raises InvalidSelection when the value is not a run id.
    """
    selection_run_id, valid = _parse_round_filter(raw.strip())
    if not valid:
        raise InvalidSelection(_("Invalid selection round filter: %(value)s", value=raw))
    return selection_run_id


def _export_round_options(rounds: list[SelectionRound]) -> list[dict[str, str]]:
    """Round options offered in the export modal (value, label)."""
    return [
        {"value": "", "label": _("All respondents")},
        *({"value": str(r.run_id), "label": r.name} for r in rounds),
    ]


def _export_status_options() -> list[dict[str, str]]:
    """Filter options offered in the export modal (value, label)."""
    return [
        {"value": "", "label": _("All respondents")},
        {"value": "selected_or_confirmed", "label": _("Selected or confirmed")},
        {"value": "POOL", "label": _("Pool")},
        {"value": "SELECTED", "label": _("Selected")},
        {"value": "CONFIRMED", "label": _("Confirmed")},
        {"value": "WITHDRAWN", "label": _("Withdrawn")},
        {"value": "TEST_SUBMISSION", "label": _("Test submission")},
        {"value": "DELETED", "label": _("Deleted")},
    ]


@respondents_bp.route("/project/<uuid:assembly_id>/respondents/export/modal")
@login_required
def export_modal(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Render the export modal fragment (HTMX-loaded)."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            gsheet_config = get_respondent_gsheet_config(uow, current_user.id, assembly_id)
            rounds = get_selection_rounds(uow, assembly_id)
    except InsufficientPermissions:
        flash(_("You don't have permission to export respondents"), "error")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))

    # While auto-export is on, its saved filter is what the next export would
    # overwrite, so show that rather than the page's current table filter.
    # The automatic export has no round filter, so it starts from every round.
    if gsheet_config is not None and gsheet_config.auto_export:
        selected_status = gsheet_config.auto_export_status_filter
        selected_round = ""
    else:
        selected_status = request.args.get("status", "")
        selected_round = request.args.get("round", "")

    return render_template(
        "backoffice/respondents/export_modal.html",
        assembly_id=assembly_id,
        gsheet_config=gsheet_config,
        status_options=_export_status_options(),
        selected_status=selected_status,
        round_options=_export_round_options(rounds),
        selected_round=selected_round,
        service_account_email=get_service_account_email(),
    ), 200


@respondents_bp.route("/project/<uuid:assembly_id>/respondents/export/run", methods=["POST"])
@login_required
def run_export(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Run an export from the modal: CSV download or Google Sheets write."""
    respondents_url = url_for("respondents.view_assembly_respondents", assembly_id=assembly_id)
    destination = request.form.get("destination", "csv")
    auto_export = destination == "gsheet" and bool(request.form.get("auto_export"))
    try:
        status_filter = resolve_status_filter(request.form.get("status", ""))
        selection_run_id = _resolve_round_filter(request.form.get("round", ""))
    except InvalidSelection as e:
        flash(_("Invalid export filter: %(error)s", error=str(e)), "error")
        return redirect(respondents_url)
    if auto_export and selection_run_id is not None:
        # The automatic export rewrites the tab with every round, so one narrowed
        # to a round now would be undone by the next change.
        flash(
            _("The automatic export always includes every selection round. Choose all respondents, or untick it."),
            "error",
        )
        return redirect(respondents_url)

    try:
        if destination == "gsheet":
            return _run_gsheet_export(
                assembly_id,
                status_filter,
                respondents_url,
                auto_export=auto_export,
                auto_export_status_filter=request.form.get("status", ""),
                selection_run_id=selection_run_id,
            )
        target = CsvExportTarget()
        uow = bootstrap.get_flask_uow()
        with uow:
            export_respondents(
                uow,
                current_user.id,
                assembly_id,
                status_filter=status_filter,
                target=target,
                selection_run_id=selection_run_id,
            )
        return _csv_download_response(assembly_id, target)
    except InsufficientPermissions:
        flash(_("You don't have permission to export respondents"), "error")
        return redirect(respondents_url)
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))


def _run_gsheet_export(
    assembly_id: uuid.UUID,
    status_filter: list[RespondentStatus] | None,
    respondents_url: str,
    *,
    auto_export: bool,
    auto_export_status_filter: str,
    selection_run_id: uuid.UUID | None,
) -> ResponseReturnValue:
    """Export to Google Sheets via the shared flow, then flash the outcome.

    The direct link to the exported worksheet is saved on the export config and
    shown next to the Respondents heading, so the raw URL is not flashed.
    """

    def export(spreadsheet_url: str, worksheet_name: str, target: AbstractGSheetExportTarget) -> None:
        uow = bootstrap.get_flask_uow()
        with uow:
            export_respondents_to_gsheet(
                uow,
                current_user.id,
                assembly_id,
                status_filter=status_filter,
                spreadsheet_url=spreadsheet_url,
                worksheet_name=worksheet_name,
                target=target,
                auto_export=auto_export,
                auto_export_status_filter=auto_export_status_filter,
                selection_run_id=selection_run_id,
            )

    if auto_export:
        success_message = _("Respondents exported to Google Sheets. The tab will now update automatically.")
    else:
        success_message = _("Respondents exported to Google Sheets")
    return run_gsheet_export_flow(
        redirect_url=respondents_url,
        export=export,
        success_message=success_message,
        log_event="Google Sheets export failed",
        log_context={"assembly_id": str(assembly_id), "user_id": str(current_user.id)},
    )


@respondents_bp.route("/project/<uuid:assembly_id>/respondents/export/auto/stop", methods=["POST"])
@login_required
def stop_auto_export(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Switch off the automatic Google Sheets export without touching the sheet."""
    respondents_url = url_for("respondents.view_assembly_respondents", assembly_id=assembly_id)
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            disable_auto_export(uow, current_user.id, assembly_id)
    except InsufficientPermissions:
        flash(_("You don't have permission to change the export settings"), "error")
        return redirect(respondents_url)
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))

    flash(_("Automatic export stopped"), "success")
    return redirect(respondents_url)


# Most assemblies never have a test submission or a deleted respondent, so these
# filters appear only once there is something to show - or while one is chosen.
_STATUS_FILTERS_HIDDEN_AT_ZERO = {RespondentStatus.TEST_SUBMISSION, RespondentStatus.DELETED}


def _status_filter_options(status_counts: dict[RespondentStatus, int], status_filter: str) -> list[dict[str, Any]]:
    """The options of the respondents list's status filter, each with its count.

    "All statuses" comes first and counts what the unfiltered list shows: everyone
    but the DELETED. The statuses follow in ``respondent_status_labels`` order.
    """
    options: list[dict[str, Any]] = [
        {
            "value": "",
            "label": _("All statuses"),
            "count": sum(count for status, count in status_counts.items() if status != RespondentStatus.DELETED),
            "selected": not status_filter,
        }
    ]
    for status, label in respondent_status_labels.items():
        count = status_counts.get(status, 0)
        selected = status_filter == status.value
        if status in _STATUS_FILTERS_HIDDEN_AT_ZERO and not count and not selected:
            continue
        options.append({"value": status.value, "label": label, "count": count, "selected": selected})
    return options


def _parse_round_filter(raw: str) -> tuple[uuid.UUID | None, bool]:
    """The run id a ``round`` query value names, and whether the value was usable.

    An empty value is no filter. A value that is not a UUID is a filter that
    matches no one, as an unknown status is.
    """
    if not raw:
        return None, True
    try:
        return uuid.UUID(raw), True
    except ValueError:
        return None, False


def _round_filter_options(rounds: list[SelectionRound], round_filter: str) -> list[dict[str, Any]]:
    """The options of the respondents list's "Selected in" filter, each round with its count.

    "All respondents" comes first and narrows nothing, so it carries no count.
    The rounds follow oldest first.
    """
    options: list[dict[str, Any]] = [
        {"value": "", "label": _("All respondents"), "count": None, "selected": not round_filter}
    ]
    for selection_round in rounds:
        value = str(selection_round.run_id)
        options.append({
            "value": value,
            "label": selection_round.name,
            "count": selection_round.count,
            "selected": round_filter == value,
        })
    if round_filter and not any(option["selected"] for option in options):
        # A round nobody is in any more, from an old link: keep it showing as chosen.
        options.append({"value": round_filter, "label": unknown_round_name(), "count": 0, "selected": True})
    return options


@respondents_bp.route("/project/<uuid:assembly_id>/respondents")
@login_required
@require_project_permission(ProjectPermission.VIEW_RESPONDENTS)
def view_assembly_respondents(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Backoffice assembly respondents page."""
    try:
        # Get pagination parameters
        page = request.args.get("page", 1, type=int)
        per_page = 25

        # Get status filter - keep raw value for template, parse for service
        status_filter_str = request.args.get("status", "")
        status_filter = RespondentStatus.from_str(status_filter_str)
        round_filter_str = request.args.get("round", "")
        round_filter, round_filter_valid = _parse_round_filter(round_filter_str)

        # Get assembly with permissions
        uow = bootstrap.get_flask_uow()
        with uow:
            assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)

            # If a filter string is provided but names nothing valid, return empty results
            if (status_filter_str and status_filter is None) or not round_filter_valid:
                respondents: list[Respondent] = []
                total_count = 0
            else:
                respondents, total_count = get_respondents_for_assembly_paginated(
                    uow,
                    user_id=current_user.id,
                    assembly_id=assembly_id,
                    page=page,
                    per_page=per_page,
                    status=status_filter,
                    selection_run_id=round_filter,
                )
            status_counts = uow.respondents.count_by_status(assembly_id)
            project_perms = project_permissions_for(current_user, assembly)
            rounds = get_selection_rounds(uow, assembly_id)

        # Calculate pagination info
        total_pages = (total_count + per_page - 1) // per_page if total_count > 0 else 1

        # Determine data source and whether tabs should be enabled
        # Reuse the same UnitOfWork for the remaining sequential reads.
        gsheet = None
        # No gsheet config exists is expected for new assemblies.
        with uow:
            with contextlib.suppress(ServiceLayerError):
                gsheet = get_assembly_gsheet(uow, assembly_id, current_user.id)

            # Get CSV status
            csv_status: CSVUploadStatus | None = None
            # No CSV data is expected for new assemblies.
            with contextlib.suppress(ServiceLayerError):
                csv_status = get_csv_upload_status(uow, current_user.id, assembly_id)

            # The saved respondent-export sheet config (if the organiser has exported
            # to Google Sheets) drives the "Exported to Google Sheets" link.
            # No export config is expected until the first Google Sheets export, which
            # the repository reports as None rather than as an error.
            respondent_gsheet = None
            saved = uow.assembly_export_gsheets.get_by_assembly_and_kind(assembly_id, RESPONDENT_EXPORT_KIND)
            stored = stored_data_source(uow, assembly_id)
        if saved is not None:
            respondent_gsheet = saved.create_detached_copy()

        # Determine data source
        data_source, _locked = determine_data_source(gsheet, csv_status, stored)

        # Tab enabled states
        targets_enabled, respondents_enabled, selection_enabled = get_tab_enabled_states(
            data_source, gsheet, csv_status
        )

        return render_template(
            "backoffice/assembly_respondents.html",
            assembly=assembly,
            respondents=respondents,
            data_source=data_source,
            gsheet=gsheet,
            targets_enabled=targets_enabled,
            respondents_enabled=respondents_enabled,
            selection_enabled=selection_enabled,
            page=page,
            per_page=per_page,
            total_pages=total_pages,
            total_count=total_count,
            status_filter=status_filter_str,
            status_options=_status_filter_options(status_counts, status_filter_str),
            round_filter=round_filter_str,
            round_options=_round_filter_options(rounds, round_filter_str),
            round_names={selection_round.run_id: selection_round.name for selection_round in rounds},
            has_respondents=bool(sum(status_counts.values())),
            project_perms=project_perms,
            respondent_gsheet=respondent_gsheet,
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
            "View assembly respondents error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while loading project respondents"), "error")
        return redirect(url_for("backoffice.dashboard"))


@respondents_bp.route(
    "/project/<uuid:assembly_id>/respondents/<uuid:respondent_id>/delete",
    methods=["POST"],
)
@login_required
def delete_respondent_route(assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> ResponseReturnValue:
    """Blank personal data for a respondent (GDPR right to be forgotten)."""
    comment = request.form.get("comment", "").strip()
    if not comment:
        flash(_("A comment is required when deleting a respondent"), "error")
        return redirect(url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id))
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            delete_respondent(
                uow=uow,
                user_id=current_user.id,
                assembly_id=assembly_id,
                respondent_id=respondent_id,
                comment=comment,
            )
        flash(_("Respondent personal data deleted"), "success")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions to delete respondent",
            respondent_id=str(respondent_id),
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to delete respondents"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except RespondentNotFoundError as e:
        logger.warning(
            "Respondent not found in assembly",
            respondent_id=str(respondent_id),
            assembly_id=str(assembly_id),
            error=str(e),
        )
        flash(_("Respondent not found"), "error")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))
    except NotFoundError as e:
        logger.warning("Assembly not found for respondent deletion", assembly_id=str(assembly_id), error=str(e))
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Delete respondent error",
            respondent_id=str(respondent_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while deleting the respondent"), "error")
        return redirect(url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id))


@respondents_bp.route("/project/<uuid:assembly_id>/respondents/<uuid:respondent_id>")
@login_required
@require_project_permission(ProjectPermission.VIEW_RESPONDENTS)
def view_respondent(assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> ResponseReturnValue:
    """View one respondent"""
    try:
        # Get assembly with permissions
        uow = bootstrap.get_flask_uow()
        with uow:
            assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
            respondent, comment_authors = get_respondent_with_comment_authors(
                uow, current_user.id, assembly_id, respondent_id
            )
            project_perms = project_permissions_for(current_user, assembly)

            # The fields in sections at each heading on the questions list.
            schema_sections = get_respondent_sections(uow, current_user.id, assembly_id)
            # The runs by name, once: for "Selected in" and for each selection in the activity.
            run_names = get_selection_run_names(uow, assembly_id)
            selected_in = round_name_for(run_names, respondent.selection_run_id)
            activity_round_names = {
                comment.selection_run_id: round_name_for(run_names, comment.selection_run_id)
                for comment in respondent.comments
                if comment.action == RespondentAction.SELECT and comment.selection_run_id
            }

        allowed_transitions = status_transitions_open_to(project_perms, respondent.selection_status)

        return render_template(
            "backoffice/assembly_view_respondent.html",
            assembly=assembly,
            respondent=respondent,
            schema_sections=schema_sections,
            project_perms=project_perms,
            comment_authors=comment_authors,
            allowed_transitions=allowed_transitions,
            selected_in=selected_in,
            activity_round_names=activity_round_names,
            generated_selection_comment=GENERATED_SELECTION_COMMENT,
        ), 200
    except RespondentNotFoundError as e:
        logger.warning(
            "Respondent not found in assembly",
            respondent_id=str(respondent_id),
            assembly_id=str(assembly_id),
            error=str(e),
        )
        flash(_("Respondent not found"), "error")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))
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
            "View respondent error",
            respondent_id=str(respondent_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while loading the respondent"), "error")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))


def _collect_bool_updates(form: Any, schema: list) -> dict[str, Any]:
    """Pull each fixed-field bool radio value out of the submitted form.

    Returns a dict suitable for splatting into update_respondent — only
    includes keys that were actually present in the schema.
    """
    updates: dict[str, Any] = {}
    schema_by_key = {f.field_key: f for f in schema}
    for field_name in ("eligible", "can_attend", "consent", "stay_on_db"):
        field_def = schema_by_key.get(field_name)
        if field_def is None or field_def.effective_field_type != FieldType.BOOL_OR_NONE:
            continue
        raw = form[field_name].data if field_name in form else None
        updates[field_name] = radio_or_none_to_bool(raw)
    return updates


def _collect_attribute_updates(form: Any, schema: list) -> dict[str, Any]:
    """Build the attributes dict from attr_* form fields."""
    attrs: dict[str, Any] = {}
    for field_def in schema:
        if field_def.is_fixed or field_def.is_derived:
            continue
        effective = field_def.effective_field_type
        form_name = f"{ATTR_FIELD_PREFIX}{field_def.field_key}"
        if form_name not in form:
            continue
        raw = form[form_name].data
        if effective == FieldType.BOOL:
            attrs[field_def.field_key] = "true" if radio_to_bool(raw) else "false"
        elif effective == FieldType.BOOL_OR_NONE:
            coerced = radio_or_none_to_bool(raw)
            attrs[field_def.field_key] = "" if coerced is None else ("true" if coerced else "false")
        elif effective == FieldType.INTEGER:
            attrs[field_def.field_key] = "" if raw is None else str(raw)
        elif effective in CHOICE_TYPES:
            attrs[field_def.field_key] = raw or ""
        else:
            attrs[field_def.field_key] = raw or ""
    return attrs


def _edit_respondent_post(
    form: Any,
    schema: list,
    assembly_id: uuid.UUID,
    respondent_id: uuid.UUID,
) -> ResponseReturnValue | None:
    """Handle the POST branch of edit_respondent. Returns a response or None to re-render."""
    kwargs: dict[str, Any] = {}
    if "email" in form:
        kwargs["email"] = form["email"].data or ""
    else:
        kwargs["email"] = _RESPONDENT_UNSET
    kwargs.update(_collect_bool_updates(form, schema))
    attribute_updates = _collect_attribute_updates(form, schema)
    uow = bootstrap.get_flask_uow()
    try:
        with uow:
            update_respondent(
                uow=uow,
                user_id=current_user.id,
                assembly_id=assembly_id,
                respondent_id=respondent_id,
                comment=form["comment"].data or "",
                attributes=attribute_updates,
                **kwargs,
            )
    except ValueError as e:
        flash(str(e), "error")
        return None
    except InsufficientPermissions:
        flash(_("You don't have permission to edit respondents"), "error")
        return redirect(url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id))
    flash(_("Respondent updated"), "success")
    return redirect(url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id))


@respondents_bp.route(
    "/project/<uuid:assembly_id>/respondents/<uuid:respondent_id>/edit",
    methods=["GET", "POST"],
)
@login_required
def edit_respondent(assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> ResponseReturnValue:
    """Edit respondent attributes with a required change-note comment."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
            project_perms = project_permissions_for(current_user, assembly)
            if ProjectPermission.EDIT_RESPONDENTS not in project_perms:
                flash(_("You don't have permission to edit respondents"), "error")
                return redirect(
                    url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id)
                )

            respondent = get_respondent(uow, current_user.id, assembly_id, respondent_id)
            schema = get_schema(uow, current_user.id, assembly_id)
            ordered_sections = get_respondent_sections(uow, current_user.id, assembly_id)
            selected_in = get_selection_round_name(uow, assembly_id, respondent.selection_run_id)

        if respondent.selection_status == RespondentStatus.DELETED:
            flash(_("Cannot edit a deleted respondent"), "error")
            return redirect(
                url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id)
            )

        form, warnings = build_edit_respondent_form(schema, respondent)

        status_code = 200
        if request.method == "POST":
            if form.validate_on_submit():
                response = _edit_respondent_post(form, schema, assembly_id, respondent_id)
                if response is not None:
                    return response
            # Reaching here means the save didn't happen
            status_code = 422

        for warning in warnings:
            flash(warning, "warning")

        # Derived fields stay in the sections: the form builder creates no input
        # for them, and the template shows a will-be-recalculated note instead.
        fields_in_display_order = [field for section in ordered_sections for field in section.fields]
        error_summary = build_error_summary(form, fields_in_display_order)

        allowed_transitions = status_transitions_open_to(project_perms, respondent.selection_status)

        return render_template(
            "backoffice/assembly_edit_respondent.html",
            assembly=assembly,
            respondent=respondent,
            form=form,
            ordered_sections=ordered_sections,
            attr_prefix=ATTR_FIELD_PREFIX,
            allowed_transitions=allowed_transitions,
            selected_in=selected_in,
            error_summary=error_summary,
        ), status_code
    except RespondentNotFoundError:
        flash(_("Respondent not found"), "error")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except InsufficientPermissions:
        flash(_("You don't have permission to view this project"), "error")
        return redirect(url_for("backoffice.dashboard"))


@respondents_bp.route(
    "/project/<uuid:assembly_id>/respondents/<uuid:respondent_id>/transition-status",
    methods=["POST"],
)
@login_required
def transition_status(assembly_id: uuid.UUID, respondent_id: uuid.UUID) -> ResponseReturnValue:
    """Apply a selection-status transition with a required comment."""
    raw_status = request.form.get("new_status", "").strip()
    comment = request.form.get("comment", "").strip()
    view_url = url_for("respondents.view_respondent", assembly_id=assembly_id, respondent_id=respondent_id)

    if not comment:
        flash(_("A comment is required when changing selection status"), "error")
        return redirect(view_url)

    new_status = RespondentStatus.from_str(raw_status)
    if new_status is None:
        flash(_("Invalid target status"), "error")
        return redirect(view_url)

    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            transition_respondent_status(
                uow=uow,
                user_id=current_user.id,
                assembly_id=assembly_id,
                respondent_id=respondent_id,
                new_status=new_status,
                comment=comment,
            )
        flash(_("Status updated"), "success")
    except ValueError as e:
        flash(str(e), "error")
    except InsufficientPermissions:
        flash(_("You don't have permission to change this respondent's status"), "error")
    except RespondentNotFoundError:
        flash(_("Respondent not found"), "error")
        return redirect(url_for("respondents.view_assembly_respondents", assembly_id=assembly_id))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    return redirect(view_url)
