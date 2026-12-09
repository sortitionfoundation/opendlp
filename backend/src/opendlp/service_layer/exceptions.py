"""ABOUTME: Custom exceptions for service layer operations
ABOUTME: Defines business logic exceptions with proper error messages and codes"""

from typing import Protocol, runtime_checkable

# Re-exported so service-layer callers import it from the usual exceptions module.
from opendlp.domain.registration_page import RegistrationPageNotReady
from opendlp.domain.validators import SlugError
from opendlp.translations import gettext as _
from opendlp.translations import ngettext

__all__ = [
    "AssemblyNotFoundError",
    "CannotArchiveWhileTaskRunning",
    "CannotArchiveWithPublishedPages",
    "CannotPublishWhileArchived",
    "CannotRemoveLastAssemblyManager",
    "CannotRemoveLastAuthMethod",
    "CuratedMessage",
    "DocumentQuotaExceeded",
    "EmailNotConfirmed",
    "EmailTemplateInvalid",
    "EmailTemplateNotFoundError",
    "FieldDefinitionConflictError",
    "FieldDefinitionNotFoundError",
    "GoogleSheetConfigNotFoundError",
    "HasCuratedMessage",
    "ImageQuotaExceeded",
    "InsufficientPermissions",
    "InvalidConfirmationToken",
    "InvalidCredentials",
    "InvalidInvite",
    "InvalidResetToken",
    "InvalidSelection",
    "InviteNotFoundError",
    "NotFoundError",
    "OAuthError",
    "OAuthStateError",
    "OpenDLPError",
    "PasswordTooWeak",
    "ProjectArchived",
    "RateLimitExceeded",
    "RegistrationDocumentNotFoundError",
    "RegistrationImageNotFoundError",
    "RegistrationPageNotFoundError",
    "RegistrationPageNotReady",
    "RespondentNotFoundError",
    "SelectionRunRecordNotFoundError",
    "ServiceLayerError",
    "SlugError",
    "UserAlreadyExists",
    "UserNotFoundError",
]


@runtime_checkable
class HasCuratedMessage(Protocol):
    """Structural type for exceptions that supply their own user-facing message.

    ``curated_msg`` is deliberately a name :class:`OpenDLPError` does not itself
    define, which is what makes the opt-in independent of base-class order. The
    method exists in one place only, so there is no resolution for
    ``class X(ServiceLayerError, CuratedMessage)`` to lose.

    Do not give ``OpenDLPError`` a ``curated_msg()`` of its own. That reinstates
    the name collision, and then whether a class gets its curated message back
    depends on which way round its bases happen to be written.
    """

    def curated_msg(self) -> str: ...


class OpenDLPError(Exception):
    """Base exception for all our custom errors."""

    def user_msg(self) -> str:
        """The message that may be shown to a user or returned in a JSON response.

        Deliberately generic rather than ``str(self)``. An exception message may
        carry internal detail, so the default assumes it does; subclasses whose
        message is written for a user opt in via :class:`CuratedMessage`. A class
        that forgets says too little, which is a much better failure than leaking
        internals - and better than raising, which would turn a handled error
        into a 500 with no feedback at all.

        Do not change the fallback to return ``str(self)``: that would silently
        make every exception in the tree claim to be safe to show, which is the
        problem this method exists to solve.
        """
        if isinstance(self, HasCuratedMessage):
            return self.curated_msg()
        return _("Something went wrong. Please try again.")


class CuratedMessage:
    """Mixin for exceptions whose ``str()`` is a curated, user-facing message.

    Mix in only where the message is built for a user to read - translated, and
    free of internal detail. It is what makes "is this safe to show?" answerable
    by looking at the class rather than by reading every call site.

    Supplies the :class:`HasCuratedMessage` hook rather than overriding
    ``user_msg()``, so it works whichever order the bases are written in.
    """

    def curated_msg(self) -> str:
        return str(self)


class ServiceLayerError(OpenDLPError):
    """Base exception for all service layer errors."""


class PasswordTooWeak(ServiceLayerError):
    """Exception if the password is too weak."""


class UserAlreadyExists(CuratedMessage, ServiceLayerError):
    """Raised when attempting to create a user that already exists."""

    def __init__(self, email: str = "") -> None:
        message = _("User with email '%(email)s' already exists", email=email) if email else _("User already exists")
        super().__init__(message)
        self.email = email


class InvalidCredentials(CuratedMessage, ServiceLayerError):
    """Raised when authentication fails due to invalid credentials."""

    def __init__(self, message: str = "") -> None:
        if not message:
            message = _("Invalid email or password")
        super().__init__(message)


class InvalidInvite(CuratedMessage, ServiceLayerError):
    """Raised when an invite code is invalid, expired, or already used."""

    def __init__(self, code: str = "", reason: str = "") -> None:
        if code and reason:
            message = _("Invalid invite code '%(code)s': %(reason)s", code=code, reason=reason)
        elif code:
            message = _("Invalid invite code '%(code)s'", code=code)
        elif reason:
            message = _("Invalid invite code: %(reason)s", reason=reason)
        else:
            message = _("Invalid invite code")
        super().__init__(message)
        self.code = code
        self.reason = reason


class InsufficientPermissions(CuratedMessage, ServiceLayerError):
    """Raised when a user lacks permissions for an operation."""

    def __init__(self, action: str = "", required_role: str = "", message: str = "") -> None:
        # A subclass with a message of its own (ProjectArchived) passes it whole.
        if message:
            pass
        elif action and required_role:
            message = _(
                "Insufficient permissions for action: %(action)s (requires role: %(required_role)s)",
                action=action,
                required_role=required_role,
            )
        elif action:
            message = _("Insufficient permissions for action: %(action)s", action=action)
        elif required_role:
            message = _("Insufficient permissions (requires role: %(required_role)s)", required_role=required_role)
        else:
            message = _("Insufficient permissions")
        super().__init__(message)
        self.action = action
        self.required_role = required_role


class ProjectArchived(InsufficientPermissions):
    """Raised when someone who could otherwise change a project tries to while it is archived.

    An archived project withholds the permissions in WITHHELD_WHILE_ARCHIVED
    from everyone, so this is a permission refusal: code that catches
    InsufficientPermissions treats it as one. Its message says why, and what
    to do about it.
    """

    def __init__(self) -> None:
        # The parent's generic message is built from an action and a role; this
        # refusal has a message of its own.
        super().__init__(message=_("This project is archived, so it can't be changed. Unarchive it first."))


class InvalidResetToken(CuratedMessage, ServiceLayerError):
    """Raised when a password reset token is invalid, expired, or already used."""

    def __init__(self, reason: str = "") -> None:
        if reason:
            message = _("Invalid password reset token: %(reason)s", reason=reason)
        else:
            message = _("Invalid password reset token")
        super().__init__(message)
        self.reason = reason


class EmailNotConfirmed(CuratedMessage, ServiceLayerError):
    """Raised when user tries to login without confirming email."""

    def __init__(self) -> None:
        super().__init__(_("Please confirm your email address before logging in."))


class InvalidConfirmationToken(CuratedMessage, ServiceLayerError):
    """Raised when email confirmation token is invalid, expired, or already used."""

    def __init__(self, reason: str = "") -> None:
        if reason:
            message = _("Invalid or expired confirmation link: %(reason)s", reason=reason)
        else:
            message = _("Invalid or expired confirmation link")
        super().__init__(message)
        self.reason = reason


class RateLimitExceeded(CuratedMessage, ServiceLayerError):
    """Raised when a user has exceeded rate limits for an operation."""

    def __init__(self, operation: str = "", retry_after_seconds: int = 0) -> None:
        if operation and retry_after_seconds:
            message = _(
                "Rate limit exceeded for %(operation)s. Please try again in %(seconds)s seconds",
                operation=operation,
                seconds=retry_after_seconds,
            )
        elif operation:
            message = _("Rate limit exceeded for %(operation)s", operation=operation)
        else:
            message = _("Rate limit exceeded. Please try again later")
        super().__init__(message)
        self.operation = operation
        self.retry_after_seconds = retry_after_seconds


class AssemblyTitleTaken(CuratedMessage, ServiceLayerError):
    """Raised when a project title matches an unarchived project the user can see."""

    def __init__(self, title: str = "") -> None:
        if title:
            message = _("You already have a project called %(title)s", title=title)
        else:
            message = _("You already have a project with that title")
        super().__init__(message)
        self.title = title


class InvalidSelection(ServiceLayerError):
    """Error for when we can't do selection because something is invalid"""


class NotFoundError(ServiceLayerError):
    """General error to indicate something cannot be found in a repository"""


class UserNotFoundError(NotFoundError):
    """A user could not be found in the database"""


class AssemblyNotFoundError(NotFoundError):
    """An assembly could not be found in the database"""


class InviteNotFoundError(NotFoundError):
    """A user invite could not be found in the database"""


class GoogleSheetConfigNotFoundError(NotFoundError):
    """A Google Sheets configuration could not be found in the database"""


class RegistrationPageNotFoundError(NotFoundError):
    """A registration page could not be found in the database"""


class RegistrationImageNotFoundError(NotFoundError):
    """A registration image could not be found in the database"""


class RegistrationDocumentNotFoundError(NotFoundError):
    """A registration document could not be found in the database"""


class EmailTemplateNotFoundError(NotFoundError):
    """An email template could not be found in the database"""


class EmailTemplateInvalid(CuratedMessage, ServiceLayerError):
    """Raised when an email template fails validation, carrying the problem list."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems))


class ImageQuotaExceeded(CuratedMessage, ServiceLayerError):
    """Raised when a registration page already has the maximum number of images."""

    def __init__(self, limit: int) -> None:
        super().__init__(_("This registration page already has the maximum of %(limit)s images", limit=limit))


class DocumentQuotaExceeded(CuratedMessage, ServiceLayerError):
    """Raised when a registration page already has the maximum number of documents."""

    def __init__(self, limit: int) -> None:
        super().__init__(_("This registration page already has the maximum of %(limit)s documents", limit=limit))


class SelectionRunRecordNotFoundError(NotFoundError):
    """A selection run record could not be found in the database"""


class RespondentNotFoundError(NotFoundError):
    """A respondent could not be found in the database"""


class OAuthError(CuratedMessage, ServiceLayerError):
    """Raised when OAuth authentication fails."""

    def __init__(self, provider: str = "", reason: str = "") -> None:
        if provider and reason:
            message = _("OAuth authentication failed for %(provider)s: %(reason)s", provider=provider, reason=reason)
        elif provider:
            message = _("OAuth authentication failed for %(provider)s", provider=provider)
        elif reason:
            message = _("OAuth authentication failed: %(reason)s", reason=reason)
        else:
            message = _("OAuth authentication failed")
        super().__init__(message)
        self.provider = provider
        self.reason = reason


class OAuthStateError(OAuthError):
    """Raised when OAuth state validation fails (CSRF protection)."""

    def __init__(self) -> None:
        super().__init__(reason=_("Invalid OAuth state parameter"))


class CannotRemoveLastAuthMethod(CuratedMessage, ServiceLayerError):
    """Raised when attempting to remove the last authentication method."""

    def __init__(self) -> None:
        super().__init__(_("Cannot remove last authentication method. Add another method first."))


class CannotDisableSelf(CuratedMessage, ServiceLayerError):
    """Raised when an admin attempts to disable their own account."""

    def __init__(self) -> None:
        super().__init__(_("You cannot disable your own account"))


class CannotRemoveLastAssemblyManager(CuratedMessage, ServiceLayerError):
    """Raised when removing a role would leave an assembly with no manager.

    Only non-admins are stopped. An assembly with no manager can be reached by
    nobody but an admin, and an organiser cannot see the admin UI to ask for it
    back - so for them this is a one-way door. An admin doing the same thing can
    undo it, so they are allowed to.
    """

    def __init__(self) -> None:
        super().__init__(
            _("A project must keep at least one Project Manager. Add another one before removing this one.")
        )


class CannotArchiveWithPublishedPages(CuratedMessage, ServiceLayerError):
    """Raised when archiving a project while any of its registration pages is published.

    A published page is still taking registrations, so it is closed first:
    from the registration pages list, or by archiving with ``force``, which the
    Archive dialog asks for with a checkbox. Without it, archiving does not
    close a page on the organiser's behalf. ``page_names`` holds the published
    pages' names, which the message lists.
    """

    def __init__(self, page_names: list[str]) -> None:
        self.page_names = page_names
        super().__init__(
            ngettext(
                "The registration page %(names)s is published. Close it before archiving this project.",
                "The registration pages %(names)s are published. Close them before archiving this project.",
                len(page_names),
                names=", ".join(f"'{name}'" for name in page_names),
            )
        )


class CannotArchiveWhileTaskRunning(CuratedMessage, ServiceLayerError):
    """Raised when archiving a project while a task that writes to it is unfinished.

    A selection, replacement or tab clean-up still pending or running would go
    on changing a project that is meant to be frozen, so it finishes, or is
    cancelled, first. ``task_label`` names the task, as the message does.
    """

    def __init__(self, task_label: str) -> None:
        self.task_label = task_label
        super().__init__(
            _("%(task)s is still running on this project. Wait for it to finish before archiving.", task=task_label)
        )


class TemplateTakesNoRespondents(CuratedMessage, InvalidSelection):
    """Raised when something would bring respondents into a template project.

    A template is a starting point for live projects and never holds
    respondents, by any route: no imports, no adding them by hand, no
    selections, no published registration page, and no test submissions on its
    test pages. A live project cloned from it takes them instead.
    """

    def __init__(self) -> None:
        super().__init__(
            _(
                "This project is a template, and templates never hold respondents. Clone it into a live project "
                "to import respondents, run selections or publish its registration pages."
            )
        )


class DemoPublishNeedsConfirmation(CuratedMessage, ServiceLayerError):
    """Raised when a demo or training project's registration page would go live unconfirmed.

    A published page takes registrations from anyone who has its address, so
    before a demo or training project's page goes live the person publishing it
    confirms that it will not collect real personal data.
    """

    def __init__(self) -> None:
        super().__init__(
            _(
                "This is a demo or training project. Confirm that its registration page will not collect real "
                "personal data before putting it live."
            )
        )


class CannotChangeProjectType(CuratedMessage, ServiceLayerError):
    """Raised when the rules refuse a change of project type. The message says which rule."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)


class CannotPublishWhileArchived(CuratedMessage, ServiceLayerError):
    """Raised when publishing or reopening a registration page of an archived project.

    Archiving closes a project's published pages, so publishing one again would
    take registrations for a project nobody sees in the project lists. The
    project is unarchived first.
    """

    def __init__(self) -> None:
        super().__init__(_("This project is archived. Unarchive it to publish or reopen its registration pages."))


class FieldDefinitionNotFoundError(NotFoundError):
    """Raised when a RespondentFieldDefinition cannot be found."""


class ContentBlockNotFoundError(NotFoundError):
    """Raised when a heading/text block on the registration questions list cannot be found."""


class ContentBlockInvalidError(CuratedMessage, ServiceLayerError):
    """Raised when a heading/text block would have nothing in it. The message is for the organiser."""


class FieldDefinitionConflictError(CuratedMessage, ServiceLayerError):
    """Raised when adding a field that already exists, or attempting a disallowed edit.

    Every message is written for the organiser editing the schema, so the
    blueprint shows it as-is.
    """


class CannotCloneGSheetAssembly(CuratedMessage, ServiceLayerError):
    """Raised when asked to clone a project whose data lives in a Google Sheet."""

    def __init__(self) -> None:
        super().__init__(_("A project that uses a Google Sheet cannot be cloned"))


class InvalidCloneOptions(CuratedMessage, ServiceLayerError):
    """Raised when the parts asked for in a clone do not fit together. The message is for the person cloning."""
