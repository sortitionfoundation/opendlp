"""ABOUTME: Unit of Work pattern implementation for transaction management
ABOUTME: Coordinates repository operations within database transactions"""

import abc
import annotationlib
from typing import TYPE_CHECKING, Any, Self

from sqlalchemy import text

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
from opendlp.service_layer.unit_of_work_events import UnitOfWorkEvents

if TYPE_CHECKING:
    import uuid
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from types import TracebackType

    from sqlalchemy.orm import Session, sessionmaker

    from opendlp.domain.activity_log import Actor
    from opendlp.domain.events import Event
    from opendlp.service_layer.repositories import (
        ActivityLogRepository,
        AssemblyExportGSheetRepository,
        AssemblyGSheetRepository,
        AssemblyRepository,
        EmailConfirmationTokenRepository,
        EmailTemplateRepository,
        InvitedAddressRepository,
        PasswordResetTokenRepository,
        RegistrationContentBlockRepository,
        RegistrationDocumentRepository,
        RegistrationImageRepository,
        RegistrationPageHtmlRepository,
        RegistrationPageRepository,
        RespondentEmailSendRecordRepository,
        RespondentFieldDefinitionRepository,
        RespondentFieldMappingEntryRepository,
        RespondentRepository,
        SelectionRunRecordRepository,
        TargetCategoryRepository,
        TotpVerificationAttemptRepository,
        TwoFactorAuditLogRepository,
        UserAssemblyRoleRepository,
        UserBackupCodeRepository,
        UserInviteRepository,
        UserRepository,
        UserSignupSurveyRepository,
    )
    from opendlp.service_layer.unit_of_work_events import EventHandlers


class AbstractUnitOfWork(abc.ABC):
    """Abstract Unit of Work interface.

    As well as the repositories it carries the events of the work in progress.
    A service calls ``record(event)`` to say that something happened; the
    handlers registered for that event run there and then, in the same
    transaction. A handler that needs something done outside the database
    registers it with ``after_commit``. Implementations hand both to a
    ``UnitOfWorkEvents``. See docs/architecture.md.
    """

    users: UserRepository
    assemblies: AssemblyRepository
    assembly_gsheets: AssemblyGSheetRepository
    assembly_export_gsheets: AssemblyExportGSheetRepository
    user_invites: UserInviteRepository
    user_signup_surveys: UserSignupSurveyRepository
    user_assembly_roles: UserAssemblyRoleRepository
    selection_run_records: SelectionRunRecordRepository
    password_reset_tokens: PasswordResetTokenRepository
    email_confirmation_tokens: EmailConfirmationTokenRepository
    user_backup_codes: UserBackupCodeRepository
    two_factor_audit_logs: TwoFactorAuditLogRepository
    totp_attempts: TotpVerificationAttemptRepository
    target_categories: TargetCategoryRepository
    respondents: RespondentRepository
    respondent_field_definitions: RespondentFieldDefinitionRepository
    respondent_field_mapping_entries: RespondentFieldMappingEntryRepository
    invited_addresses: InvitedAddressRepository
    registration_content_blocks: RegistrationContentBlockRepository
    registration_pages: RegistrationPageRepository
    registration_page_html_sources: RegistrationPageHtmlRepository
    registration_images: RegistrationImageRepository
    registration_documents: RegistrationDocumentRepository
    email_templates: EmailTemplateRepository
    respondent_email_send_records: RespondentEmailSendRecordRepository
    activity_log: ActivityLogRepository

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()

    @property
    @abc.abstractmethod
    def events(self) -> list[Event]:
        """Everything recorded since the context was opened, whether or not it went on to commit."""
        raise NotImplementedError

    @property
    @abc.abstractmethod
    def actor(self) -> Actor | None:
        """Who is behind this work, or None until the entrypoint has said."""
        raise NotImplementedError

    @abc.abstractmethod
    def act_as(self, actor: Actor) -> None:
        """Say who is behind this work, for the activity log.

        The entrypoint's job, as opening the context is.
        ``bootstrap.get_flask_uow()`` does it for whoever is signed in; a public
        form, a Celery task or a CLI command calls this. It lasts until it is
        called again.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def acting_as(self, actor: Actor) -> AbstractContextManager[None]:
        """Put the work inside a block down to a different actor, then go back to this one."""
        raise NotImplementedError

    @abc.abstractmethod
    def record(self, event: Event) -> None:
        """Note that something happened, and run its handlers now.

        The handlers run synchronously with this UnitOfWork, so they are part
        of the caller's transaction: what they write commits or rolls back with
        the change that caused the event, and an exception from one propagates
        to the caller like any other failure in the service.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def after_commit(self, callback: Callable[[], object]) -> None:
        """Run callback once the work in progress has committed.

        For side effects outside the database that must only happen if the
        change is durable: queueing a Celery task, setting a Redis key. The
        callback is dropped if the work rolls back or the commit fails. A
        callback that raises is logged and never fails the caller.

        A callback must not touch the database. By the time it runs the
        transaction it would have belonged to is over; work that needs the
        database belongs in the task the callback queues.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def commit(self) -> None:
        """Commit the current transaction, then run the after-commit callbacks."""
        raise NotImplementedError

    @abc.abstractmethod
    def commit_and_reset(self) -> None:
        """Commit the work so far, then keep using the same UnitOfWork.

        Lets a single ``with uow:`` block contain more than one logical unit of
        work without opening a second context: the first unit is made durable,
        then work continues against the same UnitOfWork. Replaces the older
        pattern of opening ``uow``/``uow2``/``uow3`` in one request.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def rollback(self) -> None:
        """Rollback the current transaction."""
        raise NotImplementedError

    @abc.abstractmethod
    def flush(self) -> None:
        """Send pending changes to the database without committing.

        Needed where one row must exist before another refers to it and no
        relationship() tells the session which comes first - a foreign key held
        as a plain UUID column gives it no ordering to work from.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def expire_all(self) -> None:
        """Drop cached attributes on all loaded objects.

        The next attribute access on any previously-loaded instance will
        re-fetch from the database. Use this when polling for changes made
        by another process (e.g. a Celery worker updating a run record).
        """
        raise NotImplementedError

    @abc.abstractmethod
    def lock_assembly_for_write(self, assembly_id: uuid.UUID) -> None:
        """Hold an exclusive lock on the assembly until this unit of work commits or rolls back.

        Serialises the "is another task writing to this assembly?" check with
        the insert that follows it, so two concurrent requests cannot both
        pass the check. It blocks until any other holder of the same lock
        commits.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def lock_invited_addresses(self, assembly_id: uuid.UUID, *, shared: bool = False) -> None:
        """Hold a lock on the project's invited addresses until this unit of work commits or rolls back.

        Whatever replaces or deletes the addresses, or rechecks everyone
        against them, takes it exclusively. Whatever checks one respondent
        against them takes it `shared`: many can hold it at once, and they
        wait only while the addresses are being changed.
        """
        raise NotImplementedError


class UnitOfWorkError(Exception):
    """Exception raised when Unit of Work operations fail."""


class ClosedRepository:
    """Stand-in bound to a UnitOfWork's repository names outside its block.

    Repositories hold their own session reference, so guarding the ``session``
    property alone would still let ``uow.users.get(...)`` run on a closed
    session. Any attribute access here raises instead.
    """

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        raise UnitOfWorkError(f"uow.{self._name} is only available inside `with uow: ...`")


class SqlAlchemyUnitOfWork(AbstractUnitOfWork):
    """SQLAlchemy implementation of Unit of Work pattern.

    The session exists only for the duration of the ``with`` block. Outside it
    both ``session`` and the repositories raise: a closed SQLAlchemy session is
    still usable and silently autobegins a new transaction, so work done through
    a leaked UnitOfWork would belong to a transaction nobody commits while its
    connection sits ``idle in transaction`` holding locks.
    """

    def __init__(self, session_factory: sessionmaker, event_handlers: EventHandlers | None = None) -> None:
        """
        Args:
            event_handlers: the handlers to call for each recorded event. Left
                as None, the application's registry in
                ``service_layer/handlers.py`` is used.
        """
        self.session_factory = session_factory
        self._events = UnitOfWorkEvents(event_handlers)
        self._session: Session | None = None
        self._close_repositories()

    def _close_repositories(self) -> None:
        # Only the names are wanted. The repository types are imported under
        # TYPE_CHECKING, so evaluating the annotations would raise NameError;
        # the STRING format never evaluates them.
        repository_names = annotationlib.get_annotations(AbstractUnitOfWork, format=annotationlib.Format.STRING)
        for name in repository_names:
            setattr(self, name, ClosedRepository(name))

    @property
    def session(self) -> Session:
        if self._session is None:
            raise UnitOfWorkError("uow.session is only available inside `with uow: ...`")
        return self._session

    def __enter__(self) -> Self:
        self._session = self.session_factory()
        self._events.start()

        # Initialize repositories with the session
        self.users = SqlAlchemyUserRepository(self.session)
        self.assemblies = SqlAlchemyAssemblyRepository(self.session)
        self.assembly_gsheets = SqlAlchemyAssemblyGSheetRepository(self.session)
        self.assembly_export_gsheets = SqlAlchemyAssemblyExportGSheetRepository(self.session)
        self.user_invites = SqlAlchemyUserInviteRepository(self.session)
        self.user_signup_surveys = SqlAlchemyUserSignupSurveyRepository(self.session)
        self.user_assembly_roles = SqlAlchemyUserAssemblyRoleRepository(self.session)
        self.selection_run_records = SqlAlchemySelectionRunRecordRepository(self.session)
        self.password_reset_tokens = SqlAlchemyPasswordResetTokenRepository(self.session)
        self.email_confirmation_tokens = SqlAlchemyEmailConfirmationTokenRepository(self.session)
        self.user_backup_codes = SqlAlchemyUserBackupCodeRepository(self.session)
        self.two_factor_audit_logs = SqlAlchemyTwoFactorAuditLogRepository(self.session)
        self.totp_attempts = SqlAlchemyTotpVerificationAttemptRepository(self.session)
        self.target_categories = SqlAlchemyTargetCategoryRepository(self.session)
        self.respondents = SqlAlchemyRespondentRepository(self.session)
        self.respondent_field_definitions = SqlAlchemyRespondentFieldDefinitionRepository(self.session)
        self.respondent_field_mapping_entries = SqlAlchemyRespondentFieldMappingEntryRepository(self.session)
        self.invited_addresses = SqlAlchemyInvitedAddressRepository(self.session)
        self.registration_content_blocks = SqlAlchemyRegistrationContentBlockRepository(self.session)
        self.registration_pages = SqlAlchemyRegistrationPageRepository(self.session)
        self.registration_page_html_sources = SqlAlchemyRegistrationPageHtmlRepository(self.session)
        self.registration_images = SqlAlchemyRegistrationImageRepository(self.session)
        self.registration_documents = SqlAlchemyRegistrationDocumentRepository(self.session)
        self.email_templates = SqlAlchemyEmailTemplateRepository(self.session)
        self.respondent_email_send_records = SqlAlchemyRespondentEmailSendRecordRepository(self.session)
        self.activity_log = SqlAlchemyActivityLogRepository(self.session)

        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        session = self.session
        try:
            if exc_type is not None:
                self.rollback()
            else:
                self.commit()
        finally:
            # try/finally so a failing commit still releases the connection, and
            # clearing _session so the closed session can never be resurrected.
            session.close()
            self._session = None
            self._close_repositories()
            # Whatever is still pending belongs to a commit that failed.
            self._events.discard_callbacks()

    @property
    def events(self) -> list[Event]:
        return self._events.events

    @property
    def actor(self) -> Actor | None:
        return self._events.actor

    def act_as(self, actor: Actor) -> None:
        self._events.actor = actor

    def acting_as(self, actor: Actor) -> AbstractContextManager[None]:
        return self._events.acting_as(actor)

    def record(self, event: Event) -> None:
        self._events.record(event, self)

    def after_commit(self, callback: Callable[[], object]) -> None:
        self._events.after_commit(callback)

    def commit(self) -> None:
        """Commit the current transaction, then run the after-commit callbacks."""
        self.session.commit()
        self._after_commit()

    def commit_and_reset(self) -> None:
        """Commit the work so far, then keep using the same session.

        The session remains usable after ``commit()`` because the session
        factory is built with ``expire_on_commit=False``, so subsequent work in
        the same ``with`` block runs against the same session and repositories.
        """
        self.session.commit()
        self._after_commit()

    def _after_commit(self) -> None:
        """Run the after-commit callbacks and insist that they left the session alone.

        A callback that writes through the session would have its work thrown
        away when the block exits, or swept into whatever the caller commits
        next after a mid-block commit. Either is a bug, so it is refused here,
        where the first test to exercise the callback will find it.
        """
        if not self._events.run_callbacks():
            return
        session = self.session
        if session.new or session.dirty or session.deleted:
            raise UnitOfWorkError(
                "An after-commit callback changed the database session. Callbacks must not "
                "touch the database; do the work in a task the callback queues."
            )

    def rollback(self) -> None:
        """Rollback the current transaction and drop its after-commit callbacks."""
        self.session.rollback()
        self._events.discard_callbacks()

    def flush(self) -> None:
        """
        Flush pending changes to the database without committing.
        This allows new objects to get an ID that can be referenced by other objects.
        """
        self.session.flush()

    def expire_all(self) -> None:
        """Expire all instances in the session's identity map.

        Required because the session factory uses ``expire_on_commit=False``,
        so cached instances would otherwise hide writes made by other
        processes (notably Celery workers updating SelectionRunRecord rows).
        """
        self.session.expire_all()

    def lock_assembly_for_write(self, assembly_id: uuid.UUID) -> None:
        """Take a Postgres transaction-scoped advisory lock keyed on the assembly id.

        Released automatically at commit or rollback, so no cleanup is needed
        and nothing is left behind if the process dies.

        hashtext folds the UUID to 32 bits, so two assemblies can share a key.
        A collision only makes their writing tasks wait for each other; it
        can never let two tasks on one assembly through.
        """
        self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": str(assembly_id)})

    def lock_invited_addresses(self, assembly_id: uuid.UUID, *, shared: bool = False) -> None:
        """Take a Postgres transaction-scoped advisory lock keyed on the assembly's invited addresses.

        A different key from `lock_assembly_for_write`, so neither waits for
        the other. Two projects sharing a key only wait for each other.
        """
        function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
        self.session.execute(text(f"SELECT {function}(hashtext(:key))"), {"key": f"invited-addresses:{assembly_id}"})
