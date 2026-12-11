"""ABOUTME: Permission checking utilities for assembly and global role authorization
ABOUTME: Provides functions and decorators for role-based access control throughout the system"""

import annotationlib
import inspect
from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

import structlog

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import (
    GLOBAL_ROLE_GRANTS,
    PROJECT_ROLE_GRANTS,
    WITHHELD_BY_PROJECT_TYPE,
    WITHHELD_WHILE_ARCHIVED,
    GlobalPermission,
    ProjectPermission,
)
from opendlp.domain.users import User

from .exceptions import (
    AssemblyNotFoundError,
    InsufficientPermissions,
    ProjectArchived,
    ProjectIsTemplate,
    UserNotFoundError,
)

if TYPE_CHECKING:
    from .unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)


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


def _granted_by_roles(user: User, assembly: Assembly) -> frozenset[ProjectPermission]:
    """What the user's global role and their roles on this project grant, before anything is withheld."""
    granted = set(GLOBAL_ROLE_GRANTS[user.global_role].project_permissions_everywhere)
    for role in user.assembly_roles:
        if role.assembly_id == assembly.id:
            granted |= PROJECT_ROLE_GRANTS[role.role]
    return frozenset(granted)


def project_permissions_for(user: User, assembly: Assembly) -> frozenset[ProjectPermission]:
    """Everything this user may do on this project, from every source of grants.

    An archived project withholds WITHHELD_WHILE_ARCHIVED, and a project's type
    withholds its row of WITHHELD_BY_PROJECT_TYPE, whatever the roles grant, so
    pages built from this set offer nothing the project refuses.
    """
    granted = _granted_by_roles(user, assembly) - WITHHELD_BY_PROJECT_TYPE[assembly.project_type]
    if not assembly.is_active():
        granted -= WITHHELD_WHILE_ARCHIVED
    return granted


def has_project_permission(user: User, assembly: Assembly, permission: ProjectPermission) -> bool:
    """Whether the user may do this on this project."""
    return permission in project_permissions_for(user, assembly)


def withheld_by_archiving(user: User, assembly: Assembly, permission: ProjectPermission) -> bool:
    """Whether the user would hold this permission were the project not archived.

    It tells a refusal that unarchiving would lift from one it would not.
    """
    return (
        not assembly.is_active()
        and permission in WITHHELD_WHILE_ARCHIVED
        and permission in _granted_by_roles(user, assembly)
    )


def withheld_by_project_type(user: User, assembly: Assembly, permission: ProjectPermission) -> bool:
    """Whether the user would hold this permission were the project of another type."""
    return permission in WITHHELD_BY_PROJECT_TYPE[assembly.project_type] and permission in _granted_by_roles(
        user, assembly
    )


def withheld_refusal(user: User, assembly: Assembly, permission: ProjectPermission) -> InsufficientPermissions | None:
    """The refusal that says why the project withholds a permission the user's roles grant, if it does.

    Archiving comes first: it is the first thing the user would have to undo.
    """
    if withheld_by_archiving(user, assembly, permission):
        return ProjectArchived(permission)
    if withheld_by_project_type(user, assembly, permission):
        return ProjectIsTemplate(permission)
    return None


def holds_everywhere(user: User, permission: ProjectPermission) -> bool:
    """Whether the user's global role grants this permission on every project, member or not."""
    return permission in GLOBAL_ROLE_GRANTS[user.global_role].project_permissions_everywhere


def global_permissions_for(user: User) -> frozenset[GlobalPermission]:
    """Everything this user may do outside any one project."""
    return GLOBAL_ROLE_GRANTS[user.global_role].global_permissions


def has_global_permission(user: User, permission: GlobalPermission) -> bool:
    """Whether the user may do this outside any one project."""
    return permission in global_permissions_for(user)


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

    The message is generic; the refused permission goes to the log. Refused
    only because the project is archived, or because of its type, it raises
    ProjectArchived or ProjectIsTemplate instead, whose message says so.
    """
    if not has_project_permission(user, assembly, permission):
        refusal = withheld_refusal(user, assembly, permission)
        if refusal is not None:
            logger.info(
                "Project permission withheld by the project",
                user_id=str(user.id),
                assembly_id=str(assembly.id),
                permission=permission.value,
                reason=type(refusal).__name__,
            )
            raise refusal
        logger.warning(
            "Project permission refused",
            user_id=str(user.id),
            assembly_id=str(assembly.id),
            permission=permission.value,
        )
        raise InsufficientPermissions(permission)


def check_global_permission(user: User, permission: GlobalPermission) -> None:
    """Raise InsufficientPermissions unless the user holds the global permission."""
    if not has_global_permission(user, permission):
        logger.warning("Global permission refused", user_id=str(user.id), permission=permission.value)
        raise InsufficientPermissions(permission)


def require_project_permission_for(
    uow: AbstractUnitOfWork,
    user_id: Any,
    assembly_id: Any,
    permission: ProjectPermission,
) -> tuple[User, Assembly]:
    """Load the user and project, and refuse unless the user holds the permission there.

    Returns the loaded user and assembly, which callers need next.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = load_user_and_assembly(uow, user_id, assembly_id)
    check_project_permission(user, assembly, permission)
    return user, assembly


def require_project_permission(permission: ProjectPermission) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator requiring a project permission for a service function.

    A permission in WITHHELD_WHILE_ARCHIVED is refused on an archived project
    with ProjectArchived, and one the project's type withholds with
    ProjectIsTemplate.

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
