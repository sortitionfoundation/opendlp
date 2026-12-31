"""ABOUTME: User management service layer with business logic for user operations
ABOUTME: Handles user creation, authentication, role assignment, and invite validation"""

import uuid
from datetime import UTC, datetime

import structlog

from opendlp.adapters.email import EmailAdapter
from opendlp.adapters.template_renderer import TemplateRenderer
from opendlp.adapters.url_generator import URLGenerator
from opendlp.config import get_data_agreement_version, get_terms_version
from opendlp.domain.activity_events import TeamMemberAdded, TeamMemberRemoved, TeamMemberRoleChanged
from opendlp.domain.assembly import Assembly
from opendlp.domain.email_confirmation import EmailConfirmationToken
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import (
    AssemblyRole,
    AssemblyStatus,
    GlobalRole,
    assembly_role_email_headings,
    assembly_role_email_summaries,
    assembly_role_labels,
)

from . import two_factor_service
from .email_confirmation_service import create_confirmation_token
from .exceptions import (
    AssemblyNotFoundError,
    CannotDisableSelf,
    CannotRemoveLastAssemblyManager,
    CannotRemoveLastAuthMethod,
    EmailNotConfirmed,
    InsufficientPermissions,
    InvalidCredentials,
    InvalidInvite,
    NotFoundError,
    PasswordTooWeak,
    ServiceLayerError,
    UserAlreadyExists,
    UserNotFoundError,
)
from .permissions import (
    check_global_permission,
    check_project_permission,
    has_global_permission,
    has_project_permission,
    holds_everywhere,
)
from .security import TempUser, hash_password, validate_password_strength, verify_password
from .unit_of_work import AbstractUnitOfWork

logger = structlog.get_logger(__name__)


def create_user(
    uow: AbstractUnitOfWork,
    email: str,
    password: str | None = None,
    first_name: str = "",
    last_name: str = "",
    oauth_provider: str | None = None,
    oauth_id: str | None = None,
    invite_code: str | None = None,
    global_role: GlobalRole | None = None,
    is_active: bool = True,
    accept_data_agreement: bool = False,
    auto_confirm_email: bool = False,
    accept_terms: bool = False,
) -> tuple[User, EmailConfirmationToken | None]:
    """
    Create a new user with proper validation.

    Args:
        uow: Unit of Work for database operations
        email: User's email address
        password: Plain text password (will be hashed)
        first_name: User's first name (optional)
        last_name: User's last name (optional)
        oauth_provider: OAuth provider (e.g., 'google')
        oauth_id: OAuth provider user ID
        invite_code: invite code for registration
        global_role: role for the user
        accept_data_agreement: whether the user agreed to the data agreement;
            recorded with the time and the version in force now
        auto_confirm_email: if True, mark email as confirmed immediately
            (used for CLI-created users where no confirmation email is sent)
        accept_terms: whether the user agreed to the Terms and Conditions;
            recorded with the time and the version in force now

    Returns:
        Tuple of (User instance, EmailConfirmationToken or None)
        Token is None for OAuth users or auto-confirmed users

    Raises:
        UserAlreadyExists: If email already exists
        InvalidInvite: If invite code is invalid/expired/used
        ValueError: If password validation fails

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if global_role and invite_code:
        raise ServiceLayerError("create_user: Cannot have both invite_code and global_role")
    if not global_role and not invite_code:
        raise ServiceLayerError("create_user: Need either invite_code or global_role")
    # Check for existing users
    existing_user = uow.users.get_by_email(email)
    if existing_user:
        raise UserAlreadyExists(email=email)

    # temporary user to pass to password validation
    temp_user = TempUser(email=email, first_name=first_name, last_name=last_name)

    # Handle password validation and hashing
    password_hash = None
    if password:
        is_valid, error_msg = validate_password_strength(password, temp_user)
        if not is_valid:
            raise PasswordTooWeak(error_msg)
        password_hash = hash_password(password)

    # Validate invite code (but don't mark as used yet)
    # Do this AFTER checking the password, so the invite validation happens
    # before creating the user, but we mark it as used only after user creation succeeds.
    user_role = validate_invite(uow, invite_code) if invite_code else global_role
    assert isinstance(user_role, GlobalRole)

    # Create the user
    # OAuth users and CLI-created users are auto-confirmed
    email_confirmed_at = datetime.now(UTC) if (oauth_provider or auto_confirm_email) else None

    user = User(
        email=email,
        global_role=user_role,
        first_name=first_name,
        last_name=last_name,
        password_hash=password_hash,
        oauth_provider=oauth_provider,
        oauth_id=oauth_id,
        is_active=is_active,
        email_confirmed_at=email_confirmed_at,
    )

    # Record what the user agreed to, each document with the version in force now
    if accept_data_agreement:
        user.mark_data_agreement_agreed(get_data_agreement_version())
    if accept_terms:
        user.mark_terms_agreed(get_terms_version())

    uow.users.add(user)

    # Mark invite as used now that user creation succeeded
    if invite_code:
        use_invite(uow, invite_code, user.id)

    # Create confirmation token for password users who need email confirmation
    token = None
    if password and not oauth_provider and not auto_confirm_email:
        token = create_confirmation_token(uow, user.id)

    detached_user = user.create_detached_copy()
    detached_token = token.create_detached_copy() if token else None
    return detached_user, detached_token


def authenticate_user(uow: AbstractUnitOfWork, email: str, password: str) -> User:
    """
    Authenticate a user with email and password.

    Args:
        uow: Unit of Work for database operations
        email: User's email address
        password: Plain text password

    Returns:
        Authenticated User instance

    Raises:
        InvalidCredentials: If authentication fails
        EmailNotConfirmed: If email is not confirmed

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get_by_email(email)

    if not user or not user.is_active:
        raise InvalidCredentials()

    if not user.password_hash or not verify_password(password, user.password_hash):
        raise InvalidCredentials()

    # Check email confirmation for password users
    if not user.email_confirmed_at:
        raise EmailNotConfirmed()

    return user.create_detached_copy()


def get_user_assemblies(uow: AbstractUnitOfWork, user_id: uuid.UUID) -> list[Assembly]:
    """Get all assemblies a user has access to.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    # Only global admins see every assembly
    if has_global_permission(user, GlobalPermission.SEE_ALL_PROJECTS):
        return list(uow.assemblies.get_active_assemblies())

    # Regular users see only assemblies they have specific roles for
    return list(uow.assemblies.get_assemblies_for_user(user_id))


def get_user_member_assemblies(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, status: AssemblyStatus = AssemblyStatus.ACTIVE
) -> list[Assembly]:
    """The assemblies with this status the user holds a role on, newest first.

    What the Your projects page lists, for everyone: an admin too sees only the
    projects they are a member of there, and finds the rest under All projects.
    Unlike get_user_assemblies, which answers what a user may see.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    return list(uow.assemblies.get_assemblies_for_user(user_id, status=status))


def assign_assembly_role(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    role: AssemblyRole,
) -> UserAssemblyRole:
    """
    Assign an assembly role to a user, as part of creating or cloning a project.

    Records nothing of its own: the project's own creation is what the activity
    log shows. Use grant_user_assembly_role() for a change to a team.

    Args:
        uow: Unit of Work for database operations
        user_id: User to assign role to
        assembly_id: Assembly for the role
        role: Role to assign

    Returns:
        Created UserAssemblyRole instance

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # TODO: consider if we want a user to have multiple roles
    # Maybe we need to have two roles where one is not a superset of the other?
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    # Check if role already exists
    existing_role = next((r for r in user.assembly_roles if r.assembly_id == assembly_id), None)

    if existing_role:
        # Update existing role
        assert isinstance(existing_role, UserAssemblyRole)
        existing_role.role = role
        assembly_role = existing_role
    else:
        # Create new role
        assembly_role = UserAssemblyRole(
            user_id=user_id,
            assembly_id=assembly_id,
            role=role,
        )
        user.assembly_roles.append(assembly_role)

    return assembly_role


def validate_invite(uow: AbstractUnitOfWork, invite_code: str) -> GlobalRole:
    """
    Validate an invite code without marking it as used.

    Args:
        uow: Unit of Work for database operations
        invite_code: The invite code to validate

    Returns:
        GlobalRole that the invite grants

    Raises:
        InvalidInvite: If invite is invalid, expired, or already used

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Note this is called from create_user() inside a `with uow:` block
    # so we don't need a `with uow:` block in this function.
    invite = uow.user_invites.get_by_code(invite_code)
    if not invite:
        raise InvalidInvite(invite_code, "Invite code not found")

    if not invite.is_valid():
        if invite.used_by:
            raise InvalidInvite(invite_code, "Invite code already used")
        raise InvalidInvite(invite_code, "Invite code expired")

    return invite.global_role


def use_invite(uow: AbstractUnitOfWork, invite_code: str, user_id: uuid.UUID) -> None:
    """
    Mark an invite code as used by a user.

    Args:
        uow: Unit of Work for database operations
        invite_code: The invite code to mark as used
        user_id: ID of the user using the invite

    Raises:
        InvalidInvite: If invite is not found
        ValueError: If invite is already used or invalid

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Note this is called from create_user() inside a `with uow:` block
    # so we don't need a `with uow:` block in this function.
    invite = uow.user_invites.get_by_code(invite_code)
    if not invite:
        raise InvalidInvite(invite_code, "Invite code not found")

    invite.use(user_id)


def validate_and_use_invite(uow: AbstractUnitOfWork, invite_code: str, user_id: uuid.UUID | None = None) -> GlobalRole:
    """
    Validate an invite code and optionally mark it as used.

    DEPRECATED: Use validate_invite() and use_invite() separately for clearer logic.

    Args:
        uow: Unit of Work for database operations
        invite_code: The invite code to validate
        user_id: Optional user ID if marking as used

    Returns:
        GlobalRole that the invite grants

    Raises:
        InvalidInvite: If invite is invalid, expired, or already used

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    role = validate_invite(uow, invite_code)
    if user_id:
        use_invite(uow, invite_code, user_id)
    return role


def find_or_create_oauth_user(
    uow: AbstractUnitOfWork,
    provider: str,
    oauth_id: str,
    email: str,
    first_name: str = "",
    last_name: str = "",
    invite_code: str | None = None,
    accept_data_agreement: bool = False,
    open_signup: bool = False,
    accept_terms: bool = False,
) -> tuple[User, bool]:
    """
    Find existing OAuth user or create new one.

    This function handles three scenarios:
    1. OAuth user exists -> return existing user
    2. Email matches existing user -> link OAuth to that account
    3. New user -> create with an invite code, or without one when open_signup is on

    Args:
        uow: Unit of Work for database operations
        provider: OAuth provider (e.g., 'google')
        oauth_id: Provider's user ID
        email: User's email from OAuth
        first_name: User's first name from OAuth
        last_name: User's last name from OAuth
        invite_code: Required for new user creation unless open_signup is True
        accept_data_agreement: whether the user agreed to the data agreement;
            recorded on a new user only
        open_signup: when True, a new user may be created without an invite code
            (and is given the organiser role, mirroring email open signup)
        accept_terms: whether the user agreed to the Terms and Conditions;
            recorded on a new user only

    Returns:
        Tuple of (User, created_flag) where created_flag is True if user was created

    Raises:
        InvalidInvite: If invite code is invalid/expired when creating new user

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Check for existing OAuth user
    existing_user = uow.users.get_by_oauth_credentials(provider, oauth_id)
    if existing_user:
        return existing_user.create_detached_copy(), False

    # Check for existing user with same email (account linking)
    existing_user = uow.users.get_by_email(email)
    if existing_user:
        # Link OAuth to existing account and auto-confirm email
        existing_user.add_oauth_credentials(provider, oauth_id)
        if not existing_user.email_confirmed_at:
            existing_user.confirm_email()
        detached_user = existing_user.create_detached_copy()
        uow.commit()
        return detached_user, False

    # Create new user. An invite code is required unless open signup is on, in
    # which case the account gets the organiser role - the same rule the email
    # registration path applies (see _registration_role_args in the auth blueprint).
    if not invite_code and not open_signup:
        raise InvalidInvite(reason="Invite code required for new user registration")

    role_kwargs = {"invite_code": invite_code} if invite_code else {"global_role": GlobalRole.ORGANISER}
    user, _token = create_user(
        uow=uow,
        email=email,
        first_name=first_name,
        last_name=last_name,
        oauth_provider=provider,
        oauth_id=oauth_id,
        accept_data_agreement=accept_data_agreement,
        accept_terms=accept_terms,
        **role_kwargs,
    )
    # Token will be None for OAuth users (they're auto-confirmed)
    return user, True


def list_users_paginated(
    uow: AbstractUnitOfWork,
    admin_user_id: uuid.UUID,
    page: int = 1,
    per_page: int = 20,
    role_filter: str | None = None,
    active_filter: bool | None = None,
    search_term: str | None = None,
) -> tuple[list[User], int, int]:
    """
    List users with pagination and filtering (admin only).

    Args:
        uow: Unit of Work for database operations
        admin_user_id: ID of admin user requesting the list
        page: Page number (1-indexed)
        per_page: Number of results per page
        role_filter: Filter by global role
        active_filter: Filter by active status
        search_term: Search term for email/name

    Returns:
        Tuple of (users list, total count, total pages)

    Raises:
        UserNotFoundError: If admin user not found
        InsufficientPermissions: If user is not admin

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    admin_user = uow.users.get(admin_user_id)
    if not admin_user:
        raise UserNotFoundError(f"User {admin_user_id} not found")

    check_global_permission(admin_user, GlobalPermission.MANAGE_USERS)

    # Calculate offset
    offset = (page - 1) * per_page

    # Get paginated users
    users, total_count = uow.users.filter_paginated(
        role=role_filter,
        active=active_filter,
        search=search_term,
        limit=per_page,
        offset=offset,
    )

    # Calculate total pages
    total_pages = (total_count + per_page - 1) // per_page

    return [user.create_detached_copy() for user in users], total_count, total_pages


def get_user_by_id(uow: AbstractUnitOfWork, user_id: uuid.UUID, admin_user_id: uuid.UUID) -> User:
    """
    Get a user by ID (admin only).

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to fetch
        admin_user_id: ID of admin user requesting the data

    Returns:
        User instance

    Raises:
        UserNotFoundError: If user not found
        InsufficientPermissions: If requesting user is not admin

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    admin_user = uow.users.get(admin_user_id)
    if not admin_user:
        raise UserNotFoundError(f"Admin user {admin_user_id} not found")

    check_global_permission(admin_user, GlobalPermission.MANAGE_USERS)

    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    assert isinstance(user, User)
    return user.create_detached_copy()


def update_user(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    first_name: str | None = None,
    last_name: str | None = None,
    global_role: GlobalRole | None = None,
) -> User:
    """
    Update user details (admin only).

    Enabling and disabling an account is not done here - see `disable_user`
    and `enable_user`, which carry the lockout side effects with them.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to update
        admin_user_id: ID of admin performing the update
        first_name: New first name
        last_name: New last name
        global_role: New global role

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If user not found or invalid update
        InsufficientPermissions: If requesting user is not admin
        ValueError: If operation is not allowed on self

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    admin_user = uow.users.get(admin_user_id)
    if not admin_user:
        raise UserNotFoundError(f"Admin user {admin_user_id} not found")

    check_global_permission(admin_user, GlobalPermission.MANAGE_USERS)

    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assert isinstance(user, User)

    # Prevent admin from changing their own role (avoid lockout)
    if user_id == admin_user_id and global_role is not None and global_role != user.global_role:
        raise ValueError("Cannot change your own admin role")

    # Apply updates
    if first_name is not None:
        user.first_name = first_name
    if last_name is not None:
        user.last_name = last_name
    if global_role is not None:
        user.global_role = global_role

    return user.create_detached_copy()


def _target_of_admin_account_action(uow: AbstractUnitOfWork, user_id: uuid.UUID, admin_user_id: uuid.UUID) -> User:
    """Check the admin may enable and disable accounts, and return the one they are acting on."""
    admin_user = uow.users.get(admin_user_id)
    if not admin_user:
        raise UserNotFoundError(f"Admin user {admin_user_id} not found")

    check_global_permission(admin_user, GlobalPermission.MANAGE_USERS)

    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    assert isinstance(user, User)
    return user


def _warn_about_outstanding_invites(uow: AbstractUnitOfWork, user: User) -> None:
    """Log any usable invites the disabled user created, for a sysadmin to review.

    Disabling an account does nothing to invites it has already handed out, so
    someone with the account could still have a route back in through one. We
    log the ids rather than the codes - a code is a credential.
    """
    outstanding = [invite for invite in uow.user_invites.get_invites_created_by(user.id) if invite.is_valid()]
    if not outstanding:
        return

    logger.warning(
        "user.disabled.outstanding_invites",
        user_id=str(user.id),
        invite_count=len(outstanding),
        invite_ids=[str(invite.id) for invite in outstanding],
    )


def disable_user(uow: AbstractUnitOfWork, user_id: uuid.UUID, admin_user_id: uuid.UUID) -> User:
    """
    Lock a user out of the system (admin only).

    Beyond clearing the active flag this ends every session the user has, makes
    their password unusable, clears any 2FA enrolment and invalidates
    outstanding password reset and email confirmation tokens - so an attacker
    holding any of those loses them all at once. Re-enabling the account does
    not undo any of it; the user has to set a new password.

    No email is sent: if we suspect a compromise, whoever has the account may
    also have the mailbox.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to disable
        admin_user_id: ID of admin performing the action

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If either user is not found
        InsufficientPermissions: If requesting user is not admin
        CannotDisableSelf: If the admin is disabling their own account

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = _target_of_admin_account_action(uow, user_id, admin_user_id)

    if user_id == admin_user_id:
        raise CannotDisableSelf()

    if not user.is_active:
        logger.info("user.disabled.already_inactive", user_id=str(user_id), admin_user_id=str(admin_user_id))
        return user.create_detached_copy()

    user.is_active = False
    user.invalidate_sessions()
    user.set_unusable_password()

    uow.password_reset_tokens.invalidate_user_tokens(user_id)
    uow.email_confirmation_tokens.invalidate_user_tokens(user_id)

    # A compromised account is exactly where the enrolled authenticator may be
    # the attacker's, so it goes too - for OAuth users as well, whose dormant
    # TOTP secret would otherwise wake up if the OAuth link were removed later.
    totp_cleared = two_factor_service.clear_2fa_for_lockout(uow, user_id, admin_user_id)

    _warn_about_outstanding_invites(uow, user)

    # The field is "credentials_reset" rather than anything with "password" in
    # the name: censor_pii redacts values under such a key, which would make
    # this line say [REDACTED] instead of what happened.
    logger.warning(
        "user.disabled",
        user_id=str(user_id),
        admin_user_id=str(admin_user_id),
        sessions_invalidated=True,
        credentials_reset=True,
        totp_cleared=totp_cleared,
    )

    return user.create_detached_copy()


def enable_user(uow: AbstractUnitOfWork, user_id: uuid.UUID, admin_user_id: uuid.UUID) -> User:
    """
    Let a previously disabled user back into the system (admin only).

    Deliberately narrow: it sets the active flag and nothing else. In
    particular the session epoch stays where `disable_user` left it, so the
    sessions that were cancelled stay cancelled. The caller is expected to send
    the user the account re-enabled email.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to enable
        admin_user_id: ID of admin performing the action

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If either user is not found
        InsufficientPermissions: If requesting user is not admin

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = _target_of_admin_account_action(uow, user_id, admin_user_id)

    if user.is_active:
        logger.info("user.enabled.already_active", user_id=str(user_id), admin_user_id=str(admin_user_id))
        return user.create_detached_copy()

    user.is_active = True

    logger.warning("user.enabled", user_id=str(user_id), admin_user_id=str(admin_user_id))

    return user.create_detached_copy()


def totp_cleared_by_lockout(uow: AbstractUnitOfWork, user: User) -> bool:
    """Check whether the user's 2FA was cleared by the lockout they are coming out of.

    Used to tell a re-enabled user that they need to enrol again. The 2FA audit
    log is the record of it, so ask that rather than storing the fact twice.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if user.sessions_invalidated_at is None:
        return False

    return any(
        log.action == two_factor_service.ADMIN_DISABLED_ACTION and log.timestamp >= user.sessions_invalidated_at
        for log in uow.two_factor_audit_logs.get_logs_for_user(user.id, limit=10)
    )


def send_account_reenabled_email(
    email_adapter: EmailAdapter,
    template_renderer: TemplateRenderer,
    url_generator: URLGenerator,
    user: User,
    totp_cleared: bool = False,
) -> bool:
    """
    Tell a user their account has been re-enabled, and how to get back in.

    Password users are sent to the forgot password page rather than a reset
    link: their password was made unusable by the lockout, and a token minted
    here would likely expire before they read the email.

    Args:
        email_adapter: Email adapter for sending emails
        template_renderer: Template renderer for rendering email templates
        url_generator: URL generator for creating the links
        user: User whose account has been re-enabled
        totp_cleared: Whether their 2FA was cleared by the lockout

    Returns:
        True if email sent successfully, False otherwise
    """
    if not user.email:
        # An erased user has no address to write to - see docs/personal-data.md
        logger.warning("user.reenabled_email_skipped_no_address", user_id=str(user.id))
        return False

    try:
        context = {
            "user_name": user.display_name if user.first_name or user.last_name else None,
            "email_address": user.email,
            "uses_oauth": not user.has_usable_password() and bool(user.oauth_provider),
            "forgot_password_url": url_generator.generate_url("auth.forgot_password", _external=True),
            "login_url": url_generator.generate_url("auth.login", _external=True),
            "totp_cleared": totp_cleared,
        }

        text_body = template_renderer.render_template("emails/account_reenabled.txt", **context)
        html_body = template_renderer.render_template("emails/account_reenabled.html", **context)

        success = email_adapter.send_email(
            to=[user.email],
            subject="Your OpenDLP Account Has Been Re-enabled",
            text_body=text_body,
            html_body=html_body,
        )

        if success:
            logger.info("user.reenabled_email_sent", user_id=str(user.id))
        else:
            logger.error("user.reenabled_email_failed", user_id=str(user.id))

        return success

    except Exception as e:
        logger.error("user.reenabled_email_failed", user_id=str(user.id), error=str(e))
        return False


def get_user_stats(uow: AbstractUnitOfWork, admin_user_id: uuid.UUID) -> dict[str, int]:
    """
    Get user statistics (admin only).

    Args:
        uow: Unit of Work for database operations
        admin_user_id: ID of admin user requesting stats

    Returns:
        Dictionary with user statistics

    Raises:
        UserNotFoundError: If admin user not found
        InsufficientPermissions: If requesting user is not admin

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    admin_user = uow.users.get(admin_user_id)
    if not admin_user:
        raise UserNotFoundError(f"Admin user {admin_user_id} not found")

    check_global_permission(admin_user, GlobalPermission.MANAGE_USERS)

    all_users = list(uow.users.all())

    # Count password-based users (not OAuth) for 2FA statistics
    password_users = [u for u in all_users if not u.oauth_provider]
    users_with_2fa = [u for u in password_users if u.totp_enabled]

    return {
        "total_users": len(all_users),
        "active_users": len([u for u in all_users if u.is_active]),
        "inactive_users": len([u for u in all_users if not u.is_active]),
        "admin_users": len([u for u in all_users if u.global_role == GlobalRole.ADMIN]),
        "organiser_users": len([u for u in all_users if u.global_role == GlobalRole.ORGANISER]),
        "password_users": len(password_users),
        "users_with_2fa": len(users_with_2fa),
        "regular_users": len([u for u in all_users if u.global_role == GlobalRole.USER]),
    }


def grant_user_assembly_role(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    role: AssemblyRole,
    current_user: User,
) -> tuple[UserAssemblyRole, User]:
    """
    Grant or update a user's role on an assembly.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to grant role to
        assembly_id: ID of assembly
        role: Role to assign
        current_user: User performing the action (must have permission)

    Returns:
        Tuple of (created or updated UserAssemblyRole, detached copy of target User)

    Raises:
        InsufficientPermissions: If current_user lacks permission to grant roles
        CannotRemoveLastAssemblyManager: If a non-admin would leave the assembly
            with no manager by changing its only manager to another role
        UserNotFoundError: If user not found
        AssemblyNotFoundError: If assembly not found

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Check permissions: must be able to manage this assembly's team. Whoever can
    # manage every team may also leave one without a manager, since they can put
    # one back.
    if not holds_everywhere(current_user, ProjectPermission.MANAGE_TEAM):
        # Load the assembly to check if user can manage it
        assembly = uow.assemblies.get(assembly_id)
        if not assembly:
            raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

        check_project_permission(current_user, assembly, ProjectPermission.MANAGE_TEAM)

        # Changing the only manager to another role orphans the assembly just
        # as removing them would, and is refused on the same terms.
        if role != AssemblyRole.ASSEMBLY_MANAGER and _is_last_assembly_manager(uow, user_id, assembly_id):
            raise CannotRemoveLastAssemblyManager()

    # Validate target user exists
    target_user = uow.users.get(user_id)
    if not target_user:
        raise UserNotFoundError(f"User {user_id} not found")

    # Validate assembly exists
    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    # Check if role already exists
    existing_role = next(
        (r for r in target_user.assembly_roles if r.assembly_id == assembly_id),
        None,
    )

    if existing_role:
        # Update existing role
        assert isinstance(existing_role, UserAssemblyRole)
        old_role = existing_role.role
        existing_role.role = role
        assembly_role = existing_role
        if old_role != role:
            uow.record(TeamMemberRoleChanged(assembly_id, user_id=user_id, old_role=old_role, role=role))
    else:
        # Create new role
        assembly_role = UserAssemblyRole(
            user_id=user_id,
            assembly_id=assembly_id,
            role=role,
        )
        uow.user_assembly_roles.add(assembly_role)
        target_user.assembly_roles.append(assembly_role)
        uow.record(TeamMemberAdded(assembly_id, user_id=user_id, role=role))

    return assembly_role, target_user.create_detached_copy()


def holds_assembly_role(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> bool:
    """Whether the user has any role on the assembly. False for a user that does not exist.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    return user is not None and user.get_assembly_role(assembly_id) is not None


def change_user_assembly_role(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    role: AssemblyRole,
    current_user: User,
) -> tuple[UserAssemblyRole, User]:
    """
    Change the role of someone who already has one on an assembly.

    Unlike grant_user_assembly_role this never adds anyone: a user with no
    role on the assembly is reported as not found. No email is sent.

    Raises:
        InsufficientPermissions: If current_user lacks permission to grant roles
        CannotRemoveLastAssemblyManager: If a non-admin would leave the assembly
            with no manager
        NotFoundError: If the user, the assembly, or the user's role is not found

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    target_user = uow.users.get(user_id)
    if not target_user:
        raise UserNotFoundError(f"User {user_id} not found")
    if target_user.get_assembly_role(assembly_id) is None:
        raise NotFoundError(f"User {user_id} has no role on assembly {assembly_id}")
    return grant_user_assembly_role(
        uow=uow, user_id=user_id, assembly_id=assembly_id, role=role, current_user=current_user
    )


def sole_assembly_manager_id(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> uuid.UUID | None:
    """The only assembly-manager of this assembly, or None if there is not exactly one.

    Removing that one person's role is what a non-admin is refused, so the
    members page asks this to hide a button it knows would fail.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    managers = [
        user.id
        for user in uow.users.get_users_for_assembly(assembly_id)
        if user.get_assembly_role(assembly_id) == AssemblyRole.ASSEMBLY_MANAGER
    ]
    return managers[0] if len(managers) == 1 else None


def _is_last_assembly_manager(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> bool:
    """Whether this user is the only assembly-manager the assembly has.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return sole_assembly_manager_id(uow, assembly_id) == user_id


def revoke_user_assembly_role(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    current_user: User,
) -> tuple[UserAssemblyRole, User]:
    """
    Revoke a user's role on an assembly.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to revoke role from
        assembly_id: ID of assembly
        current_user: User performing the action (must have permission)

    Returns:
        Tuple of (revoked UserAssemblyRole, detached copy of target User)

    Raises:
        InsufficientPermissions: If current_user lacks permission to revoke roles
        CannotRemoveLastAssemblyManager: If a non-admin would orphan the assembly
        UserNotFoundError: If user, assembly, or role not found

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    # Check permissions: must be able to manage this assembly's team. Whoever can
    # manage every team may also leave one without a manager, since they can put
    # one back.
    if not holds_everywhere(current_user, ProjectPermission.MANAGE_TEAM):
        # Load the assembly to check if user can manage it
        assembly = uow.assemblies.get(assembly_id)
        if not assembly:
            raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

        check_project_permission(current_user, assembly, ProjectPermission.MANAGE_TEAM)

        if _is_last_assembly_manager(uow, user_id, assembly_id):
            raise CannotRemoveLastAssemblyManager()

    # Validate target user exists
    target_user = uow.users.get(user_id)
    if not target_user:
        raise UserNotFoundError(f"User {user_id} not found")

    # Validate assembly exists
    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    # Find the role to revoke
    existing_role = next(
        (r for r in target_user.assembly_roles if r.assembly_id == assembly_id),
        None,
    )

    if not existing_role:
        raise NotFoundError(f"User {user_id} has no role on assembly {assembly_id}")
    assert isinstance(existing_role, UserAssemblyRole)

    # Remove the role
    target_user.assembly_roles.remove(existing_role)
    uow.user_assembly_roles.remove_role(user_id, assembly_id)
    uow.record(TeamMemberRemoved(assembly_id, user_id=user_id, role=existing_role.role))

    detached_user = target_user.create_detached_copy()
    return existing_role, detached_user


def get_assembly_members(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    current_user: User,
) -> list[tuple[User, UserAssemblyRole]]:
    """
    Get all users with their roles for a given assembly.

    Args:
        uow: Unit of Work for database operations
        assembly_id: Assembly to fetch members for
        current_user: User requesting the data (must be able to view the assembly)

    Returns:
        List of (User, UserAssemblyRole) tuples for every member of the assembly

    Raises:
        AssemblyNotFoundError: If assembly not found
        InsufficientPermissions: If current_user cannot view the assembly

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")

    check_project_permission(current_user, assembly, ProjectPermission.VIEW_PROJECT)

    return uow.user_assembly_roles.get_users_with_roles_for_assembly(assembly_id)


def search_assembly_candidate_users(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    search_term: str,
    current_user: User,
) -> list[User]:
    """
    Search for users who can be added to an assembly (i.e. not already members).

    An admin searches the user table by partial email or name. Anyone else -
    an assembly manager adding a colleague - matches on a full email address
    only, so that a member-adding UI cannot be used to enumerate accounts.
    See docs/personal-data.md.

    Args:
        uow: Unit of Work for database operations
        assembly_id: Assembly to search candidates for
        search_term: Term to match against email and display_name (case-insensitive)
        current_user: User performing the search (must have permission)

    Returns:
        List of matching users who do not already have a role on the assembly.
        Empty list when search_term is blank. At most one user for a non-admin.

    Raises:
        InsufficientPermissions: If current_user lacks permission to manage members
        AssemblyNotFoundError: If the assembly does not exist, for an admin only

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    refused = InsufficientPermissions()

    assembly = uow.assemblies.get(assembly_id)
    if not assembly:
        # "No such assembly" and "not yours" must look the same to anyone who
        # could not have used the assembly either way, or the endpoint answers
        # whether an assembly id exists. An admin may see every assembly, so
        # they get the honest not-found.
        if has_global_permission(current_user, GlobalPermission.SEE_ALL_PROJECTS):
            raise AssemblyNotFoundError(f"Assembly {assembly_id} not found")
        raise refused

    if not has_project_permission(current_user, assembly, ProjectPermission.MANAGE_TEAM):
        raise refused

    if not search_term:
        return []

    if not has_global_permission(current_user, GlobalPermission.MANAGE_USERS):
        match = uow.users.get_by_email_not_in_assembly(assembly_id, search_term)
        return [match.create_detached_copy()] if match else []

    matching = uow.users.search_users_not_in_assembly(assembly_id, search_term)
    return [user.create_detached_copy() for user in matching]


def search_all_users(uow: AbstractUnitOfWork, search_term: str, current_user: User) -> list[User]:
    """
    Search every user by partial email or name, for someone who manages users.

    Partial matching is what makes this an account-enumeration surface for
    anyone else, so it is refused to them. See docs/personal-data.md.

    Args:
        uow: Unit of Work for database operations
        search_term: Term to match against email and display_name (case-insensitive)
        current_user: User performing the search (must have permission)

    Returns:
        List of matching users. Empty list when search_term is blank.

    Raises:
        InsufficientPermissions: If current_user may not manage users

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    check_global_permission(current_user, GlobalPermission.MANAGE_USERS)
    return [user.create_detached_copy() for user in uow.users.search_users(search_term)]


def update_own_profile(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    first_name: str | None = None,
    last_name: str | None = None,
) -> User:
    """
    Update a user's own profile information.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user updating their profile
        first_name: New first name (optional)
        last_name: New last name (optional)

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If user not found

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assert isinstance(user, User)

    # Apply updates
    if first_name is not None:
        user.first_name = first_name
    if last_name is not None:
        user.last_name = last_name

    return user.create_detached_copy()


def change_own_password(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    current_password: str,
    new_password: str,
) -> None:
    """
    Change a user's password (requires current password).

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user changing their password
        current_password: User's current password for verification
        new_password: New password to set

    Raises:
        UserNotFoundError: If user not found
        InvalidCredentials: If current password is incorrect
        PasswordTooWeak: If new password doesn't meet requirements

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assert isinstance(user, User)

    # Verify current password
    if not user.password_hash or not verify_password(current_password, user.password_hash):
        raise InvalidCredentials("Current password is incorrect")

    # Validate new password strength
    temp_user = TempUser(email=user.email, first_name=user.first_name, last_name=user.last_name)
    is_valid, error_msg = validate_password_strength(new_password, temp_user)
    if not is_valid:
        raise PasswordTooWeak(error_msg)

    # Update password
    user.password_hash = hash_password(new_password)


def link_oauth_to_user(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    provider: str,
    oauth_id: str,
    oauth_email: str,
) -> User:
    """
    Link OAuth credentials to existing user account.

    If the user already has a different OAuth provider linked, it will be automatically
    replaced with the new provider (single provider choice model).

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to link OAuth to
        provider: OAuth provider (e.g., 'google', 'microsoft')
        oauth_id: Provider's user ID
        oauth_email: Email from OAuth provider (must match user's email)

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If user not found
        ValueError: If emails don't match or OAuth already linked to another account

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assert isinstance(user, User)

    # Verify email match for security
    if user.email.lower() != oauth_email.lower():
        raise ValueError("OAuth email does not match your account email")

    # Check if OAuth credentials already linked to different account
    existing_oauth_user = uow.users.get_by_oauth_credentials(provider, oauth_id)
    if existing_oauth_user and existing_oauth_user.id != user_id:
        raise ValueError(f"This {provider} account is already linked to another user")

    # Link OAuth credentials
    user.add_oauth_credentials(provider, oauth_id)

    return user.create_detached_copy()


def remove_password_auth(uow: AbstractUnitOfWork, user_id: uuid.UUID) -> User:
    """
    Remove password authentication from user account.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to remove password from

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If user not found
        CannotRemoveLastAuthMethod: If user has no OAuth authentication

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")

    assert isinstance(user, User)
    if not user.oauth_provider:
        raise CannotRemoveLastAuthMethod()

    user.remove_password()

    return user.create_detached_copy()


def remove_oauth_auth(uow: AbstractUnitOfWork, user_id: uuid.UUID) -> User:
    """
    Remove OAuth authentication from user account.

    Args:
        uow: Unit of Work for database operations
        user_id: ID of user to remove OAuth from

    Returns:
        Updated User instance

    Raises:
        UserNotFoundError: If user not found
        CannotRemoveLastAuthMethod: If user has no password authentication

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assert isinstance(user, User)

    # A password made unusable by a lockout is not something they can sign in
    # with, so it does not count as the auth method that survives this.
    if not user.has_usable_password():
        raise CannotRemoveLastAuthMethod()

    user.remove_oauth()

    return user.create_detached_copy()


def send_assembly_role_assigned_email(
    email_adapter: EmailAdapter,
    template_renderer: TemplateRenderer,
    url_generator: URLGenerator,
    user: User,
    assembly: Assembly,
    role: AssemblyRole,
) -> bool:
    """
    Send email notification when user is assigned a role on an assembly.

    Args:
        email_adapter: Email adapter for sending emails
        template_renderer: Template renderer for rendering email templates
        url_generator: URL generator for creating assembly URL
        user: User being assigned the role
        assembly: Assembly the user is being added to
        role: Role being assigned to the user

    Returns:
        True if email sent successfully, False otherwise
    """
    try:
        # Generate assembly URL
        # Using _external=True to get full URL with domain
        assembly_url = url_generator.generate_url(
            "backoffice.view_assembly",
            assembly_id=assembly.id,
            _external=True,
        )

        # Prepare template context. The role is named briefly; what it may do
        # follows in its own paragraph.
        context = {
            "user_name": user.display_name if user.first_name or user.last_name else None,
            "assembly_title": assembly.title,
            "assembly_question": assembly.question or None,
            "assembly_url": assembly_url,
            "role": role.name,
            "role_name": assembly_role_labels[role],
            "role_heading": assembly_role_email_headings[role],
            "role_summary": assembly_role_email_summaries[role],
        }

        # Render email templates
        text_body = template_renderer.render_template("emails/assembly_role_assigned.txt", **context)
        html_body = template_renderer.render_template("emails/assembly_role_assigned.html", **context)

        # Send email
        success = email_adapter.send_email(
            to=[user.email],
            subject=f"Added to project: {assembly.title}",
            text_body=text_body,
            html_body=html_body,
        )

        if success:
            logger.info("Assembly role assigned email sent", user_id=str(user.id), assembly_id=str(assembly.id))
        else:
            logger.error(
                "Failed to send assembly role assigned email", user_id=str(user.id), assembly_id=str(assembly.id)
            )

        return success

    except Exception as e:
        logger.error(
            "Error sending assembly role assigned email",
            user_id=str(user.id),
            assembly_id=str(assembly.id),
            error=str(e),
        )
        return False
