"""ABOUTME: Authentication and authorization decorators for Flask routes
ABOUTME: Provides decorators that refuse a request unless the user holds a global or project permission"""

import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

import structlog
from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

from opendlp.bootstrap import get_flask_uow
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.feature_flags import has_feature
from opendlp.service_layer.exceptions import ProjectArchived
from opendlp.service_layer.permissions import has_global_permission, has_project_permission
from opendlp.translations import _

F = TypeVar("F", bound=Callable[..., Any])


logger = structlog.get_logger(__name__)


def require_feature(flag_name: str) -> Callable[[F], F]:
    """Decorator that returns 404 unless the named feature flag is enabled.

    Args:
        flag_name: Name of the feature flag (without the FF_ prefix) to require

    Returns:
        Decorator function that enforces the feature flag requirement
    """

    def decorator(f: F) -> F:
        @wraps(f)
        def decorated_function(*args: Any, **kwargs: Any) -> Any:
            if not has_feature(flag_name):
                abort(404)
            return f(*args, **kwargs)

        return decorated_function  # type: ignore[return-value]

    return decorator


def require_global_permission(permission: GlobalPermission) -> Callable[[F], F]:
    """Decorator that requires the signed-in user to hold a global permission.

    Args:
        permission: The global permission required

    Returns:
        Decorator function that enforces the permission
    """

    def decorator(f: F) -> F:
        @wraps(f)
        def decorated_function(*args: Any, **kwargs: Any) -> Any:
            if not current_user.is_authenticated:
                flash(_("Please sign in to access this page"), "error")
                return redirect(url_for("auth.login", next=request.url))

            if not has_global_permission(current_user, permission):
                logger.warning(
                    "Global permission refused",
                    user_id=str(current_user.id),
                    permission=permission.value,
                    endpoint=request.endpoint,
                )
                abort(403)

            return f(*args, **kwargs)

        return decorated_function  # type: ignore[return-value]

    return decorator


def require_project_permission(permission: ProjectPermission, *, even_if_archived: bool = False) -> Callable[[F], F]:
    """Decorator that requires a permission on the project named by the route's assembly_id.

    A permission an archived project withholds (WITHHELD_WHILE_ARCHIVED) is
    refused with a message saying the project is archived, and a way back to
    it, rather than a bare 403 - unless `even_if_archived` is set.

    Args:
        permission: The project permission required
        even_if_archived: Allow it on an archived project too, as the roles grant it

    Returns:
        Decorator that enforces the permission for assembly_id parameter
    """

    def decorator(f: F) -> F:
        @wraps(f)
        def decorated_function(*args: Any, **kwargs: Any) -> Any:
            if not current_user.is_authenticated:
                flash(_("Please sign in to access this page"), "error")
                return redirect(url_for("auth.login", next=request.url))

            # Extract assembly_id from kwargs or args
            assembly_id = kwargs.get("assembly_id")
            if not assembly_id:
                # Try to get from URL parameters
                assembly_id = request.view_args.get("assembly_id") if request.view_args else None

            if not assembly_id:
                logger.error(f"No assembly_id found for permission check in {request.endpoint}")
                abort(400)

            try:
                assembly_uuid = uuid.UUID(str(assembly_id))

                uow = get_flask_uow()
                with uow:
                    assembly = uow.assemblies.get(assembly_uuid)
                    if not assembly:
                        abort(404)

                    if not has_project_permission(
                        current_user, assembly, permission, even_if_archived=even_if_archived
                    ) and has_project_permission(current_user, assembly, permission, even_if_archived=True):
                        logger.info(
                            "Project permission withheld while archived",
                            user_id=str(current_user.id),
                            assembly_id=str(assembly_id),
                            permission=permission.value,
                            endpoint=request.endpoint,
                        )
                        flash(ProjectArchived().user_msg(), "error")
                        return redirect(url_for("backoffice.view_assembly", assembly_id=assembly_uuid))

                    if not has_project_permission(
                        current_user, assembly, permission, even_if_archived=even_if_archived
                    ):
                        logger.warning(
                            "Project permission refused",
                            user_id=str(current_user.id),
                            assembly_id=str(assembly_id),
                            permission=permission.value,
                            endpoint=request.endpoint,
                        )
                        abort(403)

                return f(*args, **kwargs)

            except ValueError, TypeError:
                abort(400)

        return decorated_function  # type: ignore[return-value]

    return decorator
