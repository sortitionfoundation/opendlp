"""ABOUTME: Admin routes for user management and system administration
ABOUTME: Handles admin-only features like viewing and editing users, requires admin role"""

import uuid
from typing import ClassVar

from litestar import Controller, Request, get, post
from litestar.datastructures import FormMultiDict
from litestar.exceptions import PermissionDeniedException
from litestar.params import Body
from litestar.response import Redirect, Template

from opendlp import bootstrap
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.entrypoints.forms import CreateInviteForm, EditUserForm
from opendlp.service_layer.exceptions import (
    InsufficientPermissions,
    InviteNotFoundError,
    UserNotFoundError,
)
from opendlp.service_layer.invite_service import (
    cleanup_expired_invites,
    generate_invite,
    get_invite_details,
    get_invite_statistics,
    list_invites,
    revoke_invite,
)
from opendlp.service_layer.user_service import get_user_by_id, get_user_stats, list_users_paginated, update_user
from opendlp.translations import gettext as _


def require_admin_guard(connection: Request, _: Controller) -> None:
    """Guard that requires admin role."""
    user = connection.user
    if not user or not isinstance(user, User):
        raise PermissionDeniedException("Authentication required")
    if user.global_role != GlobalRole.ADMIN:
        raise PermissionDeniedException("Admin role required")


class AdminController(Controller):
    """Admin routes for user and invite management."""

    path = "/admin"
    guards: ClassVar = [require_admin_guard]  # type: ignore[misc,list-item]

    @get("/", sync_to_thread=False)
    def index(self, request: Request) -> Template:
        """Site admin overview page with links to admin sections."""
        return Template("admin/index.html")

    @get("/users", sync_to_thread=False)
    def list_users_route(self, request: Request) -> Template | Redirect:
        """List all users with pagination and filtering."""
        user = request.user
        assert isinstance(user, User)

        try:
            # Get query parameters
            page = int(request.query_params.get("page", "1"))
            per_page = int(request.query_params.get("per_page", "20"))
            role_filter = request.query_params.get("role")
            active_filter_str = request.query_params.get("active")
            search_term = request.query_params.get("search")

            # Convert active filter string to boolean
            active_filter = None
            if active_filter_str == "true":
                active_filter = True
            elif active_filter_str == "false":
                active_filter = False

            # Validate page number
            if page < 1:
                page = 1
            if per_page < 1 or per_page > 100:
                per_page = 20

            uow = bootstrap.bootstrap()
            with uow:
                users, total_count, total_pages = list_users_paginated(
                    uow=uow,
                    admin_user_id=user.id,
                    page=page,
                    per_page=per_page,
                    role_filter=role_filter,
                    active_filter=active_filter,
                    search_term=search_term,
                )

                # Get user statistics for dashboard
                stats = get_user_stats(uow, user.id)

            return Template(
                "admin/users.html",
                context={
                    "users": users,
                    "page": page,
                    "per_page": per_page,
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "role_filter": role_filter,
                    "active_filter": active_filter_str,
                    "search_term": search_term,
                    "stats": stats,
                },
            )

        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized access to user list by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error listing users for admin {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/users/{user_id:uuid}", sync_to_thread=False)
    def view_user(self, request: Request, user_id: uuid.UUID) -> Template | Redirect:
        """View a single user's details."""
        current_user = request.user
        assert isinstance(current_user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                viewed_user = get_user_by_id(uow, user_id, current_user.id)

            return Template("admin/user_view.html", context={"user": viewed_user})

        except UserNotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"User {user_id} not found for admin {current_user.id}: {e}")
            return Redirect(path="/admin/users")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized access to user view by user {current_user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error viewing user {user_id} for admin {current_user.id}: {e}")
            return Redirect(path="/admin/users")

    @get("/users/{user_id:uuid}/edit", sync_to_thread=False)
    def get_edit_user(self, request: Request, user_id: uuid.UUID) -> Template | Redirect:
        """Display edit user form."""
        current_user = request.user
        assert isinstance(current_user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                viewed_user = get_user_by_id(uow, user_id, current_user.id)

            form = EditUserForm(obj=viewed_user)

            return Template("admin/user_edit.html", context={"form": form, "user": viewed_user})

        except UserNotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"User {user_id} not found for edit by admin {current_user.id}: {e}")
            return Redirect(path="/admin/users")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized access to user edit by user {current_user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(
                    f"Error loading user edit page for user {user_id}, admin {current_user.id}: {e}"
                )
            return Redirect(path="/admin/users")

    @post("/users/{user_id:uuid}/edit", sync_to_thread=False)
    def post_edit_user(  # noqa: C901
        self,
        request: Request,
        user_id: uuid.UUID,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Edit a user's details."""
        current_user = request.user
        assert isinstance(current_user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                viewed_user = get_user_by_id(uow, user_id, current_user.id)

            form = EditUserForm(data, obj=viewed_user)

            if form.validate():
                try:
                    # Form coerce function already converts to GlobalRole enum
                    global_role = form.global_role.data

                    with uow:
                        update_user(
                            uow=uow,
                            user_id=user_id,
                            admin_user_id=current_user.id,
                            first_name=form.first_name.data or "",
                            last_name=form.last_name.data or "",
                            global_role=global_role,
                            is_active=form.is_active.data,
                        )

                    # TODO: Add flash message
                    return Redirect(path=f"/admin/users/{user_id}")

                except UserNotFoundError as e:
                    if request.app.logger:
                        request.app.logger.warning(f"User {user_id} not found for edit by admin {current_user.id}: {e}")
                    return Redirect(path="/admin/users")
                except InsufficientPermissions as e:
                    if request.app.logger:
                        request.app.logger.warning(f"Unauthorized user update attempt by user {current_user.id}: {e}")
                    return Template(
                        "admin/user_edit.html",
                        context={
                            "form": form,
                            "user": viewed_user,
                            "error": _("You don't have permission to perform this action"),
                        },
                    )
                except ValueError as e:
                    if request.app.logger:
                        request.app.logger.warning(
                            f"Validation error updating user {user_id} by admin {current_user.id}: {e}"
                        )
                    return Template(
                        "admin/user_edit.html",
                        context={"form": form, "user": viewed_user, "error": str(e)},
                    )
                except Exception as e:
                    if request.app.logger:
                        request.app.logger.error(f"Error updating user {user_id} by admin {current_user.id}: {e}")
                    return Template(
                        "admin/user_edit.html",
                        context={
                            "form": form,
                            "user": viewed_user,
                            "error": _("An error occurred while updating the user"),
                        },
                    )

            return Template("admin/user_edit.html", context={"form": form, "user": viewed_user})

        except UserNotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"User {user_id} not found for edit by admin {current_user.id}: {e}")
            return Redirect(path="/admin/users")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized access to user edit by user {current_user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(
                    f"Error loading user edit page for user {user_id}, admin {current_user.id}: {e}"
                )
            return Redirect(path="/admin/users")

    @get("/invites", sync_to_thread=False)
    def list_invites_page(self, request: Request) -> Template | Redirect:
        """List all invites with statistics."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                # Get all invites (include expired to show full history)
                invites = list_invites(uow=uow, user_id=user.id, include_expired=True)

                # Get invite statistics
                stats = get_invite_statistics(uow, user.id)

            return Template("admin/invites.html", context={"invites": invites, "stats": stats})

        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized access to invite list by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error listing invites for admin {user.id}: {e}")
            return Template("errors/500.html", status_code=500)

    @get("/invites/create", sync_to_thread=False)
    def get_create_invite(self, request: Request) -> Template:
        """Display create invite form."""
        form = CreateInviteForm()
        return Template("admin/invite_create.html", context={"form": form})

    @post("/invites/create", sync_to_thread=False)
    def post_create_invite(
        self,
        request: Request,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Create a new user invite."""
        current_user = request.user
        assert isinstance(current_user, User)

        form = CreateInviteForm(data)

        if form.validate():
            try:
                # Form coerce function already converts to GlobalRole enum
                global_role = form.global_role.data

                # Get expiry hours, use default if not provided
                expires_in_hours = form.expires_in_hours.data or 168

                uow = bootstrap.bootstrap()
                with uow:
                    invite = generate_invite(
                        uow=uow,
                        created_by_user_id=current_user.id,
                        global_role=global_role,
                        expires_in_hours=expires_in_hours,
                    )

                # TODO: Add flash message for invite code
                # TODO: If email is provided, send invite email

                return Redirect(path=f"/admin/invites/{invite.id}")

            except UserNotFoundError as e:
                if request.app.logger:
                    request.app.logger.warning(f"User not found while creating invite by admin {current_user.id}: {e}")
                return Template(
                    "admin/invite_create.html",
                    context={"form": form, "error": _("An error occurred while creating the invite")},
                )
            except InsufficientPermissions as e:
                if request.app.logger:
                    request.app.logger.warning(f"Unauthorized invite creation attempt by user {current_user.id}: {e}")
                return Redirect(path="/admin/invites")
            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Error creating invite by admin {current_user.id}: {e}")
                return Template(
                    "admin/invite_create.html",
                    context={"form": form, "error": _("An error occurred while creating the invite")},
                )

        return Template("admin/invite_create.html", context={"form": form})

    @get("/invites/{invite_id:uuid}", sync_to_thread=False)
    def view_invite(self, request: Request, invite_id: uuid.UUID) -> Template | Redirect:
        """View a single invite's details."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                invite = get_invite_details(uow, invite_id, user.id)

            return Template("admin/invite_view.html", context={"invite": invite})

        except InviteNotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Invite {invite_id} not found for admin {user.id}: {e}")
            return Redirect(path="/admin/invites")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized access to invite view by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error viewing invite {invite_id} for admin {user.id}: {e}")
            return Redirect(path="/admin/invites")

    @post("/invites/{invite_id:uuid}/revoke", sync_to_thread=False)
    def revoke_invite_route(self, request: Request, invite_id: uuid.UUID) -> Redirect:
        """Revoke an invite to prevent its use."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                revoke_invite(uow=uow, invite_id=invite_id, user_id=user.id)

            # TODO: Add flash message
            return Redirect(path="/admin/invites")

        except InviteNotFoundError as e:
            if request.app.logger:
                request.app.logger.warning(f"Invite {invite_id} not found for revocation by admin {user.id}: {e}")
            return Redirect(path="/admin/invites")
        except InsufficientPermissions as e:
            if request.app.logger:
                request.app.logger.warning(f"Unauthorized invite revocation attempt by user {user.id}: {e}")
            return Redirect(path="/dashboard")
        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error revoking invite {invite_id} by admin {user.id}: {e}")
            return Redirect(path="/admin/invites")

    @post("/invites/cleanup", sync_to_thread=False)
    def cleanup_invites_route(self, request: Request) -> Redirect:
        """Clean up expired invites."""
        user = request.user
        assert isinstance(user, User)

        try:
            uow = bootstrap.bootstrap()
            with uow:
                cleanup_expired_invites(uow=uow)

            # TODO: Add flash message with count
            return Redirect(path="/admin/invites")

        except Exception as e:
            if request.app.logger:
                request.app.logger.error(f"Error cleaning up invites by admin {user.id}: {e}")
            return Redirect(path="/admin/invites")
