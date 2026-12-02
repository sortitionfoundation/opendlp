"""ABOUTME: Permission checking utilities for assembly and global role authorization
ABOUTME: Provides functions and decorators for role-based access control throughout the system"""

import annotationlib
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any

from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, GlobalRole

from .exceptions import AssemblyNotFoundError, InsufficientPermissions, UserNotFoundError

if TYPE_CHECKING:
    from .unit_of_work import AbstractUnitOfWork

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


def can_manage_assembly(user: User, assembly: Assembly) -> bool:
    """
    Check if user can manage (edit/delete) an assembly.

    Args:
        user: User to check permissions for
        assembly: Assembly to check permissions on

    Returns:
        True if user can manage the assembly
    """
    # Global admins can manage all assemblies
    if user.global_role == GlobalRole.ADMIN:
        return True

    # Check assembly-specific roles
    for role in user.assembly_roles:
        if role.assembly_id == assembly.id and role.role == AssemblyRole.ASSEMBLY_MANAGER:
            return True

    return False


def can_view_assembly(user: User, assembly: Assembly) -> bool:
    """
    Check if user can view an assembly.

    Args:
        user: User to check permissions for
        assembly: Assembly to check permissions on

    Returns:
        True if user can view the assembly
    """
    # Global admins can view all assemblies
    if user.global_role == GlobalRole.ADMIN:
        return True

    # Check assembly-specific roles
    return any(role.assembly_id == assembly.id for role in user.assembly_roles)


def can_edit_respondent(user: User, assembly: Assembly) -> bool:
    """Who can edit respondent attributes via the backoffice edit page."""
    if user.global_role == GlobalRole.ADMIN:
        return True
    for role in user.assembly_roles:
        if role.assembly_id == assembly.id and role.role in (
            AssemblyRole.ASSEMBLY_MANAGER,
            AssemblyRole.CONFIRMATION_CALLER,
        ):
            return True
    return False


def can_call_confirmations(user: User, assembly: Assembly) -> bool:
    """
    Check if user can call confirmations for an assembly.

    Args:
        user: User to check permissions for
        assembly: Assembly to check permissions on

    Returns:
        True if user can call confirmations
    """
    # Global admins can call confirmations for all assemblies
    if user.global_role == GlobalRole.ADMIN:
        return True

    # Check for confirmation caller role
    for role in user.assembly_roles:
        if role.assembly_id == assembly.id and role.role in (
            AssemblyRole.ASSEMBLY_MANAGER,
            AssemblyRole.CONFIRMATION_CALLER,
        ):
            return True

    return False


def has_global_admin(user: User) -> bool:
    """Check if user has global admin privileges."""
    return user.global_role == GlobalRole.ADMIN


# Capability functions. Ask one of these rather than comparing global roles, so
# a future permissions refactor has one file to replace. Every capability has
# one of two shapes: (user) -> bool, or (user, assembly) -> bool.


def can_create_assembly(user: User) -> bool:
    """Whether the user may create a new assembly."""
    return user.global_role in (GlobalRole.ADMIN, GlobalRole.ORGANISER)


def can_see_all_assemblies(user: User) -> bool:
    """Whether the user sees every assembly, rather than only those they hold a role on."""
    return user.global_role == GlobalRole.ADMIN


def can_administer_site(user: User) -> bool:
    """Whether the user may manage users, invites and the site admin UI."""
    return has_global_admin(user)


def can_manage_assembly_members(user: User, assembly: Assembly) -> bool:
    """Whether the user may add and remove members of this assembly."""
    return can_manage_assembly(user, assembly)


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


# The parameters require_assembly_permission reads from the decorated function,
# by name. `user_id` must be the *acting* user.
_ASSEMBLY_PERMISSION_PARAMETERS = ("uow", "user_id", "assembly_id")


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

    Usage:
        @require_assembly_permission(can_manage_assembly)
        def start_db_select_task(uow, user_id, assembly_id, ...):
            ...
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(func, annotation_format=annotationlib.Format.FORWARDREF)
        missing = [name for name in _ASSEMBLY_PERMISSION_PARAMETERS if name not in signature.parameters]
        if missing:
            raise TypeError(
                f"@require_assembly_permission needs {func.__qualname__} to take parameters named "
                f"{', '.join(_ASSEMBLY_PERMISSION_PARAMETERS)}; missing: {', '.join(missing)}"
            )

        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            uow = bound.arguments["uow"]
            user_id = bound.arguments["user_id"]
            assembly_id = bound.arguments["assembly_id"]

            # Get user and assembly from repositories
            user = uow.users.get(user_id)
            if not user:
                raise UserNotFoundError(f"User {user_id} not found")

            assembly = uow.assemblies.get(assembly_id)
            if not assembly:
                raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

            # Check permission using the provided function
            if not permission_func(user, assembly):
                raise InsufficientPermissions(
                    action=func.__name__, required_role=f"permission check: {permission_func.__name__}"
                )

            return func(*args, **kwargs)

        return wrapper

    return decorator
