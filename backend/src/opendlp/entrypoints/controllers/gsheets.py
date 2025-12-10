"""ABOUTME: Google Sheets integration routes for selection and replacement workflows
ABOUTME: Handles configuration, selection, and replacement tasks for Google Spreadsheets"""

import uuid

from litestar import Controller, Request, Response, get, post
from litestar.datastructures import FormMultiDict
from litestar.exceptions import PermissionDeniedException
from litestar.params import Body
from litestar.response import Redirect, Template
from sortition_algorithms.features import maximum_selection, minimum_selection

from opendlp import bootstrap
from opendlp.domain.users import User
from opendlp.domain.value_objects import ManageOldTabsState, ManageOldTabsStatus
from opendlp.entrypoints.forms import CreateAssemblyGSheetForm, EditAssemblyGSheetForm
from opendlp.service_layer.assembly_service import (
    add_assembly_gsheet,
    get_assembly_gsheet,
    get_assembly_with_permissions,
    remove_assembly_gsheet,
    update_assembly_gsheet,
)
from opendlp.service_layer.exceptions import InsufficientPermissions, InvalidSelection, NotFoundError
from opendlp.service_layer.permissions import can_manage_assembly
from opendlp.service_layer.sortition import (
    LoadRunResult,
    TabManagementResult,
    check_and_update_task_health,
    get_manage_old_tabs_status,
    get_selection_run_status,
    start_gsheet_load_task,
    start_gsheet_manage_tabs_task,
    start_gsheet_replace_load_task,
    start_gsheet_replace_task,
    start_gsheet_select_task,
)
from opendlp.translations import gettext as _


def require_assembly_management_guard(connection: Request, _: Controller) -> None:
    """Guard that requires assembly management permission."""
    user = connection.user
    if not user or not isinstance(user, User):
        raise PermissionDeniedException("Authentication required")

    # Extract assembly_id from path parameters
    assembly_id = connection.path_params.get("assembly_id")
    if not assembly_id:
        raise PermissionDeniedException("No assembly_id in path")

    try:
        assembly_uuid = uuid.UUID(str(assembly_id))
        uow = bootstrap.bootstrap()
        with uow:
            assembly = uow.assemblies.get(assembly_uuid)
            if not assembly:
                raise PermissionDeniedException("Assembly not found")

            if not can_manage_assembly(user, assembly):
                raise PermissionDeniedException("Assembly management permission required")
    except (ValueError, TypeError) as e:
        raise PermissionDeniedException("Invalid assembly_id") from e


class GsheetsController(Controller):
    """Google Sheets integration routes."""

    path = "/assemblies/{assembly_id:uuid}"

    @get("/gsheet", sync_to_thread=False)
    def get_manage_assembly_gsheet(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """Display create/edit Google Spreadsheet configuration form."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                existing_gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

            # Choose form based on whether gsheet exists
            if existing_gsheet:
                form = EditAssemblyGSheetForm(obj=existing_gsheet)
                template = "gsheets/edit_config.html"
            else:
                form = CreateAssemblyGSheetForm()
                template = "gsheets/create_config.html"

            return Template(
                template,
                context={"form": form, "assembly": assembly, "gsheet": existing_gsheet, "current_tab": "data"},
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for gsheet management by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to view assembly {assembly_id} for gsheet management by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Gsheet management page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @post("/gsheet", sync_to_thread=False)
    def post_manage_assembly_gsheet(  # noqa: C901
        self,
        request: Request,
        assembly_id: uuid.UUID,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Create or edit Google Spreadsheet configuration for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                existing_gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

            # Choose form based on whether gsheet exists
            if existing_gsheet:
                form = EditAssemblyGSheetForm(data, obj=existing_gsheet)
                template = "gsheets/edit_config.html"
                action = "edit"
            else:
                form = CreateAssemblyGSheetForm(data)
                template = "gsheets/create_config.html"
                action = "create"

            if form.validate():
                try:
                    if action == "create":
                        add_assembly_gsheet(
                            uow=uow,
                            assembly_id=assembly_id,
                            user_id=user.id,
                            url=form.url.data,  # type: ignore[arg-type]
                            team=form.team.data,
                            select_registrants_tab=form.select_registrants_tab.data,
                            select_targets_tab=form.select_targets_tab.data,
                            replace_registrants_tab=form.replace_registrants_tab.data,
                            replace_targets_tab=form.replace_targets_tab.data,
                            id_column=form.id_column.data,
                            check_same_address=form.check_same_address.data,
                            generate_remaining_tab=form.generate_remaining_tab.data,
                            check_same_address_cols_string=form.check_same_address_cols_string.data,
                            columns_to_keep_string=form.columns_to_keep_string.data,
                        )
                    else:
                        update_assembly_gsheet(
                            uow=uow,
                            assembly_id=assembly_id,
                            user_id=user.id,
                            url=form.url.data,
                            team=form.team.data,
                            select_registrants_tab=form.select_registrants_tab.data,
                            select_targets_tab=form.select_targets_tab.data,
                            replace_registrants_tab=form.replace_registrants_tab.data,
                            replace_targets_tab=form.replace_targets_tab.data,
                            id_column=form.id_column.data,
                            check_same_address=form.check_same_address.data,
                            generate_remaining_tab=form.generate_remaining_tab.data,
                            check_same_address_cols_string=form.check_same_address_cols_string.data,
                            columns_to_keep_string=form.columns_to_keep_string.data,
                        )

                    # TODO: Add flash message
                    return Redirect(path=f"/assemblies/{assembly_id}/data")
                except InsufficientPermissions as e:
                    if request.app.logger:
                        request.app.logger.warning(
                            f"Insufficient permissions to {action} gsheet for assembly {assembly_id} by user {user.id}: {e}"
                        )
                    return Redirect(path=f"/assemblies/{assembly_id}/data")
                except NotFoundError as e:
                    if request.app.logger:
                        request.app.logger.error(
                            f"Gsheet {action} validation error for assembly {assembly_id} user {user.id}: {e}"
                        )
                    return Template(
                        template,
                        context={
                            "form": form,
                            "assembly": assembly,
                            "gsheet": existing_gsheet,
                            "current_tab": "data",
                            "error": _("Please check your input and try again"),
                        },
                    )
                except Exception as e:
                    if request.app.logger:
                        request.app.logger.error(
                            f"Gsheet {action} error for assembly {assembly_id} user {user.id}: {e}"
                        )
                    return Template(
                        template,
                        context={
                            "form": form,
                            "assembly": assembly,
                            "gsheet": existing_gsheet,
                            "current_tab": "data",
                            "error": _("An error occurred while saving the Google Spreadsheet configuration"),
                        },
                    )

            return Template(
                template,
                context={"form": form, "assembly": assembly, "gsheet": existing_gsheet, "current_tab": "data"},
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for gsheet management by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to view assembly {assembly_id} for gsheet management by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Gsheet management page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @post("/gsheet/delete", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def delete_assembly_gsheet(self, request: Request, assembly_id: uuid.UUID) -> Redirect:
        """Remove Google Spreadsheet configuration from an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                remove_assembly_gsheet(uow, assembly_id, user.id)

            # TODO: Add flash message
            return Redirect(path=f"/assemblies/{assembly_id}/data")
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly or gsheet not found for deletion by user {user.id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/data")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to delete gsheet for assembly {assembly_id} by user {user.id}: {e}"
                )
            return Redirect(path=f"/assemblies/{assembly_id}/data")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Gsheet deletion error for assembly {assembly_id} user {user.id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/data")

    @get("/gsheet_select", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def select_assembly_gsheet(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """Display Google Sheets selection page for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

            return Template(
                "gsheets/select.html", context={"assembly": assembly, "gsheet": gsheet, "current_tab": "data"}
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for selection by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} selection user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Selection page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/gsheet_select/{run_id:uuid}", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def select_assembly_gsheet_with_run(
        self, request: Request, assembly_id: uuid.UUID, run_id: uuid.UUID
    ) -> Template | Redirect:
        """Display Google Sheets selection page with task status for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)
                result = get_selection_run_status(uow, run_id)

            # Validate that the run belongs to this assembly
            if result.run_record and result.run_record.assembly_id != assembly_id:
                if request.app.logger:
                    request.app.logger.warning(
                        f"Run {run_id} does not belong to assembly {assembly_id} - user {user.id}"
                    )
                return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select")

            return Template(
                "gsheets/select.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "current_tab": "data",
                    "run_record": result.run_record,
                    "celery_log_messages": result.log_messages,
                    "run_report": result.run_report,
                    "run_id": run_id,
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for selection by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} selection user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Selection page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/gsheet_select/{run_id:uuid}/progress", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def gsheet_select_progress(  # noqa: C901
        self, request: Request, assembly_id: uuid.UUID, run_id: uuid.UUID
    ) -> Response[str] | Template:
        """Return progress fragment for HTMX polling of Google Sheets selection task status."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

                # Check task health before getting status
                check_and_update_task_health(uow, run_id)

                result = get_selection_run_status(uow, run_id)

            # Check if run record exists
            if not result.run_record:
                if request.app.logger:
                    request.app.logger.warning(f"Run {run_id} not found for progress polling by user {user.id}")
                return Response("", status_code=404)

            # Validate that the run belongs to this assembly
            if result.run_record.assembly_id != assembly_id:
                if request.app.logger:
                    request.app.logger.warning(
                        f"Run {run_id} does not belong to assembly {assembly_id} - user {user.id}"
                    )
                return Response("", status_code=404)

            from litestar.response import Template as TemplateResponse

            response = TemplateResponse(
                "gsheets/components/progress.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "run_record": result.run_record,
                    "celery_log_messages": result.log_messages,
                    "run_report": result.run_report,
                    "run_id": run_id,
                    "progress_url": f"/assemblies/{assembly_id}/gsheet_select/{run_id}/progress",
                },
            )
            # if it has finished, force a full page refresh
            if result.run_record.has_finished:
                response.headers["HX-Refresh"] = "true"
            return response
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for progress polling by user {user.id}: {e}"
                )
            return Response("", status_code=404)
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} progress polling user {user.id}: {e}"
                )
            return Response("", status_code=403)
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Progress polling error for assembly {assembly_id} user {user.id}: {e}")
            return Response("", status_code=500)

    @post("/gsheet_select", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def start_gsheet_select(
        self,
        request: Request,
        assembly_id: uuid.UUID,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Redirect:
        """Start a Google Sheets selection task for an assembly."""
        user = request.user
        assert isinstance(user, User)

        # the form has a hidden parameter
        test_selection = data.get("test_selection") == "1"
        try:
            uow = bootstrap.bootstrap()
            with uow:
                task_id = start_gsheet_select_task(uow, user.id, assembly_id, test_selection=test_selection)

            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select/{task_id}")

        except InvalidSelection as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Invalid Selection attempted with gsheet select for assembly {assembly_id}: {e}"
                )
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select")
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Failed to start gsheet select for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for starting gsheet select {assembly_id} user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error starting gsheet select for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select")

    @post("/gsheet_load", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def start_gsheet_load(self, request: Request, assembly_id: uuid.UUID) -> Redirect:
        """Start a Google Sheets loading task for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                task_id = start_gsheet_load_task(uow, user.id, assembly_id)

            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select/{task_id}")

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Failed to start gsheet load for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for starting gsheet load {assembly_id} user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error starting gsheet load for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_select")

    @get("/gsheet_replace", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def replace_assembly_gsheet(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """Display Google Sheets replacement selection page for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

            return Template(
                "gsheets/replace.html", context={"assembly": assembly, "gsheet": gsheet, "current_tab": "data"}
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for replacement selection by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} replacement selection user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(
                    f"Replacement selection page error for assembly {assembly_id} user {user.id}: {e}"
                )
            return Template("errors/500.html", status_code=500)

    @get("/gsheet_replace/{run_id:uuid}", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def replace_assembly_gsheet_with_run(
        self, request: Request, assembly_id: uuid.UUID, run_id: uuid.UUID
    ) -> Template | Redirect:
        """Display Google Sheets replacement selection page with task status for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)
                result = get_selection_run_status(uow, run_id)

            # Validate that the run belongs to this assembly
            if result.run_record and result.run_record.assembly_id != assembly_id:
                if request.app.logger:
                    request.app.logger.warning(
                        f"Run {run_id} does not belong to assembly {assembly_id} - user {user.id}"
                    )
                return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")

            # Initialize query param variables
            min_select: int | None = None
            max_select: int | None = None
            num_to_select: int | None = None

            # Check if we already have min_select and max_select in query params
            # Check if this is a completed load task with features - if so, redirect with min/max params
            if (
                "min_select" not in request.query_params
                and isinstance(result, LoadRunResult)
                and result.features is not None
                and result.success
            ):
                # Calculate min and max selection bounds
                min_select = minimum_selection(result.features)
                max_select = maximum_selection(result.features)

                # Redirect to same URL with query params
                return Redirect(
                    path=f"/assemblies/{assembly_id}/gsheet_replace/{run_id}?min_select={min_select}&max_select={max_select}"
                )

            # Get query params for template (if we didn't redirect above)
            min_select = (
                int(request.query_params.get("min_select", "0")) if request.query_params.get("min_select") else None
            )
            max_select = (
                int(request.query_params.get("max_select", "0")) if request.query_params.get("max_select") else None
            )
            num_to_select = (
                int(request.query_params.get("num_to_select", "0"))
                if request.query_params.get("num_to_select")
                else None
            )

            return Template(
                "gsheets/replace.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "current_tab": "data",
                    "run_record": result.run_record,
                    "celery_log_messages": result.log_messages,
                    "run_report": result.run_report,
                    "run_id": run_id,
                    "min_select": min_select,
                    "max_select": max_select,
                    "num_to_select": num_to_select,
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for replacement selection by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} replacement selection user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(
                    f"Replacement selection page error for assembly {assembly_id} user {user.id}: {e}"
                )
            return Template("errors/500.html", status_code=500)

    @get("/gsheet_replace/{run_id:uuid}/progress", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def gsheet_replace_progress(  # noqa: C901
        self, request: Request, assembly_id: uuid.UUID, run_id: uuid.UUID
    ) -> Response[str] | Template:
        """Return progress fragment for HTMX polling of Google Sheets replacement task status."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

                # Check task health before getting status
                check_and_update_task_health(uow, run_id)

                result = get_selection_run_status(uow, run_id)

            # Check if run record exists
            if not result.run_record:
                if request.app.logger:
                    request.app.logger.warning(f"Run {run_id} not found for progress polling by user {user.id}")
                return Response("", status_code=404)

            # Validate that the run belongs to this assembly
            if result.run_record.assembly_id != assembly_id:
                if request.app.logger:
                    request.app.logger.warning(
                        f"Run {run_id} does not belong to assembly {assembly_id} - user {user.id}"
                    )
                return Response("", status_code=404)

            # If load task completed successfully, redirect to add query params with min/max
            if isinstance(result, LoadRunResult) and result.features is not None and result.success:
                # Calculate min and max selection bounds
                min_select = minimum_selection(result.features)
                max_select = maximum_selection(result.features)

                # Return HX-Redirect header to trigger client-side redirect
                redirect_url = (
                    f"/assemblies/{assembly_id}/gsheet_replace/{run_id}?min_select={min_select}&max_select={max_select}"
                )
                response = Response("")
                response.headers["HX-Redirect"] = redirect_url
                return response

            from litestar.response import Template as TemplateResponse

            response = TemplateResponse(  # type: ignore[assignment]
                "gsheets/components/progress.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "run_record": result.run_record,
                    "celery_log_messages": result.log_messages,
                    "run_report": result.run_report,
                    "run_id": run_id,
                    "progress_url": f"/assemblies/{assembly_id}/gsheet_replace/{run_id}/progress",
                },
            )
            # if it has finished, force a full page refresh
            if result.run_record.has_finished:
                response.headers["HX-Refresh"] = "true"
            return response
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for progress polling by user {user.id}: {e}"
                )
            return Response("", status_code=404)
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} progress polling user {user.id}: {e}"
                )
            return Response("", status_code=403)
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Progress polling error for assembly {assembly_id} user {user.id}: {e}")
            return Response("", status_code=500)

    @post("/gsheet_replace_load", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def start_gsheet_replace_load(self, request: Request, assembly_id: uuid.UUID) -> Redirect:
        """Start a Google Sheets replacement data loading task for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                task_id = start_gsheet_replace_load_task(uow, user.id, assembly_id)

            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace/{task_id}")

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Failed to start gsheet replacement load for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for starting gsheet replacement load {assembly_id} user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error starting gsheet replacement load for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")

    @post("/gsheet_replace", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def start_gsheet_replace(
        self,
        request: Request,
        assembly_id: uuid.UUID,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Redirect:
        """Start a Google Sheets replacement selection task for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            min_select = int(request.query_params.get("min_select", "0"))
            max_select = int(request.query_params.get("max_select", "0"))

            # Get and validate number_to_select from form
            number_to_select_str = data.get("number_to_select")
            if not number_to_select_str:
                return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")

            try:
                number_to_select = int(number_to_select_str)
                if number_to_select <= 0:
                    return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")
            except ValueError:
                return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")

            uow = bootstrap.bootstrap()
            with uow:
                task_id = start_gsheet_replace_task(uow, user.id, assembly_id, number_to_select)

            return Redirect(
                path=f"/assemblies/{assembly_id}/gsheet_replace/{task_id}?num_to_select={number_to_select}&min_select={min_select}&max_select={max_select}"
            )

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Failed to start gsheet replacement for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for starting gsheet replacement {assembly_id} user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error starting gsheet replacement for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_replace")

    @get("/gsheet_manage_tabs", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def manage_assembly_gsheet_tabs(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """Display Google Sheets tab management page for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

            return Template(
                "gsheets/manage_tabs.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "current_tab": "data",
                    "manage_status": ManageOldTabsStatus(ManageOldTabsState.FRESH),
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for tab management by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} tab management user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Tab management page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/gsheet_manage_tabs/{run_id:uuid}", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def manage_assembly_gsheet_tabs_with_run(
        self, request: Request, assembly_id: uuid.UUID, run_id: uuid.UUID
    ) -> Template | Redirect:
        """Display Google Sheets tab management page with task status for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)
                result = get_selection_run_status(uow, run_id)

            # Validate that the run belongs to this assembly
            if result.run_record and result.run_record.assembly_id != assembly_id:
                if request.app.logger:
                    request.app.logger.warning(
                        f"Run {run_id} does not belong to assembly {assembly_id} - user {user.id}"
                    )
                return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs")

            # Extract tab_names if available
            tab_names = []
            if isinstance(result, TabManagementResult) and result.tab_names:
                tab_names = result.tab_names

            return Template(
                "gsheets/manage_tabs.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "current_tab": "data",
                    "manage_status": get_manage_old_tabs_status(result),
                    "run_record": result.run_record,
                    "celery_log_messages": result.log_messages,
                    "run_report": result.run_report,
                    "run_id": run_id,
                    "tab_names": tab_names,
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for tab management by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} tab management user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Tab management page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/gsheet_manage_tabs/{run_id:uuid}/progress", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def gsheet_manage_tabs_progress(  # noqa: C901
        self, request: Request, assembly_id: uuid.UUID, run_id: uuid.UUID
    ) -> Response[str] | Template:
        """Return progress fragment for HTMX polling of Google Sheets tab management task status."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

                # Check task health before getting status
                check_and_update_task_health(uow, run_id)

                result = get_selection_run_status(uow, run_id)

            # Check if run record exists
            if not result.run_record:
                if request.app.logger:
                    request.app.logger.warning(f"Run {run_id} not found for progress polling by user {user.id}")
                return Response("", status_code=404)

            # Validate that the run belongs to this assembly
            if result.run_record.assembly_id != assembly_id:
                if request.app.logger:
                    request.app.logger.warning(
                        f"Run {run_id} does not belong to assembly {assembly_id} - user {user.id}"
                    )
                return Response("", status_code=404)

            # Extract tab_names if available
            tab_names = []
            if isinstance(result, TabManagementResult) and result.tab_names:
                tab_names = result.tab_names

            from litestar.response import Template as TemplateResponse

            response = TemplateResponse(
                "gsheets/components/progress.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "run_record": result.run_record,
                    "celery_log_messages": result.log_messages,
                    "run_report": result.run_report,
                    "run_id": run_id,
                    "tab_names": tab_names,
                    "progress_url": f"/assemblies/{assembly_id}/gsheet_manage_tabs/{run_id}/progress",
                },
            )
            # if it has finished, force a full page refresh
            if result.run_record.has_finished:
                response.headers["HX-Refresh"] = "true"
            return response
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Assembly {assembly_id} not found for progress polling by user {user.id}: {e}"
                )
            return Response("", status_code=404)
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for assembly {assembly_id} progress polling user {user.id}: {e}"
                )
            return Response("", status_code=403)
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Progress polling error for assembly {assembly_id} user {user.id}: {e}")
            return Response("", status_code=500)

    @post("/gsheet_list_tabs", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def start_gsheet_list_tabs(self, request: Request, assembly_id: uuid.UUID) -> Redirect:
        """Start a Google Sheets tab listing task for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                task_id = start_gsheet_manage_tabs_task(uow, user.id, assembly_id, dry_run=True)

            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs/{task_id}")

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Failed to start gsheet list tabs for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for starting gsheet list tabs {assembly_id} user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error starting gsheet list tabs for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs")

    @post("/gsheet_delete_tabs", sync_to_thread=False, guards=[require_assembly_management_guard])  # type: ignore[list-item]
    def start_gsheet_delete_tabs(self, request: Request, assembly_id: uuid.UUID) -> Redirect:
        """Start a Google Sheets tab deletion task for an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                task_id = start_gsheet_manage_tabs_task(uow, user.id, assembly_id, dry_run=False)

            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs/{task_id}")

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Failed to start gsheet delete tabs for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions for starting gsheet delete tabs {assembly_id} user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error starting gsheet delete tabs for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/gsheet_manage_tabs")
