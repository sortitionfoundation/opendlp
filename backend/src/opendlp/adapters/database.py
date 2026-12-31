"""ABOUTME: Database connection setup and imperative mapping for OpenDLP
ABOUTME: Configures SQLAlchemy sessions and maps domain objects to tables"""

from sqlalchemy import create_engine
from sqlalchemy.orm import clear_mappers as sqla_clear_mappers
from sqlalchemy.orm import relationship, sessionmaker

from opendlp.adapters import orm
from opendlp.config import bool_environ_get, get_db_uri
from opendlp.domain import (
    activity_log,
    address_check,
    assembly,
    assembly_csv,
    assembly_export_gsheet,
    email_confirmation,
    email_send_record,
    email_template,
    password_reset,
    registration_content_block,
    registration_document,
    registration_image,
    registration_page,
    respondent_field_schema,
    respondents,
    selection_settings,
    targets,
    totp_attempts,
    two_factor_audit,
    user_backup_codes,
    user_invites,
    user_signup_surveys,
    users,
)


class DatabaseError(Exception):
    """Base exception for database-related errors."""


def create_session_factory(database_url: str = "", echo: bool = False) -> sessionmaker:
    """Create a SQLAlchemy session factory with proper configuration."""
    database_url = database_url or get_db_uri()
    echo = bool_environ_get("DB_ECHO") or echo
    extra_args: dict[str, object] = {}
    if database_url.startswith("postgresql://"):
        # Sized for 8 connection-opening processes (5 celery workers + beat +
        # 2 gunicorn workers) against postgres max_connections=100. Worst-case
        # burst is 8 * (3 + 7) = 80, leaving headroom for psql/admin.
        extra_args = {
            "pool_pre_ping": True,  # Verify connections before use
            "pool_recycle": 3600,  # Recycle connections after 1 hour
            "pool_size": 3,
            "max_overflow": 7,
            # Fail fast when the pool is exhausted instead of the default 30s
            # wait, which matches the gunicorn worker timeout exactly and so
            # turns pool starvation into an unexplained worker kill.
            "pool_timeout": 10,
            "connect_args": {
                "connect_timeout": 10,
                # TCP keepalives turn a silently dropped connection (e.g. a
                # dead peer behind the docker bridge) into a prompt error;
                # without them, libpq blocks in C code until the kernel gives
                # up (~15 min), where even gunicorn's SIGABRT can't run
                # Python-level handlers - the worker dies to SIGKILL with no
                # traceback. Dead peer detected after 30 + 3*10 seconds.
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
                # Per-statement and lock-wait ceilings, converting a stuck
                # query or lock contention into a logged error naming the
                # statement. Statements are short everywhere (long work like
                # the solver runs between transactions, not inside one), but
                # some web paths legitimately hold an open transaction across
                # an external call, hence the generous idle bound. Alembic
                # builds its own engine, so migrations are unaffected.
                "options": (
                    "-c statement_timeout=30000 -c lock_timeout=10000 -c idle_in_transaction_session_timeout=300000"
                ),
            },
        }
    engine = create_engine(database_url, echo=echo, **extra_args)

    return sessionmaker(bind=engine, expire_on_commit=False)


# Track if mappers have been started
_mappers_started = False


def start_mappers() -> None:
    """Start imperative mapping between domain objects and database tables.

    This function must be called before using any domain objects with SQLAlchemy.
    The mapping is done imperatively to keep domain objects independent of SQLAlchemy.
    """
    global _mappers_started

    if _mappers_started:
        return

    try:
        # Map User domain object to users table
        orm.mapper_registry.map_imperatively(
            users.User,
            orm.users,
            properties={
                "assembly_roles": relationship(
                    users.UserAssemblyRole,
                    back_populates="user",
                    cascade="all, delete-orphan",
                ),
            },
        )

        # Map UserAssemblyRole domain object to user_assembly_roles table
        orm.mapper_registry.map_imperatively(
            users.UserAssemblyRole,
            orm.user_assembly_roles,
            properties={
                "user": relationship(
                    users.User,
                    back_populates="assembly_roles",
                ),
            },
        )

        # Map Assembly domain object to assemblies table
        orm.mapper_registry.map_imperatively(
            assembly.Assembly,
            orm.assemblies,
            properties={
                "gsheet": relationship(
                    assembly.AssemblyGSheet,
                    back_populates="assembly",
                    cascade="all, delete-orphan",
                    uselist=False,  # Makes this a one-to-one relationship
                ),
                "csv": relationship(
                    assembly_csv.AssemblyCSV,
                    back_populates="assembly",
                    cascade="all, delete-orphan",
                    uselist=False,  # Makes this a one-to-one relationship
                ),
                "selection_settings": relationship(
                    selection_settings.SelectionSettings,
                    back_populates="assembly",
                    cascade="all, delete-orphan",
                    uselist=False,
                ),
                "address_check": relationship(
                    address_check.AddressCheckSettings,
                    back_populates="assembly",
                    cascade="all, delete-orphan",
                    uselist=False,
                ),
                "target_categories": relationship(
                    targets.TargetCategory,
                    cascade="all, delete-orphan",
                    order_by=orm.target_categories.c.sort_order,
                ),
                "respondents": relationship(
                    respondents.Respondent,
                    cascade="all, delete-orphan",
                    order_by=orm.respondents.c.created_at.desc(),
                ),
            },
        )

        # Map UserInvite domain object to user_invites table
        orm.mapper_registry.map_imperatively(user_invites.UserInvite, orm.user_invites)

        # Map UserSignupSurvey domain object to user_signup_surveys table
        orm.mapper_registry.map_imperatively(user_signup_surveys.UserSignupSurvey, orm.user_signup_surveys)

        # Map PasswordResetToken domain object to password_reset_tokens table
        orm.mapper_registry.map_imperatively(password_reset.PasswordResetToken, orm.password_reset_tokens)

        # Map EmailConfirmationToken domain object to email_confirmation_tokens table
        orm.mapper_registry.map_imperatively(email_confirmation.EmailConfirmationToken, orm.email_confirmation_tokens)

        # Map AssemblyGSheet domain object to assembly_gsheets table
        orm.mapper_registry.map_imperatively(
            assembly.AssemblyGSheet,
            orm.assembly_gsheets,
            properties={
                "assembly": relationship(
                    assembly.Assembly,
                    back_populates="gsheet",
                ),
            },
        )

        # Map AssemblyCSV domain object to assembly_csv table
        orm.mapper_registry.map_imperatively(
            assembly_csv.AssemblyCSV,
            orm.assembly_csv,
            properties={
                "assembly": relationship(
                    assembly.Assembly,
                    back_populates="csv",
                ),
            },
        )

        # Map SelectionSettings domain object to selection_settings table
        orm.mapper_registry.map_imperatively(
            selection_settings.SelectionSettings,
            orm.selection_settings,
            properties={
                "assembly": relationship(
                    assembly.Assembly,
                    back_populates="selection_settings",
                ),
            },
        )

        # Map AddressCheckSettings domain object to address_check_settings table
        orm.mapper_registry.map_imperatively(
            address_check.AddressCheckSettings,
            orm.address_check_settings,
            properties={
                "assembly": relationship(
                    assembly.Assembly,
                    back_populates="address_check",
                ),
            },
        )

        # Map InvitedAddress independently - read in bulk through its repository,
        # never through an Assembly relationship.
        orm.mapper_registry.map_imperatively(address_check.InvitedAddress, orm.invited_addresses)

        orm.mapper_registry.map_imperatively(activity_log.ActivityLogEntry, orm.activity_log_entries)

        # Map SelectionRunRecord domain object to selection_run_records table
        orm.mapper_registry.map_imperatively(assembly.SelectionRunRecord, orm.selection_run_records)

        # Map UserBackupCode domain object to user_backup_codes table
        orm.mapper_registry.map_imperatively(user_backup_codes.UserBackupCode, orm.user_backup_codes)

        # Map TwoFactorAuditLog domain object to two_factor_audit_log table
        orm.mapper_registry.map_imperatively(two_factor_audit.TwoFactorAuditLog, orm.two_factor_audit_log)

        # Map TotpVerificationAttempt domain object to totp_verification_attempts table
        orm.mapper_registry.map_imperatively(totp_attempts.TotpVerificationAttempt, orm.totp_verification_attempts)

        # Map TargetCategory domain object to target_categories table
        orm.mapper_registry.map_imperatively(
            targets.TargetCategory,
            orm.target_categories,
        )

        # Map Respondent domain object to respondents table
        orm.mapper_registry.map_imperatively(
            respondents.Respondent,
            orm.respondents,
        )

        # Map RespondentFieldDefinition domain object to respondent_field_definitions table.
        orm.mapper_registry.map_imperatively(
            respondent_field_schema.RespondentFieldDefinition,
            orm.respondent_field_definitions,
        )

        # Map RespondentFieldMappingEntry independently — no ORM relationship;
        # the derivation service resolves entries via field_id.
        orm.mapper_registry.map_imperatively(
            respondent_field_schema.RespondentFieldMappingEntry,
            orm.respondent_field_mapping_entries,
        )

        orm.mapper_registry.map_imperatively(
            registration_content_block.RegistrationContentBlock,
            orm.registration_content_blocks,
        )

        # Map RegistrationPage and RegistrationPageHtml domain objects. These are
        # mapped independently - the service layer resolves page <-> source via
        # source_type rather than an ORM relationship.
        # Map AssemblyExportGSheet independently - accessed via its
        # repository rather than an Assembly ORM relationship.
        orm.mapper_registry.map_imperatively(assembly_export_gsheet.AssemblyExportGSheet, orm.assembly_export_gsheets)

        orm.mapper_registry.map_imperatively(registration_page.RegistrationPage, orm.registration_pages)
        orm.mapper_registry.map_imperatively(registration_page.RegistrationPageHtml, orm.registration_page_html_sources)
        orm.mapper_registry.map_imperatively(registration_image.RegistrationImage, orm.registration_images)
        orm.mapper_registry.map_imperatively(registration_document.RegistrationDocument, orm.registration_documents)

        # Map EmailTemplate and RespondentEmailSendRecord domain objects. Mapped
        # independently - no ORM relationship; the service layer resolves links.
        orm.mapper_registry.map_imperatively(email_template.EmailTemplate, orm.email_templates)
        orm.mapper_registry.map_imperatively(
            email_send_record.RespondentEmailSendRecord, orm.respondent_email_send_records
        )

        _mappers_started = True

    except Exception as e:  # pragma: no cover
        raise DatabaseError(f"Failed to start mappers: {e}") from e


def clear_mappers() -> None:
    sqla_clear_mappers()

    global _mappers_started
    _mappers_started = False
