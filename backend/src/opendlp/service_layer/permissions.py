"""ABOUTME: Permission checking utilities for assembly and global role authorization
ABOUTME: Provides functions and decorators for role-based access control throughout the system"""

import annotationlib
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any

import structlog

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import GLOBAL_ROLE_GRANTS, PROJECT_ROLE_GRANTS, GlobalPermission, ProjectPermission
from opendlp.domain.users import User

from .exceptions import AssemblyNotFoundError, InsufficientPermissions, UserNotFoundError

if TYPE_CHECKING:
    from .unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)

# The role wording used in InsufficientPermissions for manage-level actions. It
# feeds user-facing error messages, so it lives once here for every service that
# guards on can_manage_assembly.
MANAGE_ROLE = "assembly-manager or admin"


def load_user_and_assembly(uow: AbstractUnitOfWork, user_id: Any, assembly_id: Any) -> tuple[User, Assembly]:
    """Fetch a user and assembly by id, raising the not-found errors services expect.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")
    return user, assembly


def project_permissions_for(user: User, assembly: Assembly) -> frozenset[ProjectPermission]:
    """Everything this user may do on this project, from every source of grants."""
    granted = set(GLOBAL_ROLE_GRANTS[user.global_role].project_permissions_everywhere)
    for role in user.assembly_roles:
        if role.assembly_id == assembly.id:
            granted |= PROJECT_ROLE_GRANTS[role.role]
    return frozenset(granted)


def has_project_permission(user: User, assembly: Assembly, permission: ProjectPermission) -> bool:
    """Whether the user may do this on this project."""
    return permission in project_permissions_for(user, assembly)


def holds_everywhere(user: User, permission: ProjectPermission) -> bool:
    """Whether the user's global role grants this permission on every project, member or not."""
    return permission in GLOBAL_ROLE_GRANTS[user.global_role].project_permissions_everywhere


def global_permissions_for(user: User) -> frozenset[GlobalPermission]:
    """Everything this user may do outside any one project."""
    return GLOBAL_ROLE_GRANTS[user.global_role].global_permissions


def has_global_permission(user: User, permission: GlobalPermission) -> bool:
    """Whether the user may do this outside any one project."""
    return permission in global_permissions_for(user)


# Capability functions. Ask one of these rather than comparing global roles, so
# a future permissions refactor has one file to replace. Every capability has
# one of two shapes: (user) -> bool, or (user, assembly) -> bool. Each is
# answered by the permission that matches it today.


def can_manage_assembly(user: User, assembly: Assembly) -> bool:
    """Whether the user may manage (edit/delete) an assembly."""
    return has_project_permission(user, assembly, ProjectPermission.EDIT_PROJECT_DETAILS)


def can_view_assembly(user: User, assembly: Assembly) -> bool:
    """Whether the user may view an assembly."""
    return has_project_permission(user, assembly, ProjectPermission.VIEW_PROJECT)


def can_edit_respondent(user: User, assembly: Assembly) -> bool:
    """Who can edit respondent attributes via the backoffice edit page."""
    return has_project_permission(user, assembly, ProjectPermission.EDIT_RESPONDENTS)


def can_call_confirmations(user: User, assembly: Assembly) -> bool:
    """Whether the user may call confirmations for an assembly."""
    return has_project_permission(user, assembly, ProjectPermission.RECORD_CONFIRMATIONS)


def has_global_admin(user: User) -> bool:
    """Check if user has global admin privileges."""
    return has_global_permission(user, GlobalPermission.MANAGE_USERS)


def can_create_assembly(user: User) -> bool:
    """Whether the user may create a new assembly."""
    return has_global_permission(user, GlobalPermission.CREATE_PROJECT)


def can_see_all_assemblies(user: User) -> bool:
    """Whether the user sees every assembly, rather than only those they hold a role on."""
    return has_global_permission(user, GlobalPermission.SEE_ALL_PROJECTS)


def can_administer_site(user: User) -> bool:
    """Whether the user may manage users, invites and the site admin UI."""
    return has_global_admin(user)


def can_manage_assembly_members(user: User, assembly: Assembly) -> bool:
    """Whether the user may add and remove members of this assembly."""
    return has_project_permission(user, assembly, ProjectPermission.MANAGE_TEAM)


@dataclass(frozen=True)
class UserCapabilities:
    """The global capabilities of one user, in the form templates ask for them.

    Injected into every template context as `perms`, including for anonymous
    visitors, so a template never has to check `current_user.is_authenticated`
    before asking what is permitted.
    """

    create_assembly: bool = False
    see_all_assemblies: bool = False
    administer_site: bool = False


NO_CAPABILITIES = UserCapabilities()


def capabilities_for(user: User) -> UserCapabilities:
    """Gather one user's global capabilities for template use."""
    return UserCapabilities(
        create_assembly=can_create_assembly(user),
        see_all_assemblies=can_see_all_assemblies(user),
        administer_site=can_administer_site(user),
    )


# The parameters the service decorators read from the decorated function, by
# name. `user_id` must be the *acting* user.
_ASSEMBLY_PERMISSION_PARAMETERS = ("uow", "user_id", "assembly_id")


def _bind_by_name(decorator_name: str, func: Callable[..., Any]) -> Callable[..., tuple[Any, Any, Any]]:
    """Check `func` takes uow, user_id and assembly_id, and return a reader for them.

    Raises TypeError at once if any is missing, so an undecoratable function
    fails at import rather than going unchecked.
    """
    signature = inspect.signature(func, annotation_format=annotationlib.Format.FORWARDREF)
    missing = [name for name in _ASSEMBLY_PERMISSION_PARAMETERS if name not in signature.parameters]
    if missing:
        raise TypeError(
            f"@{decorator_name} needs {func.__qualname__} to take parameters named "
            f"{', '.join(_ASSEMBLY_PERMISSION_PARAMETERS)}; missing: {', '.join(missing)}"
        )

    def read(*args: Any, **kwargs: Any) -> tuple[Any, Any, Any]:
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        return bound.arguments["uow"], bound.arguments["user_id"], bound.arguments["assembly_id"]

    return read


def check_project_permission(user: User, assembly: Assembly, permission: ProjectPermission) -> None:
    """Raise InsufficientPermissions unless the user holds the permission on this project.

    The message is generic; the refused permission goes to the log.
    """
    if not has_project_permission(user, assembly, permission):
        logger.warning(
            "Project permission refused",
            user_id=str(user.id),
            assembly_id=str(assembly.id),
            permission=permission.value,
        )
        raise InsufficientPermissions()


def check_global_permission(user: User, permission: GlobalPermission) -> None:
    """Raise InsufficientPermissions unless the user holds the global permission."""
    if not has_global_permission(user, permission):
        logger.warning("Global permission refused", user_id=str(user.id), permission=permission.value)
        raise InsufficientPermissions()


def require_project_permission_for(
    uow: AbstractUnitOfWork, user_id: Any, assembly_id: Any, permission: ProjectPermission
) -> tuple[User, Assembly]:
    """Load the user and project, and refuse unless the user holds the permission there.

    Returns the loaded user and assembly, which callers need next.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = load_user_and_assembly(uow, user_id, assembly_id)
    check_project_permission(user, assembly, permission)
    return user, assembly


def require_project_permission(
    permission: ProjectPermission,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator requiring a project permission for a service function.

    The decorated function must have parameters named `uow`, `user_id` and
    `assembly_id`, where `user_id` is the user performing the action - not a
    user being acted upon. They are found by name, so the check runs however the
    caller passes them.

    Raises:
        TypeError: At decoration time, if the function lacks a required parameter

    Usage:
        @require_project_permission(ProjectPermission.RUN_SELECTION)
        def start_db_select_task(uow, user_id, assembly_id, ...):
            ...
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        read = _bind_by_name("require_project_permission", func)

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            uow, user_id, assembly_id = read(*args, **kwargs)
            require_project_permission_for(uow, user_id, assembly_id, permission)
            return func(*args, **kwargs)

        return wrapper

    return decorator


def require_assembly_permission(
    permission_func: Callable[[User, Assembly], bool],
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """
    Decorator to require assembly permission for a service function.

    The decorated function must have parameters named `uow`, `user_id` and
    `assembly_id`, where `user_id` is the user performing the action - not a
    user being acted upon. They are found by name, so the check runs however the
    caller passes them, and a function without them fails when it is decorated
    rather than going unchecked.

    Args:
        permission_func: Function that checks permission (user, assembly) -> bool

    Returns:
        Decorator function

    Raises:
        TypeError: At decoration time, if the function lacks a required parameter
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        read = _bind_by_name("require_assembly_permission", func)

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            uow, user_id, assembly_id = read(*args, **kwargs)
            user, assembly = load_user_and_assembly(uow, user_id, assembly_id)

            # Check permission using the provided function
            if not permission_func(user, assembly):
                raise InsufficientPermissions(
                    action=func.__name__, required_role=f"permission check: {permission_func.__name__}"
                )

            return func(*args, **kwargs)

        return wrapper

    return decorator
