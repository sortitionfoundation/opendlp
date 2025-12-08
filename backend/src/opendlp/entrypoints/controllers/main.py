"""ABOUTME: Main application controllers for dashboard and assembly listing
ABOUTME: Handles home page, dashboard, and assembly views with login requirements"""

import uuid

from litestar import Controller, Request, get, post
from litestar.datastructures import FormMultiDict
from litestar.params import Body
from litestar.response import Redirect, Template

from opendlp import bootstrap
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole
from opendlp.entrypoints.forms import AddUserToAssemblyForm, CreateAssemblyForm, EditAssemblyForm
from opendlp.service_layer.assembly_service import (
    create_assembly,
    get_assembly_gsheet,
    get_assembly_with_permissions,
    update_assembly,
)
from opendlp.service_layer.exceptions import InsufficientPermissions, NotFoundError
from opendlp.service_layer.permissions import has_global_admin
from opendlp.service_layer.user_service import get_user_assemblies, grant_user_assembly_role, revoke_user_assembly_role
from opendlp.translations import gettext as _


class MainController(Controller):
    """Main application routes."""

    path = "/"

    @get("/", sync_to_thread=False, opt={"exclude_from_auth": True})
    def index(self, request: Request) -> Template | Redirect:
        """Home page - redirects to dashboard if logged in, otherwise shows landing page."""
        if request.user:
            return Redirect(path="/dashboard")
        return Template("main/index.html")

    @get("/dashboard", sync_to_thread=False)
    def dashboard(self, request: Request) -> Template:
        """User dashboard showing accessible assemblies."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assemblies = get_user_assemblies(uow, user.id)

            return Template("main/dashboard.html", context={"assemblies": assemblies})
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Dashboard error for user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/assemblies/{assembly_id:uuid}", sync_to_thread=False)
    def view_assembly(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """View assembly details page."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)

            return Template(
                "main/view_assembly_details.html",
                context={
                    "assembly": assembly,
                    "current_tab": "details",
                    "current_page": "view_assembly",
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for user {user.id}: {e}")
            # TODO: Add flash message support
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Insufficient permissions for assembly {assembly_id} user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"View assembly error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/assemblies/{assembly_id:uuid}/data", sync_to_thread=False)
    def view_assembly_data(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """View assembly data and selection page."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)
                gsheet = get_assembly_gsheet(uow, assembly_id, user.id)

            return Template(
                "main/view_assembly_data.html",
                context={
                    "assembly": assembly,
                    "gsheet": gsheet,
                    "current_tab": "data",
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Insufficient permissions for assembly {assembly_id} user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"View assembly data error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/assemblies/{assembly_id:uuid}/members", sync_to_thread=False)
    def view_assembly_members(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """View assembly team members page."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)

                # Get assembly users with their roles (efficient database query)
                assembly_users = uow.user_assembly_roles.get_users_with_roles_for_assembly(assembly_id)

                # Get all users not already assigned to this assembly (for add form)
                available_users = list(uow.users.get_users_not_in_assembly(assembly_id))

                # Check if current user can manage this assembly
                can_manage_assembly_users = has_global_admin(user)

            add_user_form = AddUserToAssemblyForm()

            return Template(
                "main/view_assembly_members.html",
                context={
                    "assembly": assembly,
                    "assembly_users": assembly_users,
                    "available_users": available_users,
                    "can_manage_assembly_users": can_manage_assembly_users,
                    "add_user_form": add_user_form,
                    "current_tab": "members",
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Insufficient permissions for assembly {assembly_id} user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"View assembly members error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/assemblies/new", sync_to_thread=False)
    def get_create_assembly(self, request: Request) -> Template:
        """Display create assembly form."""
        form = CreateAssemblyForm()
        return Template("main/create_assembly.html", context={"form": form})

    @post("/assemblies/new", sync_to_thread=False)
    def post_create_assembly(
        self,
        request: Request,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Create a new assembly."""
        user = request.user
        assert isinstance(user, User)

        form = CreateAssemblyForm(data)

        if form.validate():
            try:
                uow = bootstrap.bootstrap()
                with uow:
                    # ignoring warning for title and number_to_select - they will not be None due to form validation
                    assembly = create_assembly(
                        uow=uow,
                        title=form.title.data,  # type: ignore[arg-type]
                        created_by_user_id=user.id,
                        question=form.question.data or "",
                        first_assembly_date=form.first_assembly_date.data,
                        number_to_select=form.number_to_select.data,  # type: ignore[arg-type]
                    )

                # TODO: Add flash message
                return Redirect(path=f"/assemblies/{assembly.id}")
            except InsufficientPermissions as e:
                if request.app.logger:
                    request.app.logger.warning(f"Insufficient permissions to create assembly for user {user.id}: {e}")
                return Template(
                    "main/create_assembly.html",
                    context={"form": form, "error": _("You don't have permission to create assemblies")},
                )
            except NotFoundError as e:
                if request.app.logger:
                    request.app.logger.error(f"User not found during assembly creation for user {user.id}: {e}")
                return Template(
                    "main/create_assembly.html",
                    context={"form": form, "error": _("An error occurred while creating the assembly")},
                )
            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Create assembly error for user {user.id}: {e}")
                return Template(
                    "main/create_assembly.html",
                    context={"form": form, "error": _("An error occurred while creating the assembly")},
                )

        return Template("main/create_assembly.html", context={"form": form})

    @get("/assemblies/{assembly_id:uuid}/edit", sync_to_thread=False)
    def get_edit_assembly(self, request: Request, assembly_id: uuid.UUID) -> Template | Redirect:
        """Display edit assembly form."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)

            form = EditAssemblyForm(obj=assembly)

            return Template(
                "main/edit_assembly.html",
                context={
                    "form": form,
                    "assembly": assembly,
                    "current_tab": "details",
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for edit by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to view assembly {assembly_id} for edit by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Edit assembly page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @post("/assemblies/{assembly_id:uuid}/edit", sync_to_thread=False)
    def post_edit_assembly(  # noqa: C901
        self,
        request: Request,
        assembly_id: uuid.UUID,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Edit an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                assembly = get_assembly_with_permissions(uow, assembly_id, user.id)

            form = EditAssemblyForm(data, obj=assembly)

            if form.validate():
                try:
                    with uow:
                        update_assembly(
                            uow=uow,
                            assembly_id=assembly_id,
                            user_id=user.id,
                            title=form.title.data,
                            question=form.question.data or "",
                            first_assembly_date=form.first_assembly_date.data,
                            number_to_select=form.number_to_select.data,
                        )

                    # TODO: Add flash message
                    return Redirect(path=f"/assemblies/{assembly_id}")
                except InsufficientPermissions as e:
                    if request.app.logger:
                        request.app.logger.warning(
                            f"Insufficient permissions to edit assembly {assembly_id} for user {user.id}: {e}"
                        )
                    return Template(
                        "main/edit_assembly.html",
                        context={
                            "form": form,
                            "assembly": assembly,
                            "current_tab": "details",
                            "error": _("You don't have permission to edit this assembly"),
                        },
                    )
                except NotFoundError as e:
                    if request.app.logger:
                        request.app.logger.error(
                            f"Assembly or user not found while editing assembly {assembly_id} user {user.id}: {e}"
                        )
                    return Template(
                        "main/edit_assembly.html",
                        context={
                            "form": form,
                            "assembly": assembly,
                            "current_tab": "details",
                            "error": _("An error occurred while updating the assembly"),
                        },
                    )
                except Exception as e:
                    if request.app.logger:
                        request.app.logger.error(f"Edit assembly error for assembly {assembly_id} user {user.id}: {e}")
                    return Template(
                        "main/edit_assembly.html",
                        context={
                            "form": form,
                            "assembly": assembly,
                            "current_tab": "details",
                            "error": _("An error occurred while updating the assembly"),
                        },
                    )

            return Template(
                "main/edit_assembly.html",
                context={
                    "form": form,
                    "assembly": assembly,
                    "current_tab": "details",
                },
            )
        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Assembly {assembly_id} not found for edit by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to view assembly {assembly_id} for edit by user {user.id}: {e}"
                )
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Edit assembly page error for assembly {assembly_id} user {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @post("/assemblies/{assembly_id:uuid}/members", sync_to_thread=False)
    def add_user_to_assembly(
        self,
        request: Request,
        assembly_id: uuid.UUID,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Redirect:
        """Add a user to an assembly with a specific role."""
        user = request.user
        assert isinstance(user, User)

        form = AddUserToAssemblyForm(data)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                # Verify assembly exists and user can manage it
                if not has_global_admin(user):
                    raise InsufficientPermissions(
                        action="add_user_to_assembly",
                        required_role="admin, global-organiser, or assembly manager",
                    )

                if form.validate():
                    user_id = uuid.UUID(form.user_id.data)

                    # Role is already an AssemblyRole enum from form coercion
                    role = form.role.data
                    assert isinstance(role, AssemblyRole)

                    # Call service layer to add user to assembly
                    grant_user_assembly_role(
                        uow=uow,
                        user_id=user_id,
                        assembly_id=assembly_id,
                        role=role,
                        current_user=user,
                    )

                    # TODO: Add flash message

            return Redirect(path=f"/assemblies/{assembly_id}/members")

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.error(f"Invalid user ID for assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/members")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to add user to assembly {assembly_id} for user {user.id}: {e}"
                )
            return Redirect(path=f"/assemblies/{assembly_id}/members")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(
                    f"Unexpected error adding user to assembly {assembly_id} for user {user.id}: {e}"
                )
            return Redirect(path=f"/assemblies/{assembly_id}/members")

    @post("/assemblies/{assembly_id:uuid}/members/{user_id:uuid}/remove", sync_to_thread=False)
    def remove_user_from_assembly(self, request: Request, assembly_id: uuid.UUID, user_id: uuid.UUID) -> Redirect:
        """Remove a user from an assembly."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                # Verify assembly exists and user can manage it
                if not has_global_admin(user):
                    raise InsufficientPermissions(
                        action="remove_user_from_assembly",
                        required_role="admin, global-organiser, or assembly manager",
                    )

                # Call service layer to remove user from assembly
                revoke_user_assembly_role(
                    uow=uow,
                    user_id=user_id,
                    assembly_id=assembly_id,
                    current_user=user,
                )

                # TODO: Add flash message

            return Redirect(path=f"/assemblies/{assembly_id}/members")

        except NotFoundError as e:
            if request.app.logger:
                request.app.logger.error(f"Error removing user from assembly {assembly_id}: {e}")
            return Redirect(path=f"/assemblies/{assembly_id}/members")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(
                    f"Insufficient permissions to remove user from assembly {assembly_id} for user {user.id}: {e}"
                )
            return Redirect(path=f"/assemblies/{assembly_id}/members")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(
                    f"Unexpected error removing user from assembly {assembly_id} for user {user.id}: {e}"
                )
            return Redirect(path=f"/assemblies/{assembly_id}/members")

    @get("/assemblies/{assembly_id:uuid}/search-users", sync_to_thread=False)
    def search_users(self, request: Request, assembly_id: uuid.UUID) -> Template:
        """Search for users not yet added to the assembly.

        HTMX endpoint that returns HTML fragment with matching users.
        The search term is sent as 'user_search' query parameter from HTMX.
        """
        user = request.user
        assert isinstance(user, User)

        try:
            # HTMX sends the input value as a query parameter
            search_term = request.query_params.get("user_search", "").strip()

            uow = bootstrap.bootstrap()
            with uow:
                # Verify assembly exists and user can manage it
                if not has_global_admin(user):
                    raise InsufficientPermissions(
                        action="search_users_for_assembly",
                        required_role="admin, global-organiser, or assembly manager",
                    )

                # Search for matching users not in assembly
                matching_users = uow.users.search_users_not_in_assembly(assembly_id, search_term) if search_term else []

            return Template(
                "main/search_user_results.html",
                context={
                    "users": matching_users,
                    "search_term": search_term,
                },
            )

        except InsufficientPermissions:
            return Template("main/search_user_results.html", context={"users": [], "search_term": ""}, status_code=403)
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error searching users for assembly {assembly_id}: {e}")
            return Template("main/search_user_results.html", context={"users": [], "search_term": ""}, status_code=500)
