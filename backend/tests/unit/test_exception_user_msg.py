"""ABOUTME: Unit tests for the user_msg() convention on OpenDLP exceptions
ABOUTME: Pins down that only exceptions opting in via CuratedMessage expose their own message"""

import uuid

import pytest

from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.domain.registration_page import RegistrationPageNotReady
from opendlp.domain.value_objects import SelectionRunStatus, SelectionTaskType
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    AssemblyTitleTaken,
    CannotArchiveWhileTaskRunning,
    CannotArchiveWithPublishedPages,
    CannotChangeProjectType,
    CannotCloneGSheetAssembly,
    CannotDisableSelf,
    CannotRemoveLastAssemblyManager,
    CannotRemoveLastAuthMethod,
    ContentBlockInvalidError,
    ContentBlockNotFoundError,
    CuratedMessage,
    DemoPublishNeedsConfirmation,
    DocumentQuotaExceeded,
    EmailNotConfirmed,
    EmailTemplateInvalid,
    EmailTemplateNotFoundError,
    FieldDefinitionConflictError,
    FieldDefinitionNotFoundError,
    GoogleSheetConfigNotFoundError,
    ImageQuotaExceeded,
    InsufficientPermissions,
    InvalidCloneOptions,
    InvalidConfirmationToken,
    InvalidCredentials,
    InvalidInvite,
    InvalidResetToken,
    InvalidSelection,
    InviteNotFoundError,
    NotFoundError,
    OAuthError,
    OAuthStateError,
    OpenDLPError,
    PasswordTooWeak,
    ProjectArchived,
    ProjectIsTemplate,
    RateLimitExceeded,
    RegistrationDocumentNotFoundError,
    RegistrationImageNotFoundError,
    RegistrationPageNotFoundError,
    RespondentNotFoundError,
    SelectionRunRecordNotFoundError,
    ServiceLayerError,
    UserAlreadyExists,
    UserNotFoundError,
)
from opendlp.service_layer.tabular_data import TableProblem, TabularDataError
from opendlp.service_layer.target_csv_import import TargetsCsvError
from opendlp.service_layer.target_service import TargetLinkedError, TargetsNotSaved
from opendlp.service_layer.task_runner import TaskDispatchError
from opendlp.service_layer.writing_guard import SelectionAlreadyRunning

_RUNNING_SELECTION = SelectionRunRecord(
    assembly_id=uuid.uuid4(),
    task_id=uuid.uuid4(),
    task_type=SelectionTaskType.SELECT_FROM_DB,
    status=SelectionRunStatus.RUNNING,
)

CURATED = [
    UserAlreadyExists("someone@example.org"),
    InvalidCredentials(),
    InvalidInvite(code="ABC123", reason="expired"),
    InvalidResetToken(reason="already used"),
    EmailNotConfirmed(),
    InvalidConfirmationToken(reason="expired"),
    RateLimitExceeded(operation="password reset", retry_after_seconds=60),
    ImageQuotaExceeded(limit=5),
    DocumentQuotaExceeded(limit=3),
    EmailTemplateInvalid(["Subject is empty"]),
    OAuthError(provider="google", reason="the token exchange was refused"),
    OAuthStateError(),
    CannotRemoveLastAuthMethod(),
    CannotDisableSelf(),
    CannotRemoveLastAssemblyManager(),
    CannotArchiveWithPublishedPages(["English", "Welsh"]),
    CannotArchiveWhileTaskRunning("Selection"),
    DemoPublishNeedsConfirmation(),
    CannotChangeProjectType("A project with respondents cannot become a template."),
    FieldDefinitionConflictError("A choice field must keep at least one option"),
    ContentBlockInvalidError("Add a heading, some text, or both"),
    SelectionAlreadyRunning(_RUNNING_SELECTION),
    TaskDispatchError(),
    TabularDataError([TableProblem(kind="empty", message="The file is empty or has no header row.")]),
    AssemblyTitleTaken("Climate Assembly"),
    CannotCloneGSheetAssembly(),
    InvalidCloneOptions("Respondents need the registration questions. Clone the questions too."),
    TargetsCsvError("Invalid percentage 'lots' for Region / North"),
]

# str() is written for the logs and names the refused permission; user_msg()
# is a sentence of its own that never does.
OWN_USER_MESSAGE = [
    InsufficientPermissions(ProjectPermission.PUBLISH_REGISTRATION),
    InsufficientPermissions(GlobalPermission.MANAGE_USERS),
    InsufficientPermissions(),
    ProjectArchived(ProjectPermission.EDIT_TARGETS),
    ProjectArchived(),
    ProjectIsTemplate(ProjectPermission.RUN_SELECTION),
]

UNCURATED = [
    ServiceLayerError("uow.commit() failed after 3 retries"),
    PasswordTooWeak("hash comparison against bcrypt round 12 failed"),
    InvalidSelection("CSV must have 'id' column"),
    NotFoundError("Assembly 0f8f-... not found in table assemblies"),
    UserNotFoundError("no row for user_id=0f8f-... in table users"),
    AssemblyNotFoundError("Assembly 0f8f-... not found"),
    InviteNotFoundError("Invite 0f8f-... not found in table user_invites"),
    GoogleSheetConfigNotFoundError("No sheet config for assembly 0f8f-..."),
    RegistrationPageNotFoundError("Registration page 0f8f-... has no HTML source"),
    RegistrationImageNotFoundError("Image 0f8f-... not found in table registration_images"),
    RegistrationDocumentNotFoundError("Document 0f8f-... not found in table registration_documents"),
    EmailTemplateNotFoundError("Template 0f8f-... not found in table email_templates"),
    SelectionRunRecordNotFoundError("Selection run 0f8f-... not found"),
    RespondentNotFoundError("no row for respondent_id=0f8f-... in table respondents"),
    FieldDefinitionNotFoundError("Field 0f8f-... not found in assembly 0f8f-..."),
    ContentBlockNotFoundError("Block 0f8f-... not found in assembly 0f8f-..."),
    # Its own message is a marker, not a sentence. What the user reads is the
    # per-field messages on `.errors`, which the bulk edit form renders itself.
    TargetsNotSaved([]),
    TargetLinkedError([]),
]


def _all_subclasses(cls: type) -> set[type]:
    """Every subclass of ``cls``, however deep in the tree."""
    found = set()
    for subclass in cls.__subclasses__():
        found.add(subclass)
        found |= _all_subclasses(subclass)
    return found


class TestCuratedExceptions:
    """Exceptions that opt in expose their own message, which is written for a reader."""

    @pytest.mark.parametrize("exc", CURATED, ids=lambda e: type(e).__name__)
    def test_user_msg_is_the_exception_message(self, exc: OpenDLPError) -> None:
        assert exc.user_msg() == str(exc)

    @pytest.mark.parametrize("exc", CURATED, ids=lambda e: type(e).__name__)
    def test_opts_in_through_the_mixin(self, exc: OpenDLPError) -> None:
        assert isinstance(exc, CuratedMessage)


class TestExceptionsWithTheirOwnUserMessage:
    """A permission refusal logs the permission, and tells the user only that they were refused."""

    @pytest.mark.parametrize("exc", OWN_USER_MESSAGE, ids=repr)
    def test_user_msg_is_not_the_log_message(self, exc: InsufficientPermissions) -> None:
        assert exc.user_msg() != str(exc)
        assert "Something went wrong" not in exc.user_msg()

    @pytest.mark.parametrize("exc", OWN_USER_MESSAGE, ids=repr)
    def test_user_msg_never_names_the_permission(self, exc: InsufficientPermissions) -> None:
        for permission in [*ProjectPermission, *GlobalPermission]:
            assert permission.value not in exc.user_msg()

    def test_the_log_message_names_the_refused_permission(self) -> None:
        exc = InsufficientPermissions(ProjectPermission.PUBLISH_REGISTRATION)

        assert str(exc) == "Insufficient permissions: publish-registration"
        assert exc.permission is ProjectPermission.PUBLISH_REGISTRATION

    def test_a_plain_refusal_says_so(self) -> None:
        assert InsufficientPermissions().user_msg() == "You don't have permission to do this."

    def test_a_refusal_caused_by_archiving_says_why(self) -> None:
        exc = ProjectArchived(ProjectPermission.EDIT_TARGETS)

        assert exc.user_msg() == "This project is archived, so it can't be changed. Unarchive it first."
        assert str(exc) == "Project archived, permission withheld: edit-targets"

    def test_a_refusal_caused_by_the_project_being_a_template_says_why(self) -> None:
        exc = ProjectIsTemplate(ProjectPermission.RUN_SELECTION)

        assert exc.user_msg().startswith("This project is a template, and templates never hold respondents.")
        assert str(exc) == "Project is a template, permission withheld: run-selection"


class TestUncuratedExceptions:
    """Everything else gets the generic message, whatever its str() happens to hold."""

    @pytest.mark.parametrize("exc", UNCURATED, ids=lambda e: type(e).__name__)
    def test_user_msg_does_not_expose_the_exception_message(self, exc: OpenDLPError) -> None:
        assert exc.user_msg() != str(exc)

    @pytest.mark.parametrize("exc", UNCURATED, ids=lambda e: type(e).__name__)
    def test_user_msg_is_generic(self, exc: OpenDLPError) -> None:
        assert "Something went wrong" in exc.user_msg()

    def test_the_base_class_default_is_generic(self) -> None:
        assert "Something went wrong" in OpenDLPError("psycopg2 could not connect to host db").user_msg()

    def test_internal_detail_does_not_reach_the_user_message(self) -> None:
        exc = NotFoundError("no row for user_id=3f2b in table users on host db-primary")

        assert "db-primary" not in exc.user_msg()
        assert "3f2b" not in exc.user_msg()


class TestEveryExceptionIsClassified:
    """The lists above must name every exception, so each one is a decision someone made.

    Without this, a new user-facing exception that forgets the mixin degrades to the
    generic message and no test notices - the failure the convention is most exposed to.
    """

    def test_no_exception_is_left_unclassified(self) -> None:
        # Only our own classes: a subclass defined inside a test would otherwise show up
        # here, its presence depending on which test modules had been imported.
        ours = {cls for cls in _all_subclasses(OpenDLPError) if cls.__module__.startswith("opendlp")}
        classified = {type(exc) for exc in CURATED + OWN_USER_MESSAGE + UNCURATED}
        unclassified = sorted(cls.__name__ for cls in ours - classified)

        assert not unclassified, (
            f"Not listed in CURATED, OWN_USER_MESSAGE or UNCURATED: {', '.join(unclassified)}. "
            "Decide for each whether its message is written for a user to read - if it is, "
            "mix in CuratedMessage and add it to CURATED; if not, add it to UNCURATED."
        )


class TestTheOptInDoesNotDependOnBaseOrder:
    """CuratedMessage supplies curated_msg(), a name the base does not define.

    That is the whole reason both base orders work. These tests pin the property
    down so a future tidy-up cannot quietly remove it.
    """

    def test_the_base_does_not_define_the_hook(self) -> None:
        assert not hasattr(OpenDLPError, "curated_msg")

    def test_the_mixin_works_listed_first(self) -> None:
        class MixinFirst(CuratedMessage, ServiceLayerError):
            pass

        assert MixinFirst("a message written for a user").user_msg() == "a message written for a user"

    def test_the_mixin_works_listed_last(self) -> None:
        class MixinLast(ServiceLayerError, CuratedMessage):
            pass

        assert MixinLast("a message written for a user").user_msg() == "a message written for a user"


class TestDomainExceptionsFollowingTheSameProtocol:
    """RegistrationPageNotReady cannot use the mixin - the domain must not import the service layer."""

    def test_readiness_problems_are_user_facing(self) -> None:
        exc = RegistrationPageNotReady(["The form HTML is empty", "The page needs a URL slug"])

        assert exc.user_msg() == "The form HTML is empty; The page needs a URL slug"

    def test_implements_user_msg_so_callers_can_duck_type(self) -> None:
        assert hasattr(RegistrationPageNotReady([]), "user_msg")
