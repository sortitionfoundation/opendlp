"""ABOUTME: Shared fixtures for contract tests that run against both fake and SQL repositories.
ABOUTME: Provides a parameterized backend abstraction so each test suite runs with both implementations."""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from opendlp.adapters.sql_repository import (
    SqlAlchemyActivityLogRepository,
    SqlAlchemyAssemblyExportGSheetRepository,
    SqlAlchemyAssemblyGSheetRepository,
    SqlAlchemyAssemblyRepository,
    SqlAlchemyEmailConfirmationTokenRepository,
    SqlAlchemyEmailTemplateRepository,
    SqlAlchemyInvitedAddressRepository,
    SqlAlchemyPasswordResetTokenRepository,
    SqlAlchemyRegistrationContentBlockRepository,
    SqlAlchemyRegistrationDocumentRepository,
    SqlAlchemyRegistrationImageRepository,
    SqlAlchemyRegistrationPageHtmlRepository,
    SqlAlchemyRegistrationPageRepository,
    SqlAlchemyRespondentEmailSendRecordRepository,
    SqlAlchemyRespondentFieldDefinitionRepository,
    SqlAlchemyRespondentFieldMappingEntryRepository,
    SqlAlchemyRespondentRepository,
    SqlAlchemySelectionRunRecordRepository,
    SqlAlchemyTargetCategoryRepository,
    SqlAlchemyTotpVerificationAttemptRepository,
    SqlAlchemyTwoFactorAuditLogRepository,
    SqlAlchemyUserAssemblyRoleRepository,
    SqlAlchemyUserBackupCodeRepository,
    SqlAlchemyUserInviteRepository,
    SqlAlchemyUserRepository,
    SqlAlchemyUserSignupSurveyRepository,
)
from opendlp.domain.assembly import Assembly
from opendlp.domain.email_send_record import EmailSendOutcome, RespondentEmailSendRecord
from opendlp.domain.email_template import EmailTemplate
from opendlp.domain.registration_document import RegistrationDocument
from opendlp.domain.registration_image import RegistrationImage
from opendlp.domain.registration_page import RegistrationPage
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import (
    AssemblyRole,
    AssemblyStatus,
    GlobalRole,
)
from tests.fakes import (
    FakeActivityLogRepository,
    FakeAssemblyExportGSheetRepository,
    FakeAssemblyGSheetRepository,
    FakeEmailConfirmationTokenRepository,
    FakeEmailTemplateRepository,
    FakeInvitedAddressRepository,
    FakePasswordResetTokenRepository,
    FakeRegistrationContentBlockRepository,
    FakeRegistrationDocumentRepository,
    FakeRegistrationImageRepository,
    FakeRegistrationPageHtmlRepository,
    FakeRegistrationPageRepository,
    FakeRespondentEmailSendRecordRepository,
    FakeRespondentFieldDefinitionRepository,
    FakeRespondentFieldMappingEntryRepository,
    FakeRespondentRepository,
    FakeSelectionRunRecordRepository,
    FakeTargetCategoryRepository,
    FakeTotpVerificationAttemptRepository,
    FakeTwoFactorAuditLogRepository,
    FakeUserBackupCodeRepository,
    FakeUserInviteRepository,
    FakeUserSignupSurveyRepository,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

# ---------------------------------------------------------------------------
# Helpers to generate unique domain objects
# ---------------------------------------------------------------------------

_counter = 0


def _next_id() -> str:
    global _counter
    _counter += 1
    return f"{_counter:04d}-{uuid.uuid4().hex[:6]}"


def make_user(
    email: str = "",
    global_role: GlobalRole = GlobalRole.USER,
    first_name: str = "",
    last_name: str = "",
    is_active: bool = True,
    **kwargs: Any,
) -> User:
    """Create a User domain object with sensible defaults."""
    if not email:
        email = f"user-{_next_id()}@example.com"
    return User(
        email=email,
        global_role=global_role,
        first_name=first_name,
        last_name=last_name,
        is_active=is_active,
        password_hash="hash",  # pragma: allowlist secret
        **kwargs,
    )


def make_assembly(
    title: str = "",
    status: AssemblyStatus = AssemblyStatus.ACTIVE,
    **kwargs: Any,
) -> Assembly:
    """Create an Assembly domain object with sensible defaults."""
    if not title:
        title = f"Assembly {_next_id()}"
    return Assembly(
        title=title,
        question="Test question?",
        first_assembly_date=date.today() + timedelta(days=30),
        status=status,
        **kwargs,
    )


def make_registration_page(assembly_id: uuid.UUID | None = None, **kwargs: Any) -> RegistrationPage:
    """Create a RegistrationPage domain object with sensible defaults."""
    if assembly_id is None:
        assembly_id = uuid.uuid4()
    return RegistrationPage(assembly_id=assembly_id, **kwargs)


def make_registration_image(assembly_id: uuid.UUID, sha256: str = "", **kwargs: Any) -> RegistrationImage:
    """Create a RegistrationImage domain object with sensible defaults."""
    if not sha256:
        sha256 = uuid.uuid4().hex + uuid.uuid4().hex[:32]
    defaults: dict[str, Any] = {"byte_size": 8, "width": 10, "height": 10, "data": b"pngbytes"}
    defaults.update(kwargs)
    return RegistrationImage(assembly_id=assembly_id, sha256=sha256, **defaults)


def make_registration_document(assembly_id: uuid.UUID, sha256: str = "", **kwargs: Any) -> RegistrationDocument:
    """Create a RegistrationDocument domain object with sensible defaults."""
    if not sha256:
        sha256 = uuid.uuid4().hex + uuid.uuid4().hex[:32]
    defaults: dict[str, Any] = {"byte_size": 13, "data": b"%PDF-1.7 body"}
    defaults.update(kwargs)
    return RegistrationDocument(assembly_id=assembly_id, sha256=sha256, **defaults)


def make_respondent(assembly_id: uuid.UUID | None = None, **kwargs: Any) -> Respondent:
    """Create a Respondent domain object with sensible defaults."""
    if assembly_id is None:
        assembly_id = uuid.uuid4()
    defaults: dict[str, Any] = {"external_id": _next_id(), "email": "respondent@example.com"}
    defaults.update(kwargs)
    return Respondent(assembly_id=assembly_id, **defaults)


def make_email_template(assembly_id: uuid.UUID | None = None, **kwargs: Any) -> EmailTemplate:
    """Create an EmailTemplate domain object with sensible defaults."""
    if assembly_id is None:
        assembly_id = uuid.uuid4()
    defaults: dict[str, Any] = {"name": "Auto-reply", "subject": "Thanks", "body_html": "<p>Hi</p>"}
    defaults.update(kwargs)
    return EmailTemplate(assembly_id=assembly_id, **defaults)


def make_respondent_email_send_record(respondent_id: uuid.UUID, **kwargs: Any) -> RespondentEmailSendRecord:
    """Create a RespondentEmailSendRecord domain object with sensible defaults."""
    defaults: dict[str, Any] = {
        "to_email": "respondent@example.com",
        "subject": "Thanks",
        "outcome": EmailSendOutcome.SENT,
    }
    defaults.update(kwargs)
    return RespondentEmailSendRecord(respondent_id=respondent_id, **defaults)


# ---------------------------------------------------------------------------
# Backend abstraction
# ---------------------------------------------------------------------------


@dataclass
class ContractBackend:
    """Wraps a repository and a commit callable so tests work with both backends.

    Subclasses override persist() to handle SQL session.add() vs no-op for fakes.
    """

    repo: Any
    commit: Callable[[], None]
    # The FakeStore behind `repo`, for the fake side of a repository that has to
    # consult a sibling repository. The SQL side gets this for free - every
    # repository shares one session - so a fake without it answers
    # cross-repository questions differently, which is the exact class of bug
    # these tests exist to catch.
    store: Any = None
    # The respondents repository beside an invited address repository, whose
    # deletes reach into it: the foreign key in Postgres, by hand in the fake.
    respondents: Any = None

    def persist(self, *items: Any) -> None:
        """Persist domain objects that the repo under test depends on (e.g. Users for FK)."""
        raise NotImplementedError

    def grant_assembly_role(
        self,
        user: User,
        assembly: Assembly,
        role: AssemblyRole = AssemblyRole.ASSEMBLY_MANAGER,
    ) -> None:
        """Record that the user holds a role on the assembly, wherever this backend keeps roles."""
        raise NotImplementedError

    def fresh_get_respondent(self, respondent_id: uuid.UUID) -> Respondent | None:
        """Fetch a respondent from storage without any instance-cache effects."""
        raise NotImplementedError

    def fresh_get_field_definition(self, field_id: uuid.UUID) -> Any:
        """Fetch a field definition from storage without any instance-cache effects."""
        raise NotImplementedError

    def fresh_get_registration_page(self, page_id: uuid.UUID) -> RegistrationPage | None:
        """Fetch a registration page from storage without any instance-cache effects."""
        raise NotImplementedError

    def make_user(self, **kwargs: Any) -> User:
        user = make_user(**kwargs)
        self.persist(user)
        self.commit()
        return user

    def make_assembly(self, **kwargs: Any) -> Assembly:
        assembly = make_assembly(**kwargs)
        self.persist(assembly)
        self.commit()
        return assembly

    def make_registration_page(self, assembly_id: uuid.UUID | None = None, **kwargs: Any) -> RegistrationPage:
        if assembly_id is None:
            assembly_id = self.make_assembly().id
        page = make_registration_page(assembly_id=assembly_id, **kwargs)
        self.persist(page)
        self.commit()
        return page

    def make_registration_image(self, assembly_id: uuid.UUID | None = None, **kwargs: Any) -> RegistrationImage:
        if assembly_id is None:
            assembly_id = self.make_assembly().id
        image = make_registration_image(assembly_id=assembly_id, **kwargs)
        self.repo.add(image)
        self.commit()
        return image

    def make_registration_document(self, assembly_id: uuid.UUID | None = None, **kwargs: Any) -> RegistrationDocument:
        if assembly_id is None:
            assembly_id = self.make_assembly().id
        document = make_registration_document(assembly_id=assembly_id, **kwargs)
        self.repo.add(document)
        self.commit()
        return document

    def make_respondent(self, assembly_id: uuid.UUID | None = None, **kwargs: Any) -> Respondent:
        if assembly_id is None:
            assembly_id = self.make_assembly().id
        respondent = make_respondent(assembly_id=assembly_id, **kwargs)
        self.persist(respondent)
        self.commit()
        return respondent

    def make_email_template(self, assembly_id: uuid.UUID | None = None, **kwargs: Any) -> EmailTemplate:
        if assembly_id is None:
            assembly_id = self.make_assembly().id
        template = make_email_template(assembly_id=assembly_id, **kwargs)
        self.repo.add(template)
        self.commit()
        return template


class FakeContractBackend(ContractBackend):
    """Backend using in-memory fake repositories."""

    def persist(self, *items: Any) -> None:
        # Without a store there are no sibling repositories to reach, and fakes
        # enforce no foreign keys, so there is nothing to do.
        if self.store is None:
            return
        for item in items:
            if isinstance(item, User):
                self.store.users.add(item)
            elif isinstance(item, Assembly):
                self.store.assemblies.add(item)
            elif isinstance(item, RegistrationPage):
                self.store.registration_pages.add(item)

    def grant_assembly_role(
        self,
        user: User,
        assembly: Assembly,
        role: AssemblyRole = AssemblyRole.ASSEMBLY_MANAGER,
    ) -> None:
        user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
        self.commit()

    def fresh_get_respondent(self, respondent_id: uuid.UUID) -> Respondent | None:
        return self.repo.get(respondent_id)  # type: ignore[no-any-return]

    def fresh_get_field_definition(self, field_id: uuid.UUID) -> Any:
        return self.repo.get(field_id)

    def fresh_get_registration_page(self, page_id: uuid.UUID) -> RegistrationPage | None:
        return self.repo.get(page_id)  # type: ignore[no-any-return]


class SqlContractBackend(ContractBackend):
    """Backend using real SqlAlchemy repositories with a Postgres session."""

    def __init__(self, repo: Any, session: Session, session_factory: Any = None) -> None:
        self._session = session
        self._session_factory = session_factory
        super().__init__(repo=repo, commit=session.commit)

    def persist(self, *items: Any) -> None:
        for item in items:
            self._session.add(item)
        self._session.flush()

    def grant_assembly_role(
        self,
        user: User,
        assembly: Assembly,
        role: AssemblyRole = AssemblyRole.ASSEMBLY_MANAGER,
    ) -> None:
        self.persist(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
        self.commit()

    def fresh_get_respondent(self, respondent_id: uuid.UUID) -> Respondent | None:
        assert self._session_factory is not None, "session_factory required for fresh reads"
        with self._session_factory() as fresh_session:
            return SqlAlchemyRespondentRepository(fresh_session).get(respondent_id)

    def fresh_get_field_definition(self, field_id: uuid.UUID) -> Any:
        assert self._session_factory is not None, "session_factory required for fresh reads"
        with self._session_factory() as fresh_session:
            return SqlAlchemyRespondentFieldDefinitionRepository(fresh_session).get(field_id)

    def fresh_get_registration_page(self, page_id: uuid.UUID) -> RegistrationPage | None:
        """Detach everything first so the page is rebuilt from its database row.

        expire_all() is not enough: it refreshes mapped columns but leaves
        unmapped Python attributes in place, so a field that was never mapped
        would appear to round-trip.
        """
        self._session.expunge_all()
        return SqlAlchemyRegistrationPageRepository(self._session).get(page_id)


# ---------------------------------------------------------------------------
# Parameterized fixtures for each repository
# ---------------------------------------------------------------------------


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def password_reset_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakePasswordResetTokenRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyPasswordResetTokenRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def email_confirmation_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeEmailConfirmationTokenRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyEmailConfirmationTokenRepository(postgres_session), session=postgres_session
    )


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def user_backup_code_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeUserBackupCodeRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyUserBackupCodeRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def user_signup_survey_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeUserSignupSurveyRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyUserSignupSurveyRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def two_factor_audit_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeTwoFactorAuditLogRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyTwoFactorAuditLogRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def totp_attempt_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeTotpVerificationAttemptRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyTotpVerificationAttemptRepository(postgres_session), session=postgres_session
    )


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def user_invite_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeUserInviteRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyUserInviteRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def user_assembly_role_backend(uow, request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=uow.user_assembly_roles, commit=lambda: None, store=uow.store)
    return SqlContractBackend(repo=SqlAlchemyUserAssemblyRoleRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def user_repo_backend(uow, request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=uow.users, commit=lambda: None, store=uow.store)
    return SqlContractBackend(repo=SqlAlchemyUserRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def assembly_repo_backend(uow, request, postgres_session) -> ContractBackend:
    """The fake side comes from the shared store, because the assembly repository
    reads users to answer get_assemblies_for_user - exactly as the SQL one does."""
    if request.param == "fake":
        return FakeContractBackend(repo=uow.assemblies, commit=lambda: None, store=uow.store)
    return SqlContractBackend(repo=SqlAlchemyAssemblyRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def selection_run_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeSelectionRunRecordRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemySelectionRunRecordRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def target_category_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeTargetCategoryRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyTargetCategoryRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def respondent_backend(request, postgres_session, postgres_session_factory) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRespondentRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyRespondentRepository(postgres_session),
        session=postgres_session,
        session_factory=postgres_session_factory,
    )


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def assembly_gsheet_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeAssemblyGSheetRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyAssemblyGSheetRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def assembly_export_gsheet_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeAssemblyExportGSheetRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyAssemblyExportGSheetRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def respondent_field_definition_backend(request, postgres_session, postgres_session_factory) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRespondentFieldDefinitionRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyRespondentFieldDefinitionRepository(postgres_session),
        session=postgres_session,
        session_factory=postgres_session_factory,
    )


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def registration_content_block_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRegistrationContentBlockRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyRegistrationContentBlockRepository(postgres_session), session=postgres_session
    )


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def activity_log_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeActivityLogRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyActivityLogRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def invited_address_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        respondents = FakeRespondentRepository()
        return FakeContractBackend(
            repo=FakeInvitedAddressRepository(respondents=respondents), commit=lambda: None, respondents=respondents
        )
    backend = SqlContractBackend(repo=SqlAlchemyInvitedAddressRepository(postgres_session), session=postgres_session)
    backend.respondents = SqlAlchemyRespondentRepository(postgres_session)
    return backend


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def respondent_field_mapping_entry_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRespondentFieldMappingEntryRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyRespondentFieldMappingEntryRepository(postgres_session),
        session=postgres_session,
    )


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def registration_page_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRegistrationPageRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyRegistrationPageRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def registration_page_html_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRegistrationPageHtmlRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyRegistrationPageHtmlRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def registration_image_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRegistrationImageRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyRegistrationImageRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def registration_document_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRegistrationDocumentRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyRegistrationDocumentRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def email_template_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeEmailTemplateRepository(), commit=lambda: None)
    return SqlContractBackend(repo=SqlAlchemyEmailTemplateRepository(postgres_session), session=postgres_session)


@pytest.fixture(params=["fake", "sql"], ids=["fake", "sql"])
def respondent_email_send_record_backend(request, postgres_session) -> ContractBackend:
    if request.param == "fake":
        return FakeContractBackend(repo=FakeRespondentEmailSendRecordRepository(), commit=lambda: None)
    return SqlContractBackend(
        repo=SqlAlchemyRespondentEmailSendRecordRepository(postgres_session), session=postgres_session
    )
