"""ABOUTME: SQLAlchemy implementations of repository interfaces
ABOUTME: Provides concrete database operations using SQLAlchemy sessions"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    ColumnElement,
    Integer,
    String,
    and_,
    case,
    cast,
    delete,
    distinct,
    func,
    insert,
    literal,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, distinct_on
from sqlalchemy.orm import Query
from sqlalchemy.orm.util import identity_key

from opendlp.adapters import orm
from opendlp.domain.activity_log import ActivityLogEntry, ActorKind
from opendlp.domain.address_check import AddressCheckReason, AddressCheckState, InvitedAddress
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
from opendlp.domain.respondent_field_schema import (
    RespondentFieldDefinition,
    RespondentFieldMappingEntry,
    field_list_order,
)
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory
from opendlp.domain.totp_attempts import TotpVerificationAttempt
from opendlp.domain.two_factor_audit import TwoFactorAuditLog
from opendlp.domain.user_backup_codes import UserBackupCode
from opendlp.domain.user_invites import UserInvite
from opendlp.domain.user_signup_surveys import UserSignupSurvey
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import (
    COUNTED_RESPONDENT_STATUSES,
    GENERATED_SELECTION_COMMENT,
    SELECTED_RESPONDENT_STATUSES,
    AssemblyStatus,
    GlobalRole,
    GSheetExportKind,
    RespondentAction,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.service_layer.repositories import (
    ActivityCursor,
    ActivityLogRepository,
    AssemblyExportGSheetRepository,
    AssemblyGSheetRepository,
    AssemblyListQuery,
    AssemblyRepository,
    AssemblySort,
    EmailConfirmationTokenRepository,
    EmailTemplateRepository,
    InvitedAddressRepository,
    LastActivity,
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

if TYPE_CHECKING:
    import uuid
    from collections.abc import Collection, Iterable

    from sqlalchemy.orm import Session
    from sqlalchemy.sql.elements import TextClause


class SqlAlchemyRepository:
    """Base SQLAlchemy repository with common functionality."""

    def __init__(self, session: Session) -> None:
        self.session = session


def _parse_role_filter(role: str | None) -> GlobalRole | None:
    """Turn a role filter from a query string into a role, ignoring anything unknown.

    A bookmarked or stale filter naming a role that no longer exists is not an
    error worth a 500 - it just means no filter.
    """
    if not role:
        return None
    try:
        return GlobalRole(role.lower())
    except ValueError:
        return None


class SqlAlchemyUserRepository(SqlAlchemyRepository, UserRepository):
    """SQLAlchemy implementation of UserRepository."""

    def add(self, item: User) -> None:
        """Add a user to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> User | None:
        """Get a user by their ID."""
        return self.session.query(User).filter_by(id=item_id).first()

    def all(self) -> Iterable[User]:
        """Get all users."""
        return self.session.query(User).all()

    def filter(self, role: str | None = None, active: bool | None = None) -> Iterable[User]:
        """List users filtered by criteria."""
        user_query = self.session.query(User)
        role_enum = _parse_role_filter(role)
        if role_enum:
            user_query = user_query.filter(orm.users.c.global_role == role_enum)
        if active is not None:
            user_query = user_query.filter(orm.users.c.is_active == active)
        return user_query.all()

    def filter_paginated(
        self,
        role: str | None = None,
        active: bool | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[User], int]:
        """List users filtered by criteria with pagination."""
        # Build base query
        user_query = self.session.query(User)

        # Apply role filter
        role_enum = _parse_role_filter(role)
        if role_enum:
            user_query = user_query.filter(orm.users.c.global_role == role_enum)

        # Apply active filter
        if active is not None:
            user_query = user_query.filter(orm.users.c.is_active == active)

        # Apply search filter (case-insensitive search across email, first_name, last_name)
        if search:
            search_term = f"%{search}%"
            user_query = user_query.filter(
                or_(
                    orm.users.c.email.ilike(search_term),
                    orm.users.c.first_name.ilike(search_term),
                    orm.users.c.last_name.ilike(search_term),
                )
            )

        # Get total count before pagination
        total_count = user_query.count()

        # Apply ordering and pagination
        users = user_query.order_by(orm.users.c.created_at.desc()).limit(limit).offset(offset).all()

        return list(users), total_count

    def get_by_email(self, email: str) -> User | None:
        """Get a user by their email address."""
        return self.session.query(User).filter_by(email=email).first()

    def get_by_oauth_credentials(self, provider: str, oauth_id: str) -> User | None:
        """Get a user by their OAuth provider and ID."""
        return self.session.query(User).filter_by(oauth_provider=provider, oauth_id=oauth_id).first()

    def get_users_for_assembly(self, assembly_id: uuid.UUID) -> Iterable[User]:
        """Get all users who have roles in the given assembly."""
        # Query for users who have roles in this assembly
        user_ids_subquery = select(orm.user_assembly_roles.c.user_id).where(
            orm.user_assembly_roles.c.assembly_id == assembly_id
        )

        return self.session.query(User).filter(orm.users.c.id.in_(user_ids_subquery)).all()

    def get_users_not_in_assembly(self, assembly_id: uuid.UUID) -> Iterable[User]:
        """Get all users who do NOT have any role in the given assembly."""
        # Query for users who do NOT have roles in this assembly
        user_ids_with_roles = select(orm.user_assembly_roles.c.user_id).where(
            orm.user_assembly_roles.c.assembly_id == assembly_id
        )

        return self.session.query(User).filter(~orm.users.c.id.in_(user_ids_with_roles)).all()

    def get_by_email_not_in_assembly(self, assembly_id: uuid.UUID, email: str) -> User | None:
        """Find the user with exactly this email, if they have no role in the assembly."""
        if not email:
            return None

        user_ids_with_roles = select(orm.user_assembly_roles.c.user_id).where(
            orm.user_assembly_roles.c.assembly_id == assembly_id
        )
        return (
            self.session
            .query(User)
            .filter(~orm.users.c.id.in_(user_ids_with_roles))
            .filter(func.lower(orm.users.c.email) == email.strip().lower())
            .first()
        )

    def search_users_not_in_assembly(self, assembly_id: uuid.UUID, search_term: str) -> Iterable[User]:
        """Search users not in assembly by email (prioritized) and name fields.

        Supports space-separated search fragments. All fragments must match
        (AND logic between fragments, OR logic within a fragment's field matches).
        Example: "gm to" matches "tom.jones@gmail.com" (gm matches email, to matches name).
        """
        # Query for users who do NOT have roles in this assembly
        user_ids_with_roles = select(orm.user_assembly_roles.c.user_id).where(
            orm.user_assembly_roles.c.assembly_id == assembly_id
        )

        # Build query with user base filter
        query = self.session.query(User).filter(~orm.users.c.id.in_(user_ids_with_roles))
        return self._matching_search_term(query, search_term)

    def search_users(self, search_term: str) -> Iterable[User]:
        """Search every user by email (prioritized) and name fields, as search_users_not_in_assembly matches them."""
        return self._matching_search_term(self.session.query(User), search_term)

    def _matching_search_term(self, query: Query[User], search_term: str) -> list[User]:
        """The users of `query` matching every fragment of the search term, email matches first."""
        # Split search term into fragments (space-separated)
        search_fragments = search_term.strip().split()

        # Return empty list if search term is empty
        if not search_fragments:
            return []

        # Each fragment must match (AND logic between fragments)
        for fragment in search_fragments:
            search_pattern = f"%{fragment}%"
            # Fragment can match email, first_name, or last_name (OR logic within fragment)
            query = query.filter(
                or_(
                    orm.users.c.email.ilike(search_pattern),
                    orm.users.c.first_name.ilike(search_pattern),
                    orm.users.c.last_name.ilike(search_pattern),
                )
            )

        # Order by email match on first fragment (prioritized), then by email alphabetically
        first_fragment_pattern = f"%{search_fragments[0]}%"
        return query.order_by(
            orm.users.c.email.ilike(first_fragment_pattern).desc(),
            orm.users.c.email,
        ).all()

    def get_active_users(self) -> Iterable[User]:
        """Get all active users."""
        return self.session.query(User).filter_by(is_active=True).all()


class SqlAlchemyAssemblyRepository(SqlAlchemyRepository, AssemblyRepository):
    """SQLAlchemy implementation of AssemblyRepository."""

    def add(self, item: Assembly) -> None:
        """Add an assembly to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> Assembly | None:
        """Get an assembly by its ID."""
        return self.session.query(Assembly).filter_by(id=item_id).first()

    def all(self) -> Iterable[Assembly]:
        """Get all assemblies."""
        return self.session.query(Assembly).all()

    def get_active_assemblies(self) -> Iterable[Assembly]:
        """Get all assemblies that are currently active."""
        return (
            self.session
            .query(Assembly)
            .filter_by(status=AssemblyStatus.ACTIVE)
            .order_by(orm.assemblies.c.created_at.desc())
            .all()
        )

    def get_assemblies_for_user(
        self, user_id: uuid.UUID, status: AssemblyStatus = AssemblyStatus.ACTIVE
    ) -> Iterable[Assembly]:
        """Get the assemblies with this status the user holds a role on, newest first.

        Purely a role lookup - it asks no question about the user's global role.
        Who is entitled to see more than their own assemblies is a policy
        decision, and it lives with the other capabilities in
        `service_layer.permissions`; `user_service.get_user_assemblies` is what
        consults it and sends an admin to `get_active_assemblies` instead.

        A user id with no roles - including one that names nobody - has no
        assemblies, so there is no separate not-found case.
        """
        assembly_ids_subquery = select(orm.user_assembly_roles.c.assembly_id).where(
            orm.user_assembly_roles.c.user_id == user_id
        )

        return (
            self.session
            .query(Assembly)
            .filter(
                and_(
                    orm.assemblies.c.id.in_(assembly_ids_subquery),
                    orm.assemblies.c.status == status,
                )
            )
            .order_by(orm.assemblies.c.created_at.desc())
            .all()
        )

    def search_by_title(self, search_term: str) -> Iterable[Assembly]:
        """Search assemblies by title (case-insensitive partial match)."""
        return (
            self.session
            .query(Assembly)
            .filter(orm.assemblies.c.title.ilike(f"%{search_term}%"))
            .filter_by(status=AssemblyStatus.ACTIVE)
            .order_by(orm.assemblies.c.created_at.desc())
            .all()
        )

    def get_assemblies_by_status(self, status: AssemblyStatus) -> Iterable[Assembly]:
        """Get assemblies by their status, newest first."""
        return self.session.query(Assembly).filter_by(status=status).order_by(orm.assemblies.c.created_at.desc()).all()

    def list_filtered(
        self, member_user_id: uuid.UUID | None = None, include_archived: bool = False
    ) -> Iterable[Assembly]:
        query = self.session.query(Assembly)
        if member_user_id is not None:
            assembly_ids_subquery = select(orm.user_assembly_roles.c.assembly_id).where(
                orm.user_assembly_roles.c.user_id == member_user_id
            )
            query = query.filter(orm.assemblies.c.id.in_(assembly_ids_subquery))
        if not include_archived:
            query = query.filter(orm.assemblies.c.status == AssemblyStatus.ACTIVE)
        return query.order_by(orm.assemblies.c.created_at.desc()).all()

    def list_page(self, query: AssemblyListQuery, limit: int, offset: int) -> tuple[list[Assembly], int]:
        """One page of the assemblies matching `query`, and how many match in all - two queries."""
        assemblies = self.session.query(Assembly)
        if query.status is not None:
            assemblies = assemblies.filter(orm.assemblies.c.status == query.status)
        if query.registration_published is not None:
            published_ids = select(orm.registration_pages.c.assembly_id).where(
                orm.registration_pages.c.status == RegistrationPageStatus.PUBLISHED
            )
            if query.registration_published:
                assemblies = assemblies.filter(orm.assemblies.c.id.in_(published_ids))
            else:
                assemblies = assemblies.filter(orm.assemblies.c.id.not_in(published_ids))
        if query.member_user_id is not None:
            member_ids = select(orm.user_assembly_roles.c.assembly_id).where(
                orm.user_assembly_roles.c.user_id == query.member_user_id
            )
            assemblies = assemblies.filter(orm.assemblies.c.id.in_(member_ids))

        total_count = assemblies.count()

        sort_column = {
            AssemblySort.CREATED: orm.assemblies.c.created_at,
            AssemblySort.UPDATED: orm.assemblies.c.updated_at,
            AssemblySort.TITLE: func.lower(orm.assemblies.c.title),
        }[query.sort]
        ordered = assemblies.order_by(
            sort_column.desc() if query.descending else sort_column.asc(),
            orm.assemblies.c.id.asc(),
        )
        return list(ordered.limit(limit).offset(offset).all()), total_count


class SqlAlchemyUserInviteRepository(SqlAlchemyRepository, UserInviteRepository):
    """SQLAlchemy implementation of UserInviteRepository."""

    def add(self, item: UserInvite) -> None:
        """Add an invite to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> UserInvite | None:
        """Get an invite by its ID."""
        return self.session.query(UserInvite).filter_by(id=item_id).first()

    def all(self) -> Iterable[UserInvite]:
        """Get all invites."""
        return self.session.query(UserInvite).order_by(orm.user_invites.c.created_at.desc()).all()

    def get_by_code(self, code: str) -> UserInvite | None:
        """Get an invite by its code."""
        return self.session.query(UserInvite).filter_by(code=code).first()

    def get_valid_invites(self) -> Iterable[UserInvite]:
        """Get all invites that are valid (not expired and not used)."""
        now = datetime.now(UTC)
        return (
            self.session
            .query(UserInvite)
            .filter(
                and_(
                    orm.user_invites.c.used_by.is_(None),
                    orm.user_invites.c.expires_at > now,
                )
            )
            .order_by(orm.user_invites.c.created_at.desc())
            .all()
        )

    def get_invites_created_by(self, user_id: uuid.UUID) -> Iterable[UserInvite]:
        """Get all invites created by a specific user."""
        return (
            self.session
            .query(UserInvite)
            .filter_by(created_by=user_id)
            .order_by(orm.user_invites.c.created_at.desc())
            .all()
        )

    def get_expired_invites(self) -> Iterable[UserInvite]:
        """Get all invites that have expired."""
        now = datetime.now(UTC)
        return (
            self.session
            .query(UserInvite)
            .filter(orm.user_invites.c.expires_at <= now)
            .order_by(orm.user_invites.c.expires_at.desc())
            .all()
        )

    def get_used_invites(self) -> Iterable[UserInvite]:
        """Get all invites that have been used."""
        return (
            self.session
            .query(UserInvite)
            .filter(orm.user_invites.c.used_by.isnot(None))
            .order_by(orm.user_invites.c.used_at.desc())
            .all()
        )

    def delete(self, item: UserInvite) -> None:
        """Delete an invite from the repository."""
        self.session.delete(item)

    def cleanup_expired_invites(self) -> int:
        """Remove expired invites and return count of deleted items."""
        now = datetime.now(UTC)
        expired_invites = self.session.query(UserInvite).filter(orm.user_invites.c.expires_at <= now).all()

        count = len(expired_invites)
        for invite in expired_invites:
            self.session.delete(invite)

        return count


class SqlAlchemyUserSignupSurveyRepository(SqlAlchemyRepository, UserSignupSurveyRepository):
    """SQLAlchemy implementation of UserSignupSurveyRepository."""

    def add(self, item: UserSignupSurvey) -> None:
        """Add a signup survey to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> UserSignupSurvey | None:
        """Get a signup survey by its ID."""
        return self.session.query(UserSignupSurvey).filter_by(id=item_id).first()

    def all(self) -> Iterable[UserSignupSurvey]:
        """Get all signup surveys."""
        return self.session.query(UserSignupSurvey).order_by(orm.user_signup_surveys.c.created_at.desc()).all()

    def get_by_user_id(self, user_id: uuid.UUID) -> UserSignupSurvey | None:
        """Get the signup survey for a user, or None if they have none."""
        return self.session.query(UserSignupSurvey).filter_by(user_id=user_id).first()


class SqlAlchemyUserAssemblyRoleRepository(SqlAlchemyRepository, UserAssemblyRoleRepository):
    """SQLAlchemy implementation for UserAssemblyRole operations."""

    def add(self, role: UserAssemblyRole) -> None:
        """Add a user assembly role."""
        self.session.add(role)

    def get(self, role_id: uuid.UUID) -> UserAssemblyRole | None:
        """Get a role by its ID."""
        return self.session.query(UserAssemblyRole).filter_by(id=role_id).first()

    def all(self) -> Iterable[UserAssemblyRole]:
        """Get all user assembly roles."""
        return self.session.query(UserAssemblyRole).order_by(orm.user_assembly_roles.c.created_at.desc()).all()

    def get_by_user_and_assembly(self, user_id: uuid.UUID, assembly_id: uuid.UUID) -> UserAssemblyRole | None:
        """Get a user's role for a specific assembly."""
        return self.session.query(UserAssemblyRole).filter_by(user_id=user_id, assembly_id=assembly_id).first()

    def get_roles_for_user(self, user_id: uuid.UUID) -> Iterable[UserAssemblyRole]:
        """Get all assembly roles for a user."""
        return (
            self.session
            .query(UserAssemblyRole)
            .filter_by(user_id=user_id)
            .order_by(orm.user_assembly_roles.c.created_at.desc())
            .all()
        )

    def get_roles_for_assembly(self, assembly_id: uuid.UUID) -> Iterable[UserAssemblyRole]:
        """Get all user roles for an assembly."""
        return (
            self.session
            .query(UserAssemblyRole)
            .filter_by(assembly_id=assembly_id)
            .order_by(orm.user_assembly_roles.c.created_at.desc())
            .all()
        )

    def get_users_with_roles_for_assembly(self, assembly_id: uuid.UUID) -> list[tuple[User, UserAssemblyRole]]:
        """Get all users with their roles for a specific assembly."""
        # Join users with their roles for this assembly
        rows = (
            self.session
            .query(User, UserAssemblyRole)
            .join(UserAssemblyRole, orm.users.c.id == orm.user_assembly_roles.c.user_id)
            .filter(orm.user_assembly_roles.c.assembly_id == assembly_id)
            .order_by(orm.user_assembly_roles.c.created_at.desc())
            .all()
        )
        # Convert Row objects to plain tuples for type compatibility
        return [(user, role) for user, role in rows]

    def remove_role(self, user_id: uuid.UUID, assembly_id: uuid.UUID) -> bool:
        """Remove a user's role from an assembly. Returns True if role was found and removed."""
        role = self.get_by_user_and_assembly(user_id, assembly_id)
        if role:
            self.session.delete(role)
            return True
        return False


class SqlAlchemyAssemblyGSheetRepository(SqlAlchemyRepository, AssemblyGSheetRepository):
    """SQLAlchemy implementation of AssemblyGSheetRepository."""

    def add(self, item: AssemblyGSheet) -> None:
        """Add an AssemblyGSheet to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> AssemblyGSheet | None:
        """Get an AssemblyGSheet by its ID."""
        return self.session.query(AssemblyGSheet).filter_by(assembly_gsheet_id=item_id).first()

    def all(self) -> Iterable[AssemblyGSheet]:
        """Get all AssemblyGSheets."""
        return self.session.query(AssemblyGSheet).all()

    def get_by_assembly_id(self, assembly_id: uuid.UUID) -> AssemblyGSheet | None:
        """Get an AssemblyGSheet by its assembly ID."""
        return self.session.query(AssemblyGSheet).filter_by(assembly_id=assembly_id).first()

    def get_by_assembly_ids(self, assembly_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, AssemblyGSheet]:
        """The Google Sheets config of each of these assemblies that has one, in one query."""
        if not assembly_ids:
            return {}
        gsheets = (
            self.session.query(AssemblyGSheet).filter(orm.assembly_gsheets.c.assembly_id.in_(list(assembly_ids))).all()
        )
        return {gsheet.assembly_id: gsheet for gsheet in gsheets}

    def delete(self, item: AssemblyGSheet) -> None:
        """Delete an AssemblyGSheet from the repository."""
        self.session.delete(item)


class SqlAlchemyAssemblyExportGSheetRepository(SqlAlchemyRepository, AssemblyExportGSheetRepository):
    """SQLAlchemy implementation of AssemblyExportGSheetRepository."""

    def add(self, item: AssemblyExportGSheet) -> None:
        """Add an AssemblyExportGSheet to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> AssemblyExportGSheet | None:
        """Get an AssemblyExportGSheet by its ID."""
        return self.session.query(AssemblyExportGSheet).filter_by(assembly_export_gsheet_id=item_id).first()

    def all(self) -> Iterable[AssemblyExportGSheet]:
        """Get all AssemblyExportGSheets."""
        return self.session.query(AssemblyExportGSheet).all()

    def get_by_assembly_and_kind(
        self,
        assembly_id: uuid.UUID,
        export_kind: GSheetExportKind,
    ) -> AssemblyExportGSheet | None:
        """Get the saved export sheet for one assembly and export kind."""
        return (
            self.session
            .query(AssemblyExportGSheet)
            .filter(
                and_(
                    orm.assembly_export_gsheets.c.assembly_id == assembly_id,
                    orm.assembly_export_gsheets.c.export_kind == export_kind,
                )
            )
            .first()
        )

    def delete(self, item: AssemblyExportGSheet) -> None:
        """Delete an AssemblyExportGSheet from the repository."""
        self.session.delete(item)


class SqlAlchemyRegistrationPageRepository(SqlAlchemyRepository, RegistrationPageRepository):
    """SQLAlchemy implementation of RegistrationPageRepository."""

    def add(self, item: RegistrationPage) -> None:
        """Add a RegistrationPage to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> RegistrationPage | None:
        """Get a RegistrationPage by its ID."""
        return self.session.query(RegistrationPage).filter_by(id=item_id).first()

    def all(self) -> Iterable[RegistrationPage]:
        """Get all RegistrationPages."""
        return self.session.query(RegistrationPage).all()

    def list_by_assembly_id(self, assembly_id: uuid.UUID) -> list[RegistrationPage]:
        """Get every registration page for an assembly, oldest first."""
        return (
            self.session
            .query(RegistrationPage)
            .filter_by(assembly_id=assembly_id)
            .order_by(orm.registration_pages.c.created_at)
            .all()
        )

    def statuses_by_assembly_ids(
        self, assembly_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[RegistrationPageStatus]]:
        """The status of every registration page of each of these assemblies, in one query."""
        if not assembly_ids:
            return {}
        rows = (
            self.session
            .query(orm.registration_pages.c.assembly_id, orm.registration_pages.c.status)
            .filter(orm.registration_pages.c.assembly_id.in_(list(assembly_ids)))
            .all()
        )
        statuses: dict[uuid.UUID, list[RegistrationPageStatus]] = {}
        for assembly_id, status in rows:
            statuses.setdefault(assembly_id, []).append(status)
        return statuses

    def get_by_url_slug(self, url_slug: str) -> RegistrationPage | None:
        """Get a registration page by its url_slug. Empty input returns None."""
        if not url_slug:
            return None
        return self.session.query(RegistrationPage).filter_by(url_slug=url_slug).first()

    def get_by_short_url_slug(self, short_url_slug: str) -> RegistrationPage | None:
        """Get a registration page by its short_url_slug. Empty input returns None."""
        if not short_url_slug:
            return None
        return self.session.query(RegistrationPage).filter_by(short_url_slug=short_url_slug).first()

    def delete(self, item: RegistrationPage) -> None:
        """Delete a RegistrationPage from the repository."""
        self.session.delete(item)


class SqlAlchemyRegistrationPageHtmlRepository(SqlAlchemyRepository, RegistrationPageHtmlRepository):
    """SQLAlchemy implementation of RegistrationPageHtmlRepository."""

    def add(self, item: RegistrationPageHtml) -> None:
        """Add a RegistrationPageHtml to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> RegistrationPageHtml | None:
        """Get a RegistrationPageHtml by its ID."""
        return self.session.query(RegistrationPageHtml).filter_by(id=item_id).first()

    def all(self) -> Iterable[RegistrationPageHtml]:
        """Get all RegistrationPageHtml sources."""
        return self.session.query(RegistrationPageHtml).all()

    def get_by_page_id(self, registration_page_id: uuid.UUID) -> RegistrationPageHtml | None:
        """Get the HTML source for a registration page, or None if it has none."""
        return self.session.query(RegistrationPageHtml).filter_by(registration_page_id=registration_page_id).first()

    def delete(self, item: RegistrationPageHtml) -> None:
        """Delete a RegistrationPageHtml from the repository."""
        self.session.delete(item)


class SqlAlchemyRegistrationImageRepository(SqlAlchemyRepository, RegistrationImageRepository):
    """SQLAlchemy implementation of RegistrationImageRepository."""

    def add(self, item: RegistrationImage) -> None:
        """Add a RegistrationImage to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> RegistrationImage | None:
        """Get a RegistrationImage by its ID."""
        return self.session.query(RegistrationImage).filter_by(id=item_id).first()

    def all(self) -> Iterable[RegistrationImage]:
        """Get all RegistrationImages."""
        return self.session.query(RegistrationImage).all()

    def get_by_assembly_and_sha(self, assembly_id: uuid.UUID, sha256: str) -> RegistrationImage | None:
        """Get an image for a page by its content hash, or None."""
        return self.session.query(RegistrationImage).filter_by(assembly_id=assembly_id, sha256=sha256).first()

    def list_by_assembly_id(self, assembly_id: uuid.UUID) -> list[RegistrationImage]:
        """Get all images for a registration page, oldest first."""
        return (
            self.session
            .query(RegistrationImage)
            .filter_by(assembly_id=assembly_id)
            .order_by(orm.registration_images.c.created_at)
            .all()
        )

    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        """Count images for a registration page."""
        return self.session.query(RegistrationImage).filter_by(assembly_id=assembly_id).count()

    def delete(self, item: RegistrationImage) -> None:
        """Delete a RegistrationImage from the repository."""
        self.session.delete(item)


class SqlAlchemyRegistrationDocumentRepository(SqlAlchemyRepository, RegistrationDocumentRepository):
    """SQLAlchemy implementation of RegistrationDocumentRepository."""

    def add(self, item: RegistrationDocument) -> None:
        """Add a RegistrationDocument to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> RegistrationDocument | None:
        """Get a RegistrationDocument by its ID."""
        return self.session.query(RegistrationDocument).filter_by(id=item_id).first()

    def all(self) -> Iterable[RegistrationDocument]:
        """Get all RegistrationDocuments."""
        return self.session.query(RegistrationDocument).all()

    def get_by_assembly_and_sha(self, assembly_id: uuid.UUID, sha256: str) -> RegistrationDocument | None:
        """Get a document for a page by its content hash, or None."""
        return self.session.query(RegistrationDocument).filter_by(assembly_id=assembly_id, sha256=sha256).first()

    def list_by_assembly_id(self, assembly_id: uuid.UUID) -> list[RegistrationDocument]:
        """Get all documents for a registration page, oldest first."""
        return (
            self.session
            .query(RegistrationDocument)
            .filter_by(assembly_id=assembly_id)
            .order_by(orm.registration_documents.c.created_at)
            .all()
        )

    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        """Count documents for a registration page."""
        return self.session.query(RegistrationDocument).filter_by(assembly_id=assembly_id).count()

    def delete(self, item: RegistrationDocument) -> None:
        """Delete a RegistrationDocument from the repository."""
        self.session.delete(item)


class SqlAlchemySelectionRunRecordRepository(SqlAlchemyRepository, SelectionRunRecordRepository):
    """SQLAlchemy implementation of SelectionRunRecordRepository."""

    def add(self, item: SelectionRunRecord) -> None:
        """Add a SelectionRunRecord to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> SelectionRunRecord | None:
        """Get a SelectionRunRecord by its task ID (primary key)."""
        return self.session.query(SelectionRunRecord).filter_by(task_id=item_id).first()

    def all(self) -> Iterable[SelectionRunRecord]:
        """Get all SelectionRunRecords ordered by creation time."""
        return self.session.query(SelectionRunRecord).order_by(orm.selection_run_records.c.created_at.desc()).all()

    def get_by_task_id(self, task_id: uuid.UUID) -> SelectionRunRecord | None:
        """Get a SelectionRunRecord by its task ID."""
        return self.session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

    def get_for_update(self, task_id: uuid.UUID) -> SelectionRunRecord | None:
        # populate_existing reads the row again even when this session already
        # holds the record, so a stale copy cannot hide a concurrent writer's
        # commit; under READ COMMITTED, FOR UPDATE waits for that writer first.
        return (
            self.session
            .query(SelectionRunRecord)
            .filter_by(task_id=task_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

    def append_log(self, task_id: uuid.UUID, *messages: str) -> None:
        # Concatenated in the database, so concurrent appends queue on the row
        # lock and each adds to what the last committed. The column is JSON,
        # which has no `||`, hence the casts through JSONB.
        table = orm.selection_run_records
        appended = cast(cast(table.c.log_messages, JSONB).op("||")(literal(list(messages), JSONB)), JSON)
        self.session.execute(update(table).where(table.c.task_id == task_id).values(log_messages=appended))
        self._expire_held(task_id, "log_messages")

    def set_progress(self, task_id: uuid.UUID, progress: dict[str, Any]) -> None:
        table = orm.selection_run_records
        self.session.execute(
            update(table)
            .where(table.c.task_id == task_id, table.c.status == SelectionRunStatus.RUNNING)
            .values(progress=progress)
        )
        self._expire_held(task_id, "progress")

    def _expire_held(self, task_id: uuid.UUID, attribute: str) -> None:
        """Make a record this session already holds read the attribute again, as the UPDATE bypassed it."""
        held = self.session.identity_map.get(identity_key(SelectionRunRecord, task_id))
        if held is not None:
            self.session.expire(held, [attribute])

    def get_by_assembly_id(self, assembly_id: uuid.UUID) -> Iterable[SelectionRunRecord]:
        """Get all SelectionRunRecords for a specific assembly."""
        return (
            self.session
            .query(SelectionRunRecord)
            .filter_by(assembly_id=assembly_id)
            .order_by(orm.selection_run_records.c.created_at.desc())
            .all()
        )

    def get_latest_for_assembly(
        self,
        assembly_id: uuid.UUID,
        task_type: SelectionTaskType | None = None,
    ) -> SelectionRunRecord | None:
        """Get the most recent SelectionRunRecord for an assembly, optionally filtered by task_type."""
        query = self.session.query(SelectionRunRecord).filter(orm.selection_run_records.c.assembly_id == assembly_id)
        if task_type is not None:
            query = query.filter(orm.selection_run_records.c.task_type == task_type.value)
        return query.order_by(orm.selection_run_records.c.created_at.desc()).first()

    def get_recent_for_assembly(
        self,
        assembly_id: uuid.UUID,
        task_type: SelectionTaskType = SelectionTaskType.SELECT_GSHEET,
        limit: int = 3,
    ) -> list[SelectionRunRecord]:
        """Get up to ``limit`` most recent records of a task type for an assembly, newest first."""
        return (
            self.session
            .query(SelectionRunRecord)
            .filter(orm.selection_run_records.c.assembly_id == assembly_id)
            .filter(orm.selection_run_records.c.task_type == task_type.value)
            .order_by(orm.selection_run_records.c.created_at.desc())
            .limit(limit)
            .all()
        )

    def _newest_task_ids_by_status(self, assembly_id: uuid.UUID, statuses: list[str], limit: int) -> list[uuid.UUID]:
        if limit <= 0:
            return []
        rows = (
            self.session
            .query(orm.selection_run_records.c.task_id)
            .filter(orm.selection_run_records.c.assembly_id == assembly_id)
            .filter(orm.selection_run_records.c.status.in_(statuses))
            .order_by(orm.selection_run_records.c.created_at.desc())
            .limit(limit)
            .all()
        )
        return [row.task_id for row in rows]

    def prune_by_status(self, assembly_id: uuid.UUID, keep_successful: int = 500, keep_failed: int = 40) -> int:
        """Prune records for an assembly, keeping the newest ``keep_successful`` completed and
        ``keep_failed`` failed/cancelled runs. In-flight (pending/running) records are always
        kept. Returns count deleted."""
        keep_ids: set[uuid.UUID] = set()
        keep_ids.update(
            self._newest_task_ids_by_status(assembly_id, [SelectionRunStatus.COMPLETED.value], keep_successful)
        )
        keep_ids.update(
            self._newest_task_ids_by_status(
                assembly_id,
                [SelectionRunStatus.FAILED.value, SelectionRunStatus.CANCELLED.value],
                keep_failed,
            )
        )
        in_flight = (
            self.session
            .query(orm.selection_run_records.c.task_id)
            .filter(orm.selection_run_records.c.assembly_id == assembly_id)
            .filter(
                orm.selection_run_records.c.status.in_([
                    SelectionRunStatus.PENDING.value,
                    SelectionRunStatus.RUNNING.value,
                ])
            )
            .all()
        )
        keep_ids.update(row.task_id for row in in_flight)

        stmt = delete(orm.selection_run_records).where(
            and_(
                orm.selection_run_records.c.assembly_id == assembly_id,
                orm.selection_run_records.c.task_id.notin_(keep_ids),
            )
        )
        result = self.session.execute(stmt)
        self.session.flush()
        rowcount = getattr(result, "rowcount", 0)
        return int(rowcount) if rowcount else 0

    def get_running_tasks(self) -> Iterable[SelectionRunRecord]:
        """Get all currently running selection tasks."""
        return (
            self.session
            .query(SelectionRunRecord)
            .filter(orm.selection_run_records.c.status == SelectionRunStatus.RUNNING.value)
            .order_by(orm.selection_run_records.c.created_at.desc())
            .all()
        )

    def get_all_unfinished(self) -> list[SelectionRunRecord]:
        """Get all SelectionRunRecords that are PENDING or RUNNING."""
        return (
            self.session
            .query(SelectionRunRecord)
            .filter(
                orm.selection_run_records.c.status.in_([
                    SelectionRunStatus.PENDING.value,
                    SelectionRunStatus.RUNNING.value,
                ])
            )
            .order_by(orm.selection_run_records.c.created_at.desc())
            .all()
        )

    def get_unfinished_for_assembly(
        self, assembly_id: uuid.UUID, task_types: Collection[SelectionTaskType] | None = None
    ) -> list[SelectionRunRecord]:
        """Get the PENDING or RUNNING records for an assembly, oldest first."""
        query = (
            self.session
            .query(SelectionRunRecord)
            .filter(orm.selection_run_records.c.assembly_id == assembly_id)
            .filter(
                orm.selection_run_records.c.status.in_([
                    SelectionRunStatus.PENDING.value,
                    SelectionRunStatus.RUNNING.value,
                ])
            )
        )
        if task_types is not None:
            query = query.filter(orm.selection_run_records.c.task_type.in_([t.value for t in task_types]))
        return query.order_by(orm.selection_run_records.c.created_at.asc()).all()

    def get_by_assembly_id_paginated(
        self, assembly_id: uuid.UUID, page: int = 1, per_page: int = 50, since: datetime | None = None
    ) -> tuple[list[tuple[SelectionRunRecord, User | None]], int]:
        """Get paginated SelectionRunRecords for an assembly with user information."""
        # Base query with LEFT JOIN to get user info
        query = (
            self.session
            .query(SelectionRunRecord, User)
            .outerjoin(User, orm.selection_run_records.c.user_id == orm.users.c.id)
            .filter(orm.selection_run_records.c.assembly_id == assembly_id)
            .order_by(orm.selection_run_records.c.created_at.desc())
        )
        if since is not None:
            query = query.filter(orm.selection_run_records.c.created_at >= since)

        total_count = query.count()
        offset = (page - 1) * per_page
        results = query.offset(offset).limit(per_page).all()

        return [(record, user) for record, user in results], total_count

    def get_history_summaries(self, assembly_id: uuid.UUID) -> list[RunSummary]:
        """Get a summary of every SelectionRunRecord for an assembly, oldest first."""
        columns = orm.selection_run_records.c
        rows = self.session.execute(
            select(columns.task_id, columns.task_type, columns.status, columns.created_at)
            .where(columns.assembly_id == assembly_id)
            .order_by(columns.created_at.asc())
        ).all()
        return [RunSummary(*row) for row in rows]


class SqlAlchemyPasswordResetTokenRepository(SqlAlchemyRepository, PasswordResetTokenRepository):
    """SQLAlchemy implementation of PasswordResetTokenRepository."""

    def add(self, item: PasswordResetToken) -> None:
        """Add a token to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> PasswordResetToken | None:
        """Get a token by its ID."""
        return self.session.query(PasswordResetToken).filter_by(id=item_id).first()

    def all(self) -> Iterable[PasswordResetToken]:
        """Get all tokens."""
        return self.session.query(PasswordResetToken).order_by(orm.password_reset_tokens.c.created_at.desc()).all()

    def get_by_token(self, token: str) -> PasswordResetToken | None:
        """Get a password reset token by its token string."""
        return self.session.query(PasswordResetToken).filter_by(token=token).first()

    def get_active_tokens_for_user(self, user_id: uuid.UUID) -> Iterable[PasswordResetToken]:
        """Get all active (not expired and not used) tokens for a user."""
        now = datetime.now(UTC)
        return (
            self.session
            .query(PasswordResetToken)
            .filter(
                and_(
                    orm.password_reset_tokens.c.user_id == user_id,
                    orm.password_reset_tokens.c.used_at.is_(None),
                    orm.password_reset_tokens.c.expires_at > now,
                )
            )
            .order_by(orm.password_reset_tokens.c.created_at.desc())
            .all()
        )

    def count_recent_requests(self, user_id: uuid.UUID, since: datetime) -> int:
        """Count password reset requests for a user since a given datetime."""
        return (
            self.session
            .query(PasswordResetToken)
            .filter(
                and_(
                    orm.password_reset_tokens.c.user_id == user_id,
                    orm.password_reset_tokens.c.created_at >= since,
                )
            )
            .count()
        )

    def delete_old_tokens(self, before: datetime) -> int:
        """Delete tokens created before a given datetime. Returns count deleted."""
        tokens_to_delete = (
            self.session.query(PasswordResetToken).filter(orm.password_reset_tokens.c.created_at < before).all()
        )

        count = len(tokens_to_delete)
        for token in tokens_to_delete:
            self.session.delete(token)

        return count

    def invalidate_user_tokens(self, user_id: uuid.UUID) -> int:
        """Mark all active tokens for a user as used. Returns count invalidated."""
        now = datetime.now(UTC)
        active_tokens = (
            self.session
            .query(PasswordResetToken)
            .filter(
                and_(
                    orm.password_reset_tokens.c.user_id == user_id,
                    orm.password_reset_tokens.c.used_at.is_(None),
                    orm.password_reset_tokens.c.expires_at > now,
                )
            )
            .all()
        )

        count = 0
        for token in active_tokens:
            if token.is_valid():  # Double-check validity
                token.use()
                count += 1

        return count

    def delete(self, item: PasswordResetToken) -> None:
        """Delete a token from the repository."""
        self.session.delete(item)


class SqlAlchemyEmailConfirmationTokenRepository(SqlAlchemyRepository, EmailConfirmationTokenRepository):
    """SQLAlchemy implementation of EmailConfirmationTokenRepository."""

    def add(self, item: EmailConfirmationToken) -> None:
        """Add a token to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> EmailConfirmationToken | None:
        """Get a token by its ID."""
        return self.session.query(EmailConfirmationToken).filter_by(id=item_id).first()

    def all(self) -> Iterable[EmailConfirmationToken]:
        """Get all tokens."""
        return (
            self.session.query(EmailConfirmationToken).order_by(orm.email_confirmation_tokens.c.created_at.desc()).all()
        )

    def get_by_token(self, token: str) -> EmailConfirmationToken | None:
        """Get an email confirmation token by its token string."""
        return self.session.query(EmailConfirmationToken).filter_by(token=token).first()

    def count_recent_requests(self, user_id: uuid.UUID, since: datetime) -> int:
        """Count email confirmation requests for a user since a given datetime."""
        return (
            self.session
            .query(EmailConfirmationToken)
            .filter(
                and_(
                    orm.email_confirmation_tokens.c.user_id == user_id,
                    orm.email_confirmation_tokens.c.created_at >= since,
                )
            )
            .count()
        )

    def delete_old_tokens(self, before: datetime) -> int:
        """Delete tokens created before a given datetime. Returns count deleted."""
        tokens_to_delete = (
            self.session.query(EmailConfirmationToken).filter(orm.email_confirmation_tokens.c.created_at < before).all()
        )

        count = len(tokens_to_delete)
        for token in tokens_to_delete:
            self.session.delete(token)

        return count

    def invalidate_user_tokens(self, user_id: uuid.UUID) -> int:
        """Mark all active tokens for a user as used. Returns count invalidated."""
        now = datetime.now(UTC)
        active_tokens = (
            self.session
            .query(EmailConfirmationToken)
            .filter(
                and_(
                    orm.email_confirmation_tokens.c.user_id == user_id,
                    orm.email_confirmation_tokens.c.used_at.is_(None),
                    orm.email_confirmation_tokens.c.expires_at > now,
                )
            )
            .all()
        )

        count = 0
        for token in active_tokens:
            if token.is_valid():  # Double-check validity
                token.use()
                count += 1

        return count


class SqlAlchemyUserBackupCodeRepository(SqlAlchemyRepository, UserBackupCodeRepository):
    """SQLAlchemy implementation of UserBackupCodeRepository."""

    def add(self, item: UserBackupCode) -> None:
        """Add a backup code to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> UserBackupCode | None:
        """Get a backup code by its ID."""
        return self.session.query(UserBackupCode).filter_by(id=item_id).first()

    def all(self) -> Iterable[UserBackupCode]:
        """Get all backup codes."""
        return self.session.query(UserBackupCode).order_by(orm.user_backup_codes.c.created_at.desc()).all()

    def get_codes_for_user(self, user_id: uuid.UUID) -> Iterable[UserBackupCode]:
        """Get all backup codes for a user."""
        return (
            self.session
            .query(UserBackupCode)
            .filter_by(user_id=user_id)
            .order_by(orm.user_backup_codes.c.created_at.desc())
            .all()
        )

    def get_unused_codes_for_user(self, user_id: uuid.UUID) -> Iterable[UserBackupCode]:
        """Get all unused backup codes for a user."""
        return (
            self.session
            .query(UserBackupCode)
            .filter(
                and_(
                    orm.user_backup_codes.c.user_id == user_id,
                    orm.user_backup_codes.c.used_at.is_(None),
                )
            )
            .order_by(orm.user_backup_codes.c.created_at.desc())
            .all()
        )

    def delete_codes_for_user(self, user_id: uuid.UUID) -> int:
        """Delete all backup codes for a user. Returns count deleted."""
        codes_to_delete = self.session.query(UserBackupCode).filter_by(user_id=user_id).all()

        count = len(codes_to_delete)
        for code in codes_to_delete:
            self.session.delete(code)

        return count


class SqlAlchemyTwoFactorAuditLogRepository(SqlAlchemyRepository, TwoFactorAuditLogRepository):
    """SQLAlchemy implementation of TwoFactorAuditLogRepository."""

    def add(self, item: TwoFactorAuditLog) -> None:
        """Add an audit log entry to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> TwoFactorAuditLog | None:
        """Get an audit log entry by its ID."""
        return self.session.query(TwoFactorAuditLog).filter_by(id=item_id).first()

    def all(self) -> Iterable[TwoFactorAuditLog]:
        """Get all audit log entries."""
        return self.session.query(TwoFactorAuditLog).order_by(orm.two_factor_audit_log.c.timestamp.desc()).all()

    def get_logs_for_user(self, user_id: uuid.UUID, limit: int = 100) -> Iterable[TwoFactorAuditLog]:
        """Get audit logs for a user, most recent first."""
        return (
            self.session
            .query(TwoFactorAuditLog)
            .filter_by(user_id=user_id)
            .order_by(orm.two_factor_audit_log.c.timestamp.desc())
            .limit(limit)
            .all()
        )


class SqlAlchemyActivityLogRepository(SqlAlchemyRepository, ActivityLogRepository):
    """SQLAlchemy implementation of ActivityLogRepository."""

    def add(self, item: ActivityLogEntry) -> None:
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> ActivityLogEntry | None:
        return self.session.query(ActivityLogEntry).filter(orm.activity_log_entries.c.id == item_id).first()

    def all(self) -> Iterable[ActivityLogEntry]:
        return self.session.query(ActivityLogEntry).order_by(orm.activity_log_entries.c.seq).all()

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
        entries = orm.activity_log_entries.c
        query = self.session.query(ActivityLogEntry).filter(entries.assembly_id == assembly_id)
        if not include_personal_data:
            query = query.filter(entries.personal_data.is_(False))
        if types:
            query = query.filter(entries.activity_type.in_(types))
        if subject_id is not None:
            query = query.filter(entries.subject_id == subject_id)
        if actor_user_id is not None:
            query = query.filter(entries.actor_user_id == actor_user_id)
        if before is not None:
            query = query.filter(
                or_(
                    entries.occurred_at < before.occurred_at,
                    and_(entries.occurred_at == before.occurred_at, entries.seq < before.seq),
                )
            )
        return query.order_by(entries.occurred_at.desc(), entries.seq.desc()).limit(limit).all()

    def exists(
        self,
        assembly_id: uuid.UUID,
        activity_type: str,
        *,
        include_personal_data: bool,
        subject_id: uuid.UUID | None = None,
    ) -> bool:
        types = (activity_type,)
        return bool(
            self.list_for_assembly(
                assembly_id,
                include_personal_data=include_personal_data,
                types=types,
                subject_id=subject_id,
                limit=1,
            )
        )

    def last_activity(
        self, assembly_ids: Collection[uuid.UUID], actor_kinds: Collection[ActorKind]
    ) -> dict[uuid.UUID, LastActivity]:
        if not assembly_ids:
            return {}
        entries = orm.activity_log_entries.c
        rows = self.session.execute(
            select(entries.assembly_id, entries.occurred_at, entries.actor_kind, entries.actor_user_id)
            .where(
                entries.assembly_id.in_(assembly_ids),
                entries.actor_kind.in_([kind.value for kind in actor_kinds]),
            )
            .ext(distinct_on(entries.assembly_id))
            .order_by(entries.assembly_id, entries.occurred_at.desc(), entries.seq.desc())
        )
        return {row.assembly_id: LastActivity(row.occurred_at, row.actor_kind, row.actor_user_id) for row in rows}


class SqlAlchemyTotpVerificationAttemptRepository(SqlAlchemyRepository, TotpVerificationAttemptRepository):
    """SQLAlchemy implementation of TotpVerificationAttemptRepository."""

    def add(self, item: TotpVerificationAttempt) -> None:
        """Add a verification attempt to the repository."""
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> TotpVerificationAttempt | None:
        """Get a verification attempt by its ID."""
        return self.session.query(TotpVerificationAttempt).filter_by(id=item_id).first()

    def all(self) -> Iterable[TotpVerificationAttempt]:
        """Get all verification attempts."""
        return (
            self.session
            .query(TotpVerificationAttempt)
            .order_by(orm.totp_verification_attempts.c.attempted_at.desc())
            .all()
        )

    def get_attempts_since(self, user_id: uuid.UUID, since: datetime) -> Iterable[TotpVerificationAttempt]:
        """Get all verification attempts for a user since a given datetime."""
        return (
            self.session
            .query(TotpVerificationAttempt)
            .filter(
                and_(
                    orm.totp_verification_attempts.c.user_id == user_id,
                    orm.totp_verification_attempts.c.attempted_at >= since,
                )
            )
            .order_by(orm.totp_verification_attempts.c.attempted_at.desc())
            .all()
        )


class SqlAlchemyTargetCategoryRepository(SqlAlchemyRepository, TargetCategoryRepository):
    """SQLAlchemy implementation of TargetCategoryRepository."""

    def add(self, item: TargetCategory) -> None:
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> TargetCategory | None:
        return self.session.query(TargetCategory).filter(orm.target_categories.c.id == item_id).first()

    def all(self) -> Iterable[TargetCategory]:
        return self.session.query(TargetCategory).order_by(orm.target_categories.c.sort_order).all()

    def get_by_assembly_id(self, assembly_id: uuid.UUID) -> list[TargetCategory]:
        return (
            self.session
            .query(TargetCategory)
            .filter(orm.target_categories.c.assembly_id == assembly_id)
            .order_by(orm.target_categories.c.sort_order)
            .all()
        )

    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        return self.session.query(TargetCategory).filter(orm.target_categories.c.assembly_id == assembly_id).count()

    def count_by_assembly_ids(self, assembly_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not assembly_ids:
            return {}
        rows = (
            self.session
            .query(orm.target_categories.c.assembly_id, func.count(orm.target_categories.c.id))
            .filter(orm.target_categories.c.assembly_id.in_(list(assembly_ids)))
            .group_by(orm.target_categories.c.assembly_id)
            .all()
        )
        return dict(rows)

    def delete(self, item: TargetCategory) -> None:
        self.session.delete(item)

    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        # Expire cached instances so subsequent inserts with the same
        # unique constraint values (assembly_id, name) don't collide.
        self.session.expire_all()
        result = self.session.execute(
            delete(orm.target_categories).where(orm.target_categories.c.assembly_id == assembly_id)
        )
        return result.rowcount  # type: ignore[attr-defined, no-any-return]


def _passes_selection_checks() -> ColumnElement[bool]:
    """The part of "available for selection" that is about the respondent and not their status.

    The one SQL statement of the rule; `Respondent.passes_selection_checks` is
    the same rule on a loaded respondent. The flags are three-way states:
    True=yes, False=no, None=not yet set. Only an explicit False rules someone out.
    """
    return and_(
        or_(orm.respondents.c.eligible == True, orm.respondents.c.eligible.is_(None)),  # noqa: E712
        or_(orm.respondents.c.can_attend == True, orm.respondents.c.can_attend.is_(None)),  # noqa: E712
    )


# The address check value that counts: the decision if there is one, otherwise
# the calculated value. `Respondent.address_check` is the same rule on a loaded
# respondent. Compared as text, so the bound values are the enums' strings.
_effective_address_check = case(
    (
        cast(orm.respondents.c.address_check_decision, String) != "",
        cast(orm.respondents.c.address_check_decision, String),
    ),
    else_=cast(orm.respondents.c.address_check_calc, String),
)


def _available_for_selection(address_check: bool) -> ColumnElement[bool]:
    """Available for selection: in the pool, passing the checks, and - if the address check applies - OK there.

    `Respondent.is_available_for_selection` is the same rule on a loaded respondent.
    """
    conditions = [orm.respondents.c.selection_status == RespondentStatus.POOL, _passes_selection_checks()]
    if address_check:
        conditions.append(_effective_address_check == AddressCheckState.OK.value)
    return and_(*conditions)


_WAITING_FOR_ADDRESS_CHECK = (AddressCheckState.CHECK.value, AddressCheckState.NOT_CHECKED.value)

_address_check_reason_order = case(
    {reason.value: position for position, reason in enumerate(AddressCheckReason)},
    value=cast(orm.respondents.c.address_check_reason, String),
    else_=len(AddressCheckReason),
)


class SqlAlchemyRespondentRepository(SqlAlchemyRepository, RespondentRepository):
    """SQLAlchemy implementation of RespondentRepository."""

    def add(self, item: Respondent) -> None:
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> Respondent | None:
        return self.session.query(Respondent).filter(orm.respondents.c.id == item_id).first()

    def all(self) -> Iterable[Respondent]:
        return self.session.query(Respondent).all()

    def get_by_assembly_id(
        self,
        assembly_id: uuid.UUID,
        status: RespondentStatus | None = None,
        eligible_only: bool = False,
        include_deleted: bool = False,
        address_check: AddressCheckState | None = None,
    ) -> list[Respondent]:
        query = self.session.query(Respondent).filter(orm.respondents.c.assembly_id == assembly_id)

        if status:
            query = query.filter(orm.respondents.c.selection_status == status)
        elif not include_deleted:
            query = query.filter(orm.respondents.c.selection_status != RespondentStatus.DELETED)

        if eligible_only:
            query = query.filter(_passes_selection_checks())

        if address_check is not None:
            query = query.filter(_effective_address_check == address_check.value)

        return query.order_by(orm.respondents.c.created_at.desc()).all()

    def count_by_registration_page(self, assembly_id: uuid.UUID) -> dict[uuid.UUID, int]:
        """Count respondents per registration page for an assembly, in one query."""
        rows = (
            self.session
            .query(
                orm.respondents.c.registration_page_id,
                func.count(orm.respondents.c.id),
            )
            .filter(orm.respondents.c.assembly_id == assembly_id)
            .filter(orm.respondents.c.registration_page_id.isnot(None))
            .group_by(orm.respondents.c.registration_page_id)
            .all()
        )
        return dict(rows)

    def count_by_registration_page_and_status(
        self, assembly_id: uuid.UUID
    ) -> dict[uuid.UUID | None, dict[RespondentStatus, int]]:
        rows = self.session.execute(
            select(
                orm.respondents.c.registration_page_id,
                orm.respondents.c.selection_status,
                func.count().label("cnt"),
            )
            .where(orm.respondents.c.assembly_id == assembly_id)
            .group_by(orm.respondents.c.registration_page_id, orm.respondents.c.selection_status)
        ).all()
        counts: dict[uuid.UUID | None, dict[RespondentStatus, int]] = {}
        for row in rows:
            counts.setdefault(row.registration_page_id, {})[row.selection_status] = row.cnt
        return counts

    def get_by_assembly_id_statuses(
        self,
        assembly_id: uuid.UUID,
        statuses: list[RespondentStatus] | None = None,
        selection_run_id: uuid.UUID | None = None,
    ) -> list[Respondent]:
        query = self.session.query(Respondent).filter(orm.respondents.c.assembly_id == assembly_id)
        if statuses is None:
            query = query.filter(orm.respondents.c.selection_status != RespondentStatus.DELETED)
        else:
            query = query.filter(orm.respondents.c.selection_status.in_(statuses))
        if selection_run_id is not None:
            query = query.filter(orm.respondents.c.selection_run_id == selection_run_id)
        return query.order_by(orm.respondents.c.created_at.asc()).all()

    def count_by_assembly_id(self, assembly_id: uuid.UUID, include_deleted: bool = False) -> int:
        query = self.session.query(Respondent).filter(orm.respondents.c.assembly_id == assembly_id)
        if not include_deleted:
            query = query.filter(orm.respondents.c.selection_status != RespondentStatus.DELETED)
        return query.count()

    def count_by_assembly_ids(self, assembly_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not assembly_ids:
            return {}
        rows = (
            self.session
            .query(orm.respondents.c.assembly_id, func.count(orm.respondents.c.id))
            .filter(orm.respondents.c.assembly_id.in_(list(assembly_ids)))
            .filter(orm.respondents.c.selection_status != RespondentStatus.DELETED)
            .group_by(orm.respondents.c.assembly_id)
            .all()
        )
        return dict(rows)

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
        """Get paginated respondents for an assembly. Returns (respondents, total_count)."""
        query = self.session.query(Respondent).filter(orm.respondents.c.assembly_id == assembly_id)

        if status:
            query = query.filter(orm.respondents.c.selection_status == status)
        elif not include_deleted:
            query = query.filter(orm.respondents.c.selection_status != RespondentStatus.DELETED)

        if selection_run_id is not None:
            query = query.filter(orm.respondents.c.selection_run_id == selection_run_id)

        if eligible_only:
            query = query.filter(_passes_selection_checks())

        if address_check is not None:
            query = query.filter(_effective_address_check == address_check.value)

        total_count = query.count()
        offset = (page - 1) * per_page
        respondents = query.order_by(orm.respondents.c.created_at.desc()).offset(offset).limit(per_page).all()

        return respondents, total_count

    def get_by_external_id(self, assembly_id: uuid.UUID, external_id: str) -> Respondent | None:
        return (
            self.session
            .query(Respondent)
            .filter(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.external_id == external_id,
                )
            )
            .first()
        )

    def get_by_external_ids(self, assembly_id: uuid.UUID, external_ids: list[str]) -> list[Respondent]:
        if not external_ids:
            return []
        return (
            self.session
            .query(Respondent)
            .filter(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.external_id.in_(external_ids),
                )
            )
            .order_by(orm.respondents.c.external_id)
            .all()
        )

    def count_by_address_check(
        self, assembly_id: uuid.UUID, status: RespondentStatus | None = None
    ) -> dict[AddressCheckState, int]:
        value = _effective_address_check.label("value")
        query = select(value, func.count().label("cnt")).where(orm.respondents.c.assembly_id == assembly_id)
        if status:
            query = query.where(orm.respondents.c.selection_status == status)
        else:
            query = query.where(orm.respondents.c.selection_status != RespondentStatus.DELETED)
        rows = self.session.execute(query.group_by(value)).all()
        return {AddressCheckState(row.value): row.cnt for row in rows}

    def get_for_update(self, respondent_id: uuid.UUID) -> Respondent | None:
        # populate_existing reads the row again even when this session already
        # holds the respondent, so a stale copy cannot hide another writer's commit.
        return (
            self.session
            .query(Respondent)
            .filter(orm.respondents.c.id == respondent_id)
            .populate_existing()
            .with_for_update()
            .first()
        )

    def _waiting_for_address_check(self, assembly_id: uuid.UUID) -> Any:
        return self.session.query(Respondent).filter(
            orm.respondents.c.assembly_id == assembly_id,
            orm.respondents.c.selection_status.in_([RespondentStatus.POOL, RespondentStatus.TEST_SUBMISSION]),
            _effective_address_check.in_(_WAITING_FOR_ADDRESS_CHECK),
        )

    def get_waiting_for_address_check(
        self, assembly_id: uuid.UUID, *, limit: int | None = None, offset: int = 0
    ) -> list[Respondent]:
        query = self._waiting_for_address_check(assembly_id).order_by(
            _address_check_reason_order, orm.respondents.c.created_at, orm.respondents.c.id
        )
        waiting: list[Respondent] = query.offset(offset).limit(limit).all()
        return waiting

    def count_waiting_for_address_check(self, assembly_id: uuid.UUID) -> int:
        count: int = self._waiting_for_address_check(assembly_id).count()
        return count

    def get_by_matched_address(self, assembly_id: uuid.UUID, invited_address_id: uuid.UUID) -> list[Respondent]:
        return (
            self.session
            .query(Respondent)
            .filter(
                orm.respondents.c.assembly_id == assembly_id,
                orm.respondents.c.address_check_matched_id == invited_address_id,
                orm.respondents.c.selection_status != RespondentStatus.DELETED,
            )
            .order_by(orm.respondents.c.created_at, orm.respondents.c.id)
            .all()
        )

    def count_available_for_selection(self, assembly_id: uuid.UUID, *, address_check: bool) -> int:
        return (
            self.session
            .query(Respondent)
            .filter(orm.respondents.c.assembly_id == assembly_id, _available_for_selection(address_check))
            .count()
        )

    def count_by_status(self, assembly_id: uuid.UUID) -> dict[RespondentStatus, int]:
        rows = self.session.execute(
            select(orm.respondents.c.selection_status, func.count().label("cnt"))
            .where(orm.respondents.c.assembly_id == assembly_id)
            .group_by(orm.respondents.c.selection_status)
        ).all()
        return {row.selection_status: row.cnt for row in rows}

    def count_by_selection_run(self, assembly_id: uuid.UUID) -> dict[uuid.UUID, int]:
        rows = self.session.execute(
            select(orm.respondents.c.selection_run_id, func.count().label("cnt"))
            .where(
                orm.respondents.c.assembly_id == assembly_id,
                orm.respondents.c.selection_run_id.is_not(None),
            )
            .group_by(orm.respondents.c.selection_run_id)
        ).all()
        return {row.selection_run_id: row.cnt for row in rows}

    def delete(self, item: Respondent) -> None:
        self.session.delete(item)

    def bulk_add(self, items: list[Respondent]) -> None:
        self.session.bulk_save_objects(items)

    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        """Delete all respondents for an assembly."""
        self.session.expire_all()
        result = self.session.execute(delete(orm.respondents).where(orm.respondents.c.assembly_id == assembly_id))
        return result.rowcount  # type: ignore[attr-defined, no-any-return]

    def bulk_mark_as_selected(
        self,
        assembly_id: uuid.UUID,
        external_ids: list[str],
        selection_run_id: uuid.UUID,
        author_id: uuid.UUID,
    ) -> None:
        if not external_ids:
            return
        rows = (
            self.session
            .query(Respondent)
            .filter(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.external_id.in_(external_ids),
                )
            )
            .all()
        )
        for respondent in rows:
            respondent.mark_as_selected(selection_run_id)
            respondent.add_comment(
                text=GENERATED_SELECTION_COMMENT,
                author_id=author_id,
                action=RespondentAction.SELECT,
                selection_run_id=selection_run_id,
            )

    # Both rebuild the object from json_each's rows in their original order:
    # jsonb operators would be shorter, but a jsonb round trip reorders keys,
    # and selection takes its column order from the first respondent's.
    _REMOVE_ATTRIBUTE = text(
        """
        UPDATE respondents SET attributes = (
            SELECT coalesce(json_object_agg(e.key, e.value ORDER BY e.ord), '{}'::json)
            FROM json_each(respondents.attributes) WITH ORDINALITY AS e(key, value, ord)
            WHERE e.key <> :key
        )
        WHERE assembly_id = :assembly_id
          AND selection_status <> :deleted
          AND attributes::jsonb ? :key
        """
    )
    _RENAME_ATTRIBUTE = text(
        """
        UPDATE respondents SET attributes = (
            SELECT json_object_agg(
                CASE WHEN e.key = :old_key THEN :new_key ELSE e.key END, e.value ORDER BY e.ord
            )
            FROM json_each(respondents.attributes) WITH ORDINALITY AS e(key, value, ord)
            WHERE e.key <> :new_key
        )
        WHERE assembly_id = :assembly_id
          AND selection_status <> :deleted
          AND attributes::jsonb ? :old_key
        """
    )

    def _rewrite_attributes(self, statement: TextClause, **params: Any) -> int:
        """Run a set-based attributes rewrite, keeping loaded respondents in step with it.

        Pending changes are flushed first so the statement sees them, and every
        loaded respondent's attributes are expired after, so the next read comes
        from the database rather than a copy the statement has made stale.
        """
        self.session.flush()
        result = self.session.execute(statement, {**params, "deleted": RespondentStatus.DELETED.value})
        for loaded in list(self.session.identity_map.values()):
            if isinstance(loaded, Respondent):
                self.session.expire(loaded, ["attributes"])
        return result.rowcount  # type: ignore[attr-defined, no-any-return]

    def remove_attribute(self, assembly_id: uuid.UUID, key: str) -> int:
        return self._rewrite_attributes(self._REMOVE_ATTRIBUTE, assembly_id=assembly_id, key=key)

    def rename_attribute(self, assembly_id: uuid.UUID, old_key: str, new_key: str) -> int:
        return self._rewrite_attributes(
            self._RENAME_ATTRIBUTE, assembly_id=assembly_id, old_key=old_key, new_key=new_key
        )

    def reset_all_to_pool(self, assembly_id: uuid.UUID, author_id: uuid.UUID, selection_run_id: uuid.UUID) -> int:
        rows = (
            self.session
            .query(Respondent)
            .filter(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.selection_status.notin_([RespondentStatus.POOL, RespondentStatus.DELETED]),
                )
            )
            .all()
        )
        for respondent in rows:
            respondent.reset_to_pool(author_id, selection_run_id)
        return len(rows)

    def get_attribute_columns(self, assembly_id: uuid.UUID) -> list[str]:
        respondent = (
            self.session
            .query(Respondent)
            .filter(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.selection_status != RespondentStatus.DELETED,
                )
            )
            .first()
        )
        if respondent is None or not respondent.attributes:
            return []
        return sorted(respondent.attributes.keys())

    def get_attribute_value_counts(self, assembly_id: uuid.UUID, attribute_name: str) -> dict[str, int]:
        val_col = orm.respondents.c.attributes[attribute_name].as_string().label("val")
        rows = self.session.execute(
            select(val_col, func.count().label("cnt"))
            .where(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.attributes[attribute_name].isnot(None),
                    orm.respondents.c.selection_status.in_(COUNTED_RESPONDENT_STATUSES),
                )
            )
            .group_by(val_col)
        ).all()
        return {row.val: row.cnt for row in rows if row.val is not None}

    def get_attribute_value_counts_by_status(
        self,
        assembly_id: uuid.UUID,
        attribute_name: str,
    ) -> dict[str, dict[RespondentStatus, int]]:
        val_col = orm.respondents.c.attributes[attribute_name].as_string().label("val")
        rows = self.session.execute(
            select(val_col, orm.respondents.c.selection_status, func.count().label("cnt"))
            .where(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.attributes[attribute_name].isnot(None),
                    orm.respondents.c.selection_status != RespondentStatus.DELETED,
                )
            )
            .group_by(val_col, orm.respondents.c.selection_status)
        ).all()
        counts: dict[str, dict[RespondentStatus, int]] = {}
        for row in rows:
            if row.val is None:
                continue
            counts.setdefault(row.val, {})[row.selection_status] = row.cnt
        return counts

    def get_attribute_value_available_counts(
        self, assembly_id: uuid.UUID, attribute_name: str, *, address_check: bool
    ) -> dict[str, int]:
        val_col = orm.respondents.c.attributes[attribute_name].as_string().label("val")
        rows = self.session.execute(
            select(val_col, func.count().label("cnt"))
            .where(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.attributes[attribute_name].isnot(None),
                    _available_for_selection(address_check),
                )
            )
            .group_by(val_col)
        ).all()
        return {row.val: row.cnt for row in rows if row.val is not None}

    def get_attribute_distinct_counts(self, assembly_id: uuid.UUID, attribute_names: list[str]) -> dict[str, int]:
        """One COUNT(DISTINCT ...) per column, all in a single scan of the table.

        The data page asks this about every respondent column at once, so doing
        it a column at a time is a GROUP BY per column - and only the size of
        each result was ever used, never the values.
        """
        if not attribute_names:
            return {}
        # Positional labels: an attribute name is user data and not a safe identifier.
        columns = [
            func.count(distinct(orm.respondents.c.attributes[name].as_string())).label(f"c{index}")
            for index, name in enumerate(attribute_names)
        ]
        row = self.session.execute(
            select(*columns).where(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.selection_status.in_(COUNTED_RESPONDENT_STATUSES),
                )
            )
        ).one()
        return {name: getattr(row, f"c{index}") for index, name in enumerate(attribute_names)}

    def get_selected_attribute_value_counts(self, assembly_id: uuid.UUID, attribute_name: str) -> dict[str, int]:
        val_col = orm.respondents.c.attributes[attribute_name].as_string().label("val")
        rows = self.session.execute(
            select(val_col, func.count().label("cnt"))
            .where(
                and_(
                    orm.respondents.c.assembly_id == assembly_id,
                    orm.respondents.c.attributes[attribute_name].isnot(None),
                    orm.respondents.c.selection_status.in_(SELECTED_RESPONDENT_STATUSES),
                )
            )
            .group_by(val_col)
        ).all()
        return {row.val: row.cnt for row in rows if row.val is not None}


class SqlAlchemyRespondentFieldDefinitionRepository(SqlAlchemyRepository, RespondentFieldDefinitionRepository):
    """SQLAlchemy implementation of RespondentFieldDefinitionRepository."""

    def add(self, item: RespondentFieldDefinition) -> None:
        self.session.add(item)

    def bulk_add(self, items: list[RespondentFieldDefinition]) -> None:
        self.session.add_all(items)

    def get(self, item_id: uuid.UUID) -> RespondentFieldDefinition | None:
        return (
            self.session
            .query(RespondentFieldDefinition)
            .filter(orm.respondent_field_definitions.c.id == item_id)
            .first()
        )

    def all(self) -> Iterable[RespondentFieldDefinition]:
        return self.session.query(RespondentFieldDefinition).all()

    def get_by_assembly_and_key(self, assembly_id: uuid.UUID, field_key: str) -> RespondentFieldDefinition | None:
        return (
            self.session
            .query(RespondentFieldDefinition)
            .filter(
                and_(
                    orm.respondent_field_definitions.c.assembly_id == assembly_id,
                    orm.respondent_field_definitions.c.field_key == field_key,
                )
            )
            .first()
        )

    def list_by_assembly(self, assembly_id: uuid.UUID) -> list[RespondentFieldDefinition]:
        rows = (
            self.session
            .query(RespondentFieldDefinition)
            .filter(orm.respondent_field_definitions.c.assembly_id == assembly_id)
            .all()
        )
        return sorted(rows, key=field_list_order)

    def count_by_assembly_id(self, assembly_id: uuid.UUID) -> int:
        return (
            self.session
            .query(RespondentFieldDefinition)
            .filter(orm.respondent_field_definitions.c.assembly_id == assembly_id)
            .count()
        )

    def delete(self, item: RespondentFieldDefinition) -> None:
        self.session.delete(item)

    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        self.session.expire_all()
        result = self.session.execute(
            delete(orm.respondent_field_definitions).where(
                orm.respondent_field_definitions.c.assembly_id == assembly_id
            )
        )
        return result.rowcount  # type: ignore[attr-defined, no-any-return]


class SqlAlchemyRegistrationContentBlockRepository(SqlAlchemyRepository, RegistrationContentBlockRepository):
    """SQLAlchemy implementation of RegistrationContentBlockRepository."""

    def add(self, item: RegistrationContentBlock) -> None:
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> RegistrationContentBlock | None:
        return (
            self.session.query(RegistrationContentBlock).filter(orm.registration_content_blocks.c.id == item_id).first()
        )

    def all(self) -> Iterable[RegistrationContentBlock]:
        return self.session.query(RegistrationContentBlock).all()

    def list_by_assembly(self, assembly_id: uuid.UUID) -> list[RegistrationContentBlock]:
        return list(
            self.session
            .query(RegistrationContentBlock)
            .filter(orm.registration_content_blocks.c.assembly_id == assembly_id)
            .order_by(orm.registration_content_blocks.c.sort_order, orm.registration_content_blocks.c.id)
            .all()
        )

    def delete(self, item: RegistrationContentBlock) -> None:
        self.session.delete(item)


class SqlAlchemyInvitedAddressRepository(SqlAlchemyRepository, InvitedAddressRepository):
    """SQLAlchemy implementation of InvitedAddressRepository."""

    def add(self, item: InvitedAddress) -> None:
        self.session.add(item)

    def bulk_add(self, items: list[InvitedAddress]) -> None:
        # A list runs to tens of thousands of rows, so this is a Core INSERT of
        # plain dicts rather than add_all, as for the mapping entries below.
        if not items:
            return
        rows = [
            {
                "id": item.id,
                "assembly_id": item.assembly_id,
                "postcode_key": item.postcode_key,
                "postcode": item.postcode,
                "lines": item.lines,
                "created_at": item.created_at,
                "number_parts": item.number_parts,
                "word_starts": item.word_starts,
            }
            for item in items
        ]
        for start in range(0, len(rows), _MAPPING_INSERT_CHUNK):
            self.session.execute(insert(orm.invited_addresses), rows[start : start + _MAPPING_INSERT_CHUNK])

    def get(self, item_id: uuid.UUID) -> InvitedAddress | None:
        return self.session.query(InvitedAddress).filter(orm.invited_addresses.c.id == item_id).first()

    def all(self) -> Iterable[InvitedAddress]:
        return self.session.query(InvitedAddress).all()

    def delete_many(self, item_ids: Collection[uuid.UUID]) -> int:
        ids = list(item_ids)
        if not ids:
            return 0
        # The foreign key empties respondents.address_check_matched_id in the
        # database, so anything already loaded has to be read again - after
        # a flush, so that no change waiting in the session is thrown away.
        self.session.flush()
        self.session.expire_all()
        deleted = 0
        for start in range(0, len(ids), _MAPPING_INSERT_CHUNK):
            result = self.session.execute(
                delete(orm.invited_addresses).where(
                    orm.invited_addresses.c.id.in_(ids[start : start + _MAPPING_INSERT_CHUNK])
                )
            )
            deleted += result.rowcount or 0  # type: ignore[attr-defined]
        return deleted

    def delete_all_for_assembly(self, assembly_id: uuid.UUID) -> int:
        self.session.flush()
        self.session.expire_all()
        result = self.session.execute(
            delete(orm.invited_addresses).where(orm.invited_addresses.c.assembly_id == assembly_id)
        )
        return result.rowcount or 0  # type: ignore[attr-defined]

    def count_for_assembly(self, assembly_id: uuid.UUID) -> int:
        return self.session.query(InvitedAddress).filter(orm.invited_addresses.c.assembly_id == assembly_id).count()

    def get_by_postcode_keys(self, assembly_id: uuid.UUID, postcode_keys: Collection[str]) -> list[InvitedAddress]:
        keys = sorted(key for key in set(postcode_keys) if key)
        found: list[InvitedAddress] = []
        # In chunks, as a statement can only carry so many values. The keys are
        # sorted, so the chunks come back in the order of the whole.
        for start in range(0, len(keys), _MAPPING_INSERT_CHUNK):
            found.extend(
                self.session
                .query(InvitedAddress)
                .filter(
                    orm.invited_addresses.c.assembly_id == assembly_id,
                    orm.invited_addresses.c.postcode_key.in_(keys[start : start + _MAPPING_INSERT_CHUNK]),
                )
                .order_by(
                    orm.invited_addresses.c.postcode_key,
                    orm.invited_addresses.c.created_at,
                    orm.invited_addresses.c.id,
                )
                .all()
            )
        return found

    def get_sharing_search_keys(
        self,
        assembly_id: uuid.UUID,
        *,
        number_parts: Collection[str],
        word_starts: Collection[str],
        away_from_postcode_key: str,
        limit: int,
    ) -> list[InvitedAddress]:
        table = orm.invited_addresses.c
        column, typed = (table.number_parts, number_parts) if number_parts else (table.word_starts, word_starts)
        if not typed:
            return []

        def strings(keys: Collection[str]) -> Any:
            return cast(sorted(keys), ARRAY(String))

        query = self.session.query(InvitedAddress).filter(
            table.assembly_id == assembly_id, column.overlap(strings(typed))
        )
        order: list[Any] = []
        if number_parts:
            order.append(table.number_parts.contains(strings(number_parts)).desc())
        if word_starts:
            shared = [cast(table.word_starts.contains(strings([start])), Integer) for start in sorted(word_starts)]
            order.append(sum(shared[1:], shared[0]).desc())
        here = away_from_postcode_key
        if here:
            query = query.filter(table.postcode_key != here)
            # How many characters the postcode key starts with that the typed one does too.
            starts = ((func.left(table.postcode_key, n) == here[:n], n) for n in range(len(here), 0, -1))
            order.append(case(*starts, else_=0).desc())
        found: list[InvitedAddress] = (
            query.order_by(*order, table.postcode_key, table.created_at, table.id).limit(limit).all()
        )
        return found

    def list_for_assembly(self, assembly_id: uuid.UUID) -> list[InvitedAddress]:
        return (
            self.session
            .query(InvitedAddress)
            .filter(orm.invited_addresses.c.assembly_id == assembly_id)
            .order_by(
                orm.invited_addresses.c.postcode_key, orm.invited_addresses.c.created_at, orm.invited_addresses.c.id
            )
            .all()
        )


# Rows per INSERT statement when loading a mapping table; keeps each statement's
# parameter list a sane size without making a 220k-row upload thousands of round trips.
_MAPPING_INSERT_CHUNK = 5_000


class SqlAlchemyRespondentFieldMappingEntryRepository(SqlAlchemyRepository, RespondentFieldMappingEntryRepository):
    """SQLAlchemy implementation of RespondentFieldMappingEntryRepository."""

    def add(self, item: RespondentFieldMappingEntry) -> None:
        self.session.add(item)

    def bulk_add(self, items: list[RespondentFieldMappingEntry]) -> None:
        # A lookup table can run to hundreds of thousands of rows, so this is a
        # Core INSERT of plain dicts rather than add_all: nothing is tracked in
        # the identity map and Postgres receives one multi-row statement per
        # chunk. The entries are never read back through the session here.
        if not items:
            return
        rows = [
            {"id": item.id, "field_id": item.field_id, "lookup_key": item.lookup_key, "output_value": item.output_value}
            for item in items
        ]
        for start in range(0, len(rows), _MAPPING_INSERT_CHUNK):
            self.session.execute(
                insert(orm.respondent_field_mapping_entries), rows[start : start + _MAPPING_INSERT_CHUNK]
            )

    def get(self, item_id: uuid.UUID) -> RespondentFieldMappingEntry | None:
        return (
            self.session
            .query(RespondentFieldMappingEntry)
            .filter(orm.respondent_field_mapping_entries.c.id == item_id)
            .first()
        )

    def all(self) -> Iterable[RespondentFieldMappingEntry]:
        return self.session.query(RespondentFieldMappingEntry).all()

    def get_many(self, field_id: uuid.UUID, lookup_keys: list[str]) -> list[RespondentFieldMappingEntry]:
        if not lookup_keys:
            return []
        return (
            self.session
            .query(RespondentFieldMappingEntry)
            .filter(
                and_(
                    orm.respondent_field_mapping_entries.c.field_id == field_id,
                    orm.respondent_field_mapping_entries.c.lookup_key.in_(lookup_keys),
                )
            )
            .all()
        )

    def list_for_field(self, field_id: uuid.UUID, limit: int | None = None) -> list[RespondentFieldMappingEntry]:
        query = (
            self.session
            .query(RespondentFieldMappingEntry)
            .filter(orm.respondent_field_mapping_entries.c.field_id == field_id)
            .order_by(orm.respondent_field_mapping_entries.c.lookup_key)
        )
        if limit is not None:
            query = query.limit(limit)
        return query.all()

    def count_for_field(self, field_id: uuid.UUID) -> int:
        return (
            self.session
            .query(RespondentFieldMappingEntry)
            .filter(orm.respondent_field_mapping_entries.c.field_id == field_id)
            .count()
        )

    def delete_all_for_field(self, field_id: uuid.UUID) -> int:
        self.session.expire_all()
        result = self.session.execute(
            delete(orm.respondent_field_mapping_entries).where(
                orm.respondent_field_mapping_entries.c.field_id == field_id
            )
        )
        return result.rowcount  # type: ignore[attr-defined, no-any-return]


class SqlAlchemyEmailTemplateRepository(SqlAlchemyRepository, EmailTemplateRepository):
    """SQLAlchemy implementation of EmailTemplateRepository."""

    def add(self, item: EmailTemplate) -> None:
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> EmailTemplate | None:
        return self.session.query(EmailTemplate).filter_by(id=item_id).first()

    def all(self) -> Iterable[EmailTemplate]:
        return self.session.query(EmailTemplate).all()

    def list_by_assembly(self, assembly_id: uuid.UUID) -> list[EmailTemplate]:
        return (
            self.session
            .query(EmailTemplate)
            .filter(orm.email_templates.c.assembly_id == assembly_id)
            .order_by(orm.email_templates.c.created_at)
            .all()
        )

    def delete(self, item: EmailTemplate) -> None:
        self.session.delete(item)


class SqlAlchemyRespondentEmailSendRecordRepository(SqlAlchemyRepository, RespondentEmailSendRecordRepository):
    """SQLAlchemy implementation of RespondentEmailSendRecordRepository."""

    def add(self, item: RespondentEmailSendRecord) -> None:
        self.session.add(item)

    def get(self, item_id: uuid.UUID) -> RespondentEmailSendRecord | None:
        return self.session.query(RespondentEmailSendRecord).filter_by(id=item_id).first()

    def all(self) -> Iterable[RespondentEmailSendRecord]:
        return self.session.query(RespondentEmailSendRecord).all()

    def list_by_respondent(self, respondent_id: uuid.UUID) -> list[RespondentEmailSendRecord]:
        return (
            self.session
            .query(RespondentEmailSendRecord)
            .filter(orm.respondent_email_send_records.c.respondent_id == respondent_id)
            .order_by(orm.respondent_email_send_records.c.created_at)
            .all()
        )
