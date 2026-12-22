"""ABOUTME: Abstract repository interfaces for domain objects
ABOUTME: Defines repository contracts to abstract database operations from business logic"""

import abc
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from opendlp.domain.address_check import AddressCheckState
from opendlp.domain.value_objects import AssemblyStatus, GSheetExportKind, RespondentStatus, SelectionTaskType

if TYPE_CHECKING:
    import uuid
    from collections.abc import Collection, Iterable
    from datetime import datetime

    from opendlp.domain.activity_log import ActivityLogEntry, ActorKind
    from opendlp.domain.address_check import InvitedAddress
    from opendlp.domain.assembly import Assembly, AssemblyGSheet, RunSummary, SelectionRunRecord
    from opendlp.domain.assembly_export_gsheet import AssemblyExportGSheet
    from opendlp.domain.email_confirmation import EmailConfirmationToken
    from opendlp.domain.email_send_record import RespondentEmailSendRecord
    from opendlp.domain.email_template import EmailTemplate
    from opendlp.domain.password_reset import PasswordResetToken
    from opendlp.domain.registration_content_block import RegistrationContentBlock
    from opendlp.domain.registration_document import RegistrationDocument
    from opendlp.domain.registration_image import RegistrationImage
    from opendlp.domain.registration_page import RegistrationPage, RegistrationPageHtml, RegistrationPageStatus
    from opendlp.domain.respondent_field_schema import RespondentFieldDefinition, RespondentFieldMappingEntry
    from opendlp.domain.respondents import Respondent
    from opendlp.domain.targets import TargetCategory
    from opendlp.domain.totp_attempts import TotpVerificationAttempt
    from opendlp.domain.two_factor_audit import TwoFactorAuditLog
    from opendlp.domain.user_backup_codes import UserBackupCode
    from opendlp.domain.user_invites import UserInvite
    from opendlp.domain.user_signup_surveys import UserSignupSurvey
    from opendlp.domain.users import User, UserAssemblyRole


class AbstractRepository(abc.ABC):
    """Base repository interface providing common operations."""

    @abc.abstractmethod
    def add(self, item: Any) -> None:
        """Add an item to the repository."""
        raise NotImplementedError

    @abc.abstractmethod
    def get(self, item_id: uuid.UUID) -> Any | None:
        """Get an item by its ID."""
        raise NotImplementedError

    @abc.abstractmethod
    def all(self) -> Iterable[Any]:
        """Get all items in the repository."""
        raise NotImplementedError


class UserRepository(AbstractRepository):
    """Repository interface for User domain objects."""

    @abc.abstractmethod
    def filter(self, role: str | None = None, active: bool | None = None) -> Iterable[User]:
        """List users filtered by criteria."""
        raise NotImplementedError

    @abc.abstractmethod
    def filter_paginated(
        self,
        role: str | None = None,
        active: bool | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[User], int]:
        """List users filtered by criteria with pagination.

        Args:
            role: Filter by global role
            active: Filter by active status
            search: Search term for email, first_name, last_name (case-insensitive)
            limit: Maximum number of results to return
            offset: Number of results to skip

        Returns:
            Tuple of (users list, total count)
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_email(self, email: str) -> User | None:
        """Get a user by their email address."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_users_for_assembly(self, assembly_id: uuid.UUID) -> Iterable[User]:
        """Get all users who have roles in the given assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_users_not_in_assembly(self, assembly_id: uuid.UUID) -> Iterable[User]:
        """Get all users who do NOT have any role in the given assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_email_not_in_assembly(self, assembly_id: uuid.UUID, email: str) -> User | None:
        """Find the user with exactly this email, if they have no role in the assembly.

        Deliberately separate from search_users_not_in_assembly rather than a
        flag on it: the two access levels are two different queries, and nobody
        has to reason about a flag's default. Exact matching is what keeps the
        member-adding UI from being an account-enumeration surface for
        non-admins - see docs/personal-data.md.

        Args:
            assembly_id: The assembly to exclude users from
            email: A full email address, matched case-insensitively

        Returns:
            The matching user, or None
        """
        raise NotImplementedError

    @abc.abstractmethod
    def search_users_not_in_assembly(self, assembly_id: uuid.UUID, search_term: str) -> Iterable[User]:
        """Search users not in assembly by email (prioritized) and display_name.

        Args:
            assembly_id: The assembly to exclude users from
            search_term: The search term to match against email and display_name (case-insensitive)

        Returns:
            List of matching users who do NOT have any role in the assembly, ordered by relevance
        """
        raise NotImplementedError

    @abc.abstractmethod
    def search_users(self, search_term: str) -> Iterable[User]:
        """Search every user by email (prioritized) and display_name.

        Matches and orders as search_users_not_in_assembly does, without leaving anyone out.

        Args:
            search_term: The search term to match against email and display_name (case-insensitive)

        Returns:
            List of matching users, ordered by relevance; empty for a blank search term
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_oauth_credentials(self, provider: str, oauth_id: str) -> User | None:
        """Get a user by their OAuth provider and ID."""
        raise NotImplementedError


class AssemblySort(Enum):
    """What a page of the all-projects listing is ordered by."""

    CREATED = "created"
    UPDATED = "updated"
    TITLE = "title"


@dataclass(frozen=True)
class AssemblyListQuery:
    """Which assemblies a page of the all-projects listing holds, and in what order.

    status: only assemblies with this status; None for every status.
    registration_published: True for those with at least one published
        registration page, False for those with none, None for either.
    member_user_id: only those the user with this id holds a role on. None for
        no such filter; an id that names nobody matches nothing.
    sort, descending: the order. Ties are broken by id, so paging is stable.
    """

    status: AssemblyStatus | None = AssemblyStatus.ACTIVE
    registration_published: bool | None = None
    member_user_id: uuid.UUID | None = None
    sort: AssemblySort = AssemblySort.CREATED
    descending: bool = True


class AssemblyRepository(AbstractRepository):
    """Repository interface for Assembly domain objects."""

    @abc.abstractmethod
    def get_active_assemblies(self) -> Iterable[Assembly]:
        """Get all assemblies that are currently active."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_assemblies_for_user(
        self, user_id: uuid.UUID, status: AssemblyStatus = AssemblyStatus.ACTIVE
    ) -> Iterable[Assembly]:
        """Get the assemblies with this status the user holds a role on, newest first.

        A role lookup, not a permission check. Whether someone is entitled to
        see more than this is decided by `service_layer.permissions`.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_assemblies_by_status(self, status: AssemblyStatus) -> Iterable[Assembly]:
        """Get assemblies by their status, newest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def search_by_title(self, search_term: str) -> Iterable[Assembly]:
        """Search assemblies by title (case-insensitive partial match)."""
        raise NotImplementedError

    @abc.abstractmethod
    def list_filtered(
        self, member_user_id: uuid.UUID | None = None, include_archived: bool = False
    ) -> Iterable[Assembly]:
        """Assemblies, newest first: only those `member_user_id` holds a role on, if given,
        and only active ones unless `include_archived`.

        A role lookup, not a permission check, like `get_assemblies_for_user`.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def list_page(self, query: AssemblyListQuery, limit: int, offset: int) -> tuple[list[Assembly], int]:
        """One page of the assemblies matching `query`, and how many match in all.

        A listing, not a permission check: the caller decides who may see it.
        """
        raise NotImplementedError


class UserInviteRepository(AbstractRepository):
    """Repository interface for UserInvite domain objects."""

    @abc.abstractmethod
    def get_by_code(self, code: str) -> UserInvite | None:
        """Get an invite by its code."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_valid_invites(self) -> Iterable[UserInvite]:
        """Get all invites that are valid (not expired and not used)."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_invites_created_by(self, user_id: uuid.UUID) -> Iterable[UserInvite]:
        """Get all invites created by a specific user."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_expired_invites(self) -> Iterable[UserInvite]:
        """Get all invites that have expired."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_used_invites(self) -> Iterable[UserInvite]:
        """Get all invites that have been used."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: UserInvite) -> None:
        """Delete an invite from the repository."""
        raise NotImplementedError


class UserSignupSurveyRepository(AbstractRepository):
    """Repository interface for UserSignupSurvey domain objects."""

    @abc.abstractmethod
    def get_by_user_id(self, user_id: uuid.UUID) -> UserSignupSurvey | None:
        """Get the signup survey for a user, or None if they have none."""
        raise NotImplementedError


class UserAssemblyRoleRepository(AbstractRepository):
    """Repository interface for UserAssemblyRole domain objects."""

    @abc.abstractmethod
    def get_by_user_and_assembly(self, user_id: uuid.UUID, assembly_id: uuid.UUID) -> UserAssemblyRole | None:
        """Get a user's role for a specific assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_roles_for_user(self, user_id: uuid.UUID) -> Iterable[UserAssemblyRole]:
        """Get all assembly roles for a user."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_roles_for_assembly(self, assembly_id: uuid.UUID) -> Iterable[UserAssemblyRole]:
        """Get all user roles for an assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_users_with_roles_for_assembly(self, assembly_id: uuid.UUID) -> list[tuple[User, UserAssemblyRole]]:
        """Get all users with their roles for a specific assembly.

        Returns a list of tuples containing (User, UserAssemblyRole) for all users with roles in the assembly.
        This should be implemented with a single SQL join query for efficiency.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def remove_role(self, user_id: uuid.UUID, assembly_id: uuid.UUID) -> bool:
        """Remove a user's role from an assembly. Returns True if role was found and removed."""
        raise NotImplementedError


class AssemblyGSheetRepository(AbstractRepository):
    """Repository interface for AssemblyGSheet domain objects."""

    @abc.abstractmethod
    def get_by_assembly_id(self, assembly_id: uuid.UUID) -> AssemblyGSheet | None:
        """Get an AssemblyGSheet by its assembly ID."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: AssemblyGSheet) -> None:
        """Delete an AssemblyGSheet from the repository."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_assembly_ids(self, assembly_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, AssemblyGSheet]:
        """The Google Sheets config of each of these assemblies that has one, in one query."""
        raise NotImplementedError


class AssemblyExportGSheetRepository(AbstractRepository):
    """Repository interface for AssemblyExportGSheet domain objects."""

    @abc.abstractmethod
    def get_by_assembly_and_kind(
        self,
        assembly_id: uuid.UUID,
        export_kind: GSheetExportKind,
    ) -> AssemblyExportGSheet | None:
        """Get the saved export sheet for one assembly and export kind."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: AssemblyExportGSheet) -> None:
        """Delete an AssemblyExportGSheet from the repository."""
        raise NotImplementedError


class SelectionRunRecordRepository(AbstractRepository):
    """Repository interface for SelectionRunRecord domain objects."""

    @abc.abstractmethod
    def get_by_task_id(self, task_id: uuid.UUID) -> SelectionRunRecord | None:
        """Get a SelectionRunRecord by its task ID."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_for_update(self, task_id: uuid.UUID) -> SelectionRunRecord | None:
        """Get a SelectionRunRecord as it is now committed, locked until the transaction ends.

        Use it before writing a run's final state. A concurrent writer waits on
        the lock, so a check such as ``record.has_finished`` stays true until
        the commit.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def append_log(self, task_id: uuid.UUID, *messages: str) -> None:
        """Add messages to the end of a run's log, without reading the record first.

        Two writers appending at once both keep their messages. Never append to
        ``record.log_messages`` directly: written back, that list overwrites
        whatever was appended since it was read.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def set_progress(self, task_id: uuid.UUID, progress: dict[str, Any]) -> None:
        """Set a run's progress, if it is still running; otherwise do nothing."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_assembly_id(self, assembly_id: uuid.UUID) -> Iterable[SelectionRunRecord]:
        """Get all SelectionRunRecords for a specific assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_latest_for_assembly(
        self,
        assembly_id: uuid.UUID,
        task_type: SelectionTaskType | None = None,
    ) -> SelectionRunRecord | None:
        """Get the most recent SelectionRunRecord for an assembly, optionally filtered by task_type."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_recent_for_assembly(
        self,
        assembly_id: uuid.UUID,
        task_type: SelectionTaskType = SelectionTaskType.SELECT_GSHEET,
        limit: int = 3,
    ) -> list[SelectionRunRecord]:
        """Get up to ``limit`` most recent records of a task type for an assembly, newest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def prune_by_status(self, assembly_id: uuid.UUID, keep_successful: int = 500, keep_failed: int = 40) -> int:
        """Prune records for an assembly, keeping the newest ``keep_successful`` completed and
        ``keep_failed`` failed/cancelled runs. In-flight (pending/running) records are always
        kept. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_running_tasks(self) -> Iterable[SelectionRunRecord]:
        """Get all currently running selection tasks."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_all_unfinished(self) -> list[SelectionRunRecord]:
        """Get all SelectionRunRecords that are PENDING or RUNNING."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_unfinished_for_assembly(
        self, assembly_id: uuid.UUID, task_types: Collection[SelectionTaskType] | None = None
    ) -> list[SelectionRunRecord]:
        """Get the PENDING or RUNNING records for an assembly, oldest first.

        With ``task_types``, only records of those task types are returned.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_assembly_id_paginated(
        self, assembly_id: uuid.UUID, page: int = 1, per_page: int = 50, since: datetime | None = None
    ) -> tuple[list[tuple[SelectionRunRecord, User | None]], int]:
        """Get paginated SelectionRunRecords for an assembly with user information.

        With ``since``, only records created at or after that moment are counted and returned.

        Returns: (list of (SelectionRunRecord, User or None), total_count)
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_history_summaries(self, assembly_id: uuid.UUID) -> list[RunSummary]:
        """Get a summary of every SelectionRunRecord for an assembly, oldest first."""
        raise NotImplementedError


class PasswordResetTokenRepository(AbstractRepository):
    """Repository interface for PasswordResetToken domain objects."""

    @abc.abstractmethod
    def get_by_token(self, token: str) -> PasswordResetToken | None:
        """Get a password reset token by its token string."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_active_tokens_for_user(self, user_id: uuid.UUID) -> Iterable[PasswordResetToken]:
        """Get all active (not expired and not used) tokens for a user."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_recent_requests(self, user_id: uuid.UUID, since: datetime) -> int:
        """Count password reset requests for a user since a given datetime."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_old_tokens(self, before: datetime) -> int:
        """Delete tokens created before a given datetime. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def invalidate_user_tokens(self, user_id: uuid.UUID) -> int:
        """Mark all active tokens for a user as used. Returns count invalidated."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: PasswordResetToken) -> None:
        """Delete a token from the repository."""
        raise NotImplementedError


class EmailConfirmationTokenRepository(AbstractRepository):
    """Repository interface for EmailConfirmationToken domain objects."""

    @abc.abstractmethod
    def get_by_token(self, token: str) -> EmailConfirmationToken | None:
        """Get an email confirmation token by its token string."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_recent_requests(self, user_id: uuid.UUID, since: datetime) -> int:
        """Count email confirmation requests for a user since a given datetime."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_old_tokens(self, before: datetime) -> int:
        """Delete tokens created before a given datetime. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def invalidate_user_tokens(self, user_id: uuid.UUID) -> int:
        """Mark all active tokens for a user as used. Returns count invalidated."""
        raise NotImplementedError


class UserBackupCodeRepository(AbstractRepository):
    """Repository interface for UserBackupCode domain objects."""

    @abc.abstractmethod
    def get_codes_for_user(self, user_id: uuid.UUID) -> Iterable[UserBackupCode]:
        """Get all backup codes for a user."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_unused_codes_for_user(self, user_id: uuid.UUID) -> Iterable[UserBackupCode]:
        """Get all unused backup codes for a user."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_codes_for_user(self, user_id: uuid.UUID) -> int:
        """Delete all backup codes for a user. Returns count deleted."""
        raise NotImplementedError


class TwoFactorAuditLogRepository(AbstractRepository):
    """Repository interface for TwoFactorAuditLog domain objects."""

    @abc.abstractmethod
    def get_logs_for_user(self, user_id: uuid.UUID, limit: int = 100) -> Iterable[TwoFactorAuditLog]:
        """Get audit logs for a user, most recent first."""
        raise NotImplementedError


@dataclass(frozen=True)
class ActivityCursor:
    """Where a page of the activity log ended: its last entry's place in the order."""

    occurred_at: datetime
    seq: int


@dataclass(frozen=True)
class LastActivity:
    """When a project last had some activity, and the actor behind it."""

    occurred_at: datetime
    actor_kind: str
    actor_user_id: uuid.UUID | None


class ActivityLogRepository(AbstractRepository):
    """Repository interface for ActivityLogEntry domain objects."""

    @abc.abstractmethod
    def list_for_assembly(
        self,
        assembly_id: uuid.UUID,
        *,
        include_personal_data: bool,
        types: Collection[str] = (),
        subject_id: uuid.UUID | None = None,
        actor_user_id: uuid.UUID | None = None,
        before: ActivityCursor | None = None,
        limit: int = 50,
    ) -> list[ActivityLogEntry]:
        """A project's entries, the latest to happen first. ``before`` carries on from an earlier page."""
        raise NotImplementedError

    @abc.abstractmethod
    def exists(
        self,
        assembly_id: uuid.UUID,
        activity_type: str,
        *,
        include_personal_data: bool,
        subject_id: uuid.UUID | None = None,
    ) -> bool:
        """Whether this has ever happened to the project, or to the subject given."""
        raise NotImplementedError

    @abc.abstractmethod
    def last_activity(
        self, assembly_ids: Collection[uuid.UUID], actor_kinds: Collection[ActorKind]
    ) -> dict[uuid.UUID, LastActivity]:
        """The latest activity by these kinds of actor in each project. A project with none is left out."""
        raise NotImplementedError


class TotpVerificationAttemptRepository(AbstractRepository):
    """Repository interface for TotpVerificationAttempt domain objects."""

    @abc.abstractmethod
    def get_attempts_since(self, user_id: uuid.UUID, since: datetime) -> Iterable[TotpVerificationAttempt]:
        """Get all verification attempts for a user since a given datetime."""
        raise NotImplementedError


class TargetCategoryRepository(AbstractRepository):
    """Repository interface for TargetCategory domain objects."""

    @abc.abstractmethod
    def get_by_assembly_id(self, assembly_id: uuid.UUID) -> list[TargetCategory]:
        """Get all target categories for an assembly, ordered by sort_order."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: TargetCategory) -> None:
        """Delete a target category from the repository."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        """Delete all target categories for an assembly. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        """Count target categories for an assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_ids(self, assembly_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Count target categories for each of these assemblies in one query. One with none is left out."""
        raise NotImplementedError


class RespondentRepository(AbstractRepository):
    """Repository interface for Respondent domain objects."""

    @abc.abstractmethod
    def get_by_assembly_id(
        self,
        assembly_id: uuid.UUID,
        status: RespondentStatus | None = None,
        eligible_only: bool = False,
        include_deleted: bool = False,
        address_check: AddressCheckState | None = None,
    ) -> list[Respondent]:
        """Get respondents for an assembly, optionally filtered.

        DELETED respondents are excluded unless include_deleted=True or
        status=RespondentStatus.DELETED is passed explicitly. With
        ``address_check``, only those whose address check has that value.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_registration_page(self, assembly_id: uuid.UUID) -> dict[uuid.UUID, int]:
        """Count respondents per registration page for an assembly, in one query."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_registration_page_and_status(
        self, assembly_id: uuid.UUID
    ) -> dict[uuid.UUID | None, dict[RespondentStatus, int]]:
        """Count an assembly's respondents by registration page, then by status, in one query.

        Respondents who came from anywhere other than a registration page sit under
        the ``None`` key. Every status is included, DELETED among them, and only
        statuses actually present appear.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_assembly_id_statuses(
        self,
        assembly_id: uuid.UUID,
        statuses: list[RespondentStatus] | None = None,
        selection_run_id: uuid.UUID | None = None,
    ) -> list[Respondent]:
        """Get respondents for an assembly ordered by created_at ascending.

        With ``statuses=None`` returns every non-DELETED respondent; with a list
        returns respondents whose selection_status is in that list. A
        ``selection_run_id`` narrows that to the respondents the run selected.
        Used by the export, which needs a stable oldest-first order across filters.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_assembly_id_paginated(
        self,
        assembly_id: uuid.UUID,
        page: int = 1,
        per_page: int = 50,
        status: RespondentStatus | None = None,
        eligible_only: bool = False,
        include_deleted: bool = False,
        selection_run_id: uuid.UUID | None = None,
        address_check: AddressCheckState | None = None,
    ) -> tuple[list[Respondent], int]:
        """Get paginated respondents for an assembly. Returns (respondents, total_count).

        A ``selection_run_id`` keeps only the respondents that run selected.
        An ``address_check`` keeps only those whose address check value is that one.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_address_check(
        self, assembly_id: uuid.UUID, status: RespondentStatus | None = None
    ) -> dict[AddressCheckState, int]:
        """Count an assembly's respondents by their address check value.

        The value is the decision if there is one, otherwise the calculated
        value. With no ``status``, everyone but DELETED is counted. Only values
        actually present appear.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_for_update(self, respondent_id: uuid.UUID) -> Respondent | None:
        """The respondent as stored now, held so that nobody else can change them until this unit of work ends.

        For a change that reads a respondent and writes back what it read, such
        as adding a comment: two people doing so at once then take turns.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_waiting_for_address_check(
        self, assembly_id: uuid.UUID, *, limit: int | None = None, offset: int = 0
    ) -> list[Respondent]:
        """The respondents whose address a person has still to look at, in review order.

        Those in POOL or TEST_SUBMISSION whose address check value is CHECK or
        not checked, ordered by the reason and then oldest first. `limit` and
        `offset` give one page of them.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def count_waiting_for_address_check(self, assembly_id: uuid.UUID) -> int:
        """How many respondents `get_waiting_for_address_check` would give with no limit."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_matched_address(self, assembly_id: uuid.UUID, invited_address_id: uuid.UUID) -> list[Respondent]:
        """The respondents matched to one invited address, DELETED left out, oldest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_external_id(self, assembly_id: uuid.UUID, external_id: str) -> Respondent | None:
        """Get a respondent by assembly and external ID."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_external_ids(self, assembly_id: uuid.UUID, external_ids: list[str]) -> list[Respondent]:
        """Get an assembly's respondents with any of the given external IDs, in one query.

        DELETED respondents are included. The result is ordered by external ID;
        IDs with no respondent are simply absent.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_id(self, assembly_id: uuid.UUID, include_deleted: bool = False) -> int:
        """Count all respondents for an assembly. DELETED excluded unless include_deleted=True."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_ids(self, assembly_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        """Count respondents for each of these assemblies in one query, as count_by_assembly_id does
        (DELETED excluded). One with none is left out."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_available_for_selection(self, assembly_id: uuid.UUID, *, address_check: bool) -> int:
        """Count respondents available for selection.

        ``address_check`` says whether the project's address check applies: if
        so, only respondents whose address check is OK are available.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_status(self, assembly_id: uuid.UUID) -> dict[RespondentStatus, int]:
        """Count an assembly's respondents grouped by selection status.

        Every status is included, DELETED among them. Only statuses actually
        present appear, so callers wanting a complete breakdown fill the zeros.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_selection_run(self, assembly_id: uuid.UUID) -> dict[uuid.UUID, int]:
        """Count an assembly's respondents by the selection run that selected them, in one query.

        Respondents with no selection run are left out. Only runs that hold
        someone appear.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: Respondent) -> None:
        """Delete a respondent."""
        raise NotImplementedError

    @abc.abstractmethod
    def bulk_add(self, items: list[Respondent]) -> None:
        """Add multiple respondents in bulk."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        """Delete all respondents for an assembly. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def bulk_mark_as_selected(
        self,
        assembly_id: uuid.UUID,
        external_ids: list[str],
        selection_run_id: uuid.UUID,
        author_id: uuid.UUID,
    ) -> None:
        """Mark multiple respondents as selected and append a SELECT comment to each."""
        raise NotImplementedError

    @abc.abstractmethod
    def reset_all_to_pool(self, assembly_id: uuid.UUID, author_id: uuid.UUID, selection_run_id: uuid.UUID) -> int:
        """Reset all non-deleted respondents for an assembly back to POOL status.

        Each respondent not already in the pool gets a RESET comment carrying
        `selection_run_id`. Returns the number whose status changed.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def remove_attribute(self, assembly_id: uuid.UUID, key: str) -> int:
        """Remove one attribute from every non-deleted respondent of an assembly.

        Every other attribute keeps its place. Returns the number of respondents changed.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def rename_attribute(self, assembly_id: uuid.UUID, old_key: str, new_key: str) -> int:
        """Re-key one attribute on every non-deleted respondent of an assembly that has it.

        The renamed attribute keeps its place, and replaces any attribute already
        under ``new_key``. Returns the number of respondents changed.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_attribute_columns(self, assembly_id: uuid.UUID) -> list[str]:
        """Get sorted list of attribute column names from a sample respondent for an assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_attribute_value_counts(self, assembly_id: uuid.UUID, attribute_name: str) -> dict[str, int]:
        """Get counts of each distinct value for a given attribute across respondents in an assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_attribute_value_counts_by_status(
        self,
        assembly_id: uuid.UUID,
        attribute_name: str,
    ) -> dict[str, dict[RespondentStatus, int]]:
        """Counts of each distinct value of one attribute, broken down by selection status.

        DELETED respondents are excluded: their details are blanked, so they
        belong in no distribution. Only statuses actually present appear.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_attribute_value_available_counts(
        self, assembly_id: uuid.UUID, attribute_name: str, *, address_check: bool
    ) -> dict[str, int]:
        """Counts of each distinct value among the respondents available to select.

        Available means POOL, with neither ``eligible`` nor ``can_attend``
        explicitly False - the same set the selection algorithm is given. With
        ``address_check``, the project's address check applies and only
        respondents whose address check is OK are available.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_selected_attribute_value_counts(self, assembly_id: uuid.UUID, attribute_name: str) -> dict[str, int]:
        """Get counts of each distinct value for a given attribute across selected/confirmed respondents."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_attribute_distinct_counts(self, assembly_id: uuid.UUID, attribute_names: list[str]) -> dict[str, int]:
        """How many distinct values each of the given attributes has, in one pass.

        The per-attribute call answers the same question one column at a time,
        which is a table scan per column on a page that asks about all of them.
        """
        raise NotImplementedError


class RespondentFieldDefinitionRepository(AbstractRepository):
    """Repository interface for RespondentFieldDefinition domain objects."""

    @abc.abstractmethod
    def add(self, item: RespondentFieldDefinition) -> None:
        """Add a field definition."""
        raise NotImplementedError

    @abc.abstractmethod
    def bulk_add(self, items: list[RespondentFieldDefinition]) -> None:
        """Add multiple field definitions in bulk."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_assembly_and_key(self, assembly_id: uuid.UUID, field_key: str) -> RespondentFieldDefinition | None:
        """Get a field definition by its assembly and field_key."""
        raise NotImplementedError

    @abc.abstractmethod
    def list_by_assembly(self, assembly_id: uuid.UUID) -> list[RespondentFieldDefinition]:
        """Return all field definitions for an assembly in list order: by sort_order, derived fields last."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        """Count field definitions for an assembly."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: RespondentFieldDefinition) -> None:
        """Delete a field definition."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        """Delete all field definitions for an assembly. Returns count deleted."""
        raise NotImplementedError


class RegistrationContentBlockRepository(AbstractRepository):
    """Repository interface for the headings and text placed among the registration questions."""

    @abc.abstractmethod
    def list_by_assembly(self, assembly_id: uuid.UUID) -> list[RegistrationContentBlock]:
        """Return all blocks for an assembly, ordered by sort_order."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: RegistrationContentBlock) -> None:
        """Delete a block."""
        raise NotImplementedError


class RespondentFieldMappingEntryRepository(AbstractRepository):
    """Repository interface for RespondentFieldMappingEntry domain objects.

    Holds the large-mapping lookup rows for derived fields. Tables can run to
    hundreds of thousands of rows, so the interface is built around bulk
    operations and batch lookups rather than row-by-row editing.
    """

    @abc.abstractmethod
    def add(self, item: RespondentFieldMappingEntry) -> None:
        """Add a mapping entry."""
        raise NotImplementedError

    @abc.abstractmethod
    def bulk_add(self, items: list[RespondentFieldMappingEntry]) -> None:
        """Add many mapping entries in one go."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_many(self, field_id: uuid.UUID, lookup_keys: list[str]) -> list[RespondentFieldMappingEntry]:
        """Return the entries for a field whose lookup_key is in the given list.

        This is the batch lookup the import path uses: one query for a whole
        batch of source values, never one query per respondent.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def list_for_field(self, field_id: uuid.UUID, limit: int | None = None) -> list[RespondentFieldMappingEntry]:
        """Return entries for a field ordered by lookup_key, optionally capped at ``limit``."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_for_field(self, field_id: uuid.UUID) -> int:
        """Count the entries for a field."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_all_for_field(self, field_id: uuid.UUID) -> int:
        """Delete all entries for a field. Returns count deleted."""
        raise NotImplementedError


class InvitedAddressRepository(AbstractRepository):
    """Repository interface for InvitedAddress domain objects.

    A project's list runs to tens of thousands of rows, so the interface is
    built around bulk operations and lookups by postcode key.
    """

    @abc.abstractmethod
    def bulk_add(self, items: list[InvitedAddress]) -> None:
        """Add many invited addresses in one go."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_many(self, item_ids: Collection[uuid.UUID]) -> int:
        """Delete the invited addresses with these ids. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        """Delete every invited address of an assembly. Returns count deleted."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_for_assembly(self, assembly_id: uuid.UUID) -> int:
        """Count an assembly's invited addresses."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_postcode_keys(self, assembly_id: uuid.UUID, postcode_keys: Collection[str]) -> list[InvitedAddress]:
        """The invited addresses at any of these postcode keys, in one query.

        The empty key is never matched: an address with no postcode is not at
        anyone's postcode.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_sharing_search_keys(
        self,
        assembly_id: uuid.UUID,
        *,
        number_parts: Collection[str],
        word_starts: Collection[str],
        away_from_postcode_key: str,
        limit: int,
    ) -> list[InvitedAddress]:
        """The invited addresses at other postcodes that share a search key with a typed address.

        Those sharing one of `number_parts`; or, when none are given, one of
        `word_starts`. An address at `away_from_postcode_key` is left out,
        unless that is empty.

        At most `limit`, so the order decides what a long list loses: those
        holding every number part given; then those sharing the most word
        starts; then those whose postcode key starts most like
        `away_from_postcode_key`; then by postcode key and as added.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def list_for_assembly(self, assembly_id: uuid.UUID) -> list[InvitedAddress]:
        """Every invited address of an assembly, ordered by postcode key and then as added."""
        raise NotImplementedError


class RegistrationPageRepository(AbstractRepository):
    """Repository interface for RegistrationPage domain objects."""

    @abc.abstractmethod
    def list_by_assembly_id(self, assembly_id: uuid.UUID) -> list[RegistrationPage]:
        """Get every registration page for an assembly, oldest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def statuses_by_assembly_ids(
        self, assembly_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[RegistrationPageStatus]]:
        """The status of every registration page of each of these assemblies, in one query.

        An assembly with no pages is left out.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_url_slug(self, url_slug: str) -> RegistrationPage | None:
        """Get a registration page by its url_slug. Empty input returns None."""
        raise NotImplementedError

    @abc.abstractmethod
    def get_by_short_url_slug(self, short_url_slug: str) -> RegistrationPage | None:
        """Get a registration page by its short_url_slug. Empty input returns None."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: RegistrationPage) -> None:
        """Delete a registration page from the repository."""
        raise NotImplementedError


class RegistrationPageHtmlRepository(AbstractRepository):
    """Repository interface for RegistrationPageHtml domain objects."""

    @abc.abstractmethod
    def get_by_page_id(self, registration_page_id: uuid.UUID) -> RegistrationPageHtml | None:
        """Get the HTML source for a registration page, or None if it has none."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: RegistrationPageHtml) -> None:
        """Delete a registration page HTML source from the repository."""
        raise NotImplementedError


class RegistrationImageRepository(AbstractRepository):
    """Repository interface for RegistrationImage domain objects."""

    @abc.abstractmethod
    def get_by_assembly_and_sha(self, assembly_id: uuid.UUID, sha256: str) -> RegistrationImage | None:
        """Get an image for a page by its content hash, or None."""
        raise NotImplementedError

    @abc.abstractmethod
    def list_by_assembly_id(self, assembly_id: uuid.UUID) -> list[RegistrationImage]:
        """Get all images for a registration page, oldest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        """Count images for a registration page."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: RegistrationImage) -> None:
        """Delete a registration image from the repository."""
        raise NotImplementedError


class RegistrationDocumentRepository(AbstractRepository):
    """Repository interface for RegistrationDocument domain objects."""

    @abc.abstractmethod
    def get_by_assembly_and_sha(self, assembly_id: uuid.UUID, sha256: str) -> RegistrationDocument | None:
        """Get a document for a page by its content hash, or None."""
        raise NotImplementedError

    @abc.abstractmethod
    def list_by_assembly_id(self, assembly_id: uuid.UUID) -> list[RegistrationDocument]:
        """Get all documents for a registration page, oldest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        """Count documents for a registration page."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: RegistrationDocument) -> None:
        """Delete a registration document from the repository."""
        raise NotImplementedError


class EmailTemplateRepository(AbstractRepository):
    """Repository interface for EmailTemplate domain objects."""

    @abc.abstractmethod
    def list_by_assembly(self, assembly_id: uuid.UUID) -> list[EmailTemplate]:
        """Get all email templates for an assembly, oldest first."""
        raise NotImplementedError

    @abc.abstractmethod
    def delete(self, item: EmailTemplate) -> None:
        """Delete an email template from the repository."""
        raise NotImplementedError


class RespondentEmailSendRecordRepository(AbstractRepository):
    """Repository interface for RespondentEmailSendRecord domain objects."""

    @abc.abstractmethod
    def list_by_respondent(self, respondent_id: uuid.UUID) -> list[RespondentEmailSendRecord]:
        """Get all send records for a respondent, oldest first."""
        raise NotImplementedError
