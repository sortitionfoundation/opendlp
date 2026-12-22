"""ABOUTME: SQLAlchemy table definitions and imperative mapping for OpenDLP
ABOUTME: Defines database schema with proper relationships, indexes, and JSON columns"""

import dataclasses
import json
import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import Any

import structlog
from sortition_algorithms.utils import RunReport
from sqlalchemy import (
    TIMESTAMP,
    BigInteger,
    Boolean,
    Column,
    Date,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSON
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.orm import registry

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckDecision, AddressCheckReason
from opendlp.domain.email_send_record import EmailSendOutcome
from opendlp.domain.registration_page import RegistrationPageActivity, RegistrationPageSource, RegistrationPageStatus
from opendlp.domain.respondent_field_schema import (
    ChoiceOption,
    DerivationType,
    FieldOnRegistrationPage,
    FieldType,
)
from opendlp.domain.respondents import RespondentComment
from opendlp.domain.targets import TargetValue
from opendlp.domain.users import MAX_NAME_LENGTH
from opendlp.domain.value_objects import (
    AssemblyRole,
    AssemblyStatus,
    ContentStyle,
    DataSource,
    GlobalRole,
    GSheetExportKind,
    RespondentSourceType,
    RespondentsSource,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
    TargetsSource,
)


def aware_utcnow() -> datetime:  # pragma: no cover
    return datetime.now(UTC)


class EnumAsString(TypeDecorator):
    """Custom type for storing Python Enums as strings."""

    impl = String
    cache_ok = True

    def __init__(self, enum_class: type[Enum], *args: Any, **kwargs: Any) -> None:
        self.enum_class = enum_class
        super().__init__(*args, **kwargs)

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:  # pragma: no cover
            return value
        return value.value if hasattr(value, "value") else str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:  # pragma: no cover
            return value
        return self.enum_class(value)


class TZAwareDatetime(TypeDecorator):
    """Custom type for timezone-aware datetime objects."""

    impl = TIMESTAMP
    cache_ok = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Ensure timezone=True for PostgreSQL
        kwargs.setdefault("timezone", True)
        super().__init__(*args, **kwargs)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return value

        # If the datetime is naive, assume it's UTC and make it aware
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=UTC)

        return value  # type: ignore[no-any-return]


class RunReportJSON(TypeDecorator):
    """Custom type for storing RunReport objects as JSON using cattrs."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        """Convert RunReport object to JSON string for storage."""
        if value is None:
            return None

        if isinstance(value, RunReport):
            # Unstructure the RunReport to a dict and convert to JSON string
            unstructured = value.serialize()
            return json.dumps(unstructured)
        raise TypeError(f"Expected RunReport or None, got {type(value)}")

    def process_result_value(self, value: Any, dialect: Dialect) -> RunReport | None:
        """Convert JSON string back to RunReport object."""
        if value is None:
            return None

        if isinstance(value, str):
            try:
                # Parse JSON string and structure back to RunReport
                unstructured = json.loads(value)
                return RunReport.deserialize(unstructured)
            except Exception:
                # If deserialization fails, just return empty RunReport
                # The JSON is still stored in the database, but we can't reconstruct the RunReport
                return RunReport()
        else:
            try:
                # Already a dict (shouldn't happen with JSON type, but handle it)
                return RunReport.deserialize(value)
            except Exception:
                return RunReport()


logger = structlog.get_logger(__name__)

_TARGET_VALUE_FIELDS = {f.name for f in dataclasses.fields(TargetValue)}


class TargetValueListJSON(TypeDecorator):
    """Custom type for storing list of TargetValue dataclasses as JSON"""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        """Convert list of TargetValue to JSON for storage"""
        if value is None:
            return []

        if isinstance(value, list):
            dict_list = []
            for v in value:
                if isinstance(v, TargetValue):
                    d = vars(v).copy()
                    # Convert UUID to string
                    if isinstance(d.get("value_id"), uuid.UUID):
                        d["value_id"] = str(d["value_id"])
                    dict_list.append(d)
                else:
                    dict_list.append(v)
            return dict_list
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> list[Any]:
        """Convert JSON back to list of TargetValue dataclasses"""
        if not value:
            return []

        result = []
        for item in value:
            if isinstance(item, dict):
                # Convert UUID string back to UUID
                if "value_id" in item and isinstance(item["value_id"], str):
                    item["value_id"] = uuid.UUID(item["value_id"])
                # Rows written before a field was removed still carry it, and
                # TargetValue(**item) raises TypeError on any unknown key - which
                # would fail the whole category, not just the offending value.
                kwargs = {k: v for k, v in item.items() if k in _TARGET_VALUE_FIELDS}
                dropped = sorted(set(item) - _TARGET_VALUE_FIELDS)
                if dropped:
                    # Names only, never values: a comment could hold personal data.
                    logger.debug("target_value_unknown_keys_dropped", keys=dropped)
                result.append(TargetValue(**kwargs))
            else:
                result.append(item)
        return result


class RespondentCommentListJSON(TypeDecorator):
    """Custom type for storing a list of RespondentComment dataclasses as JSON."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return []
        if isinstance(value, list):
            return [c.to_dict() if isinstance(c, RespondentComment) else c for c in value]
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> list[RespondentComment]:
        if not value:
            return []
        return [RespondentComment.from_dict(item) if isinstance(item, dict) else item for item in value]


class RegistrationPageActivityListJSON(TypeDecorator):
    """Custom type for storing a list of RegistrationPageActivity dataclasses as JSON."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return []
        if isinstance(value, list):
            return [a.to_dict() if isinstance(a, RegistrationPageActivity) else a for a in value]
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> list[RegistrationPageActivity]:
        if not value:
            return []
        return [RegistrationPageActivity.from_dict(item) if isinstance(item, dict) else item for item in value]


class ChoiceOptionListJSON(TypeDecorator):
    """Custom type for storing a list of ChoiceOption dataclasses as JSON."""

    impl = JSON
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, list):
            return [o.to_dict() if isinstance(o, ChoiceOption) else o for o in value]
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> list[ChoiceOption] | None:
        if value is None:
            return None
        if not value:
            return None
        return [ChoiceOption.from_dict(item) if isinstance(item, dict) else item for item in value]


# Create a registry for imperative mapping
mapper_registry = registry()
metadata = mapper_registry.metadata

# Users table
users = Table(
    "users",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("email", String(255), nullable=False, index=True, unique=True),
    Column("first_name", String(MAX_NAME_LENGTH), nullable=False, default=""),
    Column("last_name", String(MAX_NAME_LENGTH), nullable=False, default=""),
    Column("password_hash", String(255), nullable=True),
    Column("oauth_provider", String(50), nullable=True),
    Column("oauth_id", String(255), nullable=True),
    Column("global_role", EnumAsString(GlobalRole, 50), nullable=False),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("is_active", Boolean, nullable=False, default=True),
    # What the user agreed to at sign-up, when, and which version of each document
    Column("user_data_agreement_agreed_at", TZAwareDatetime(), nullable=True),
    Column("user_data_agreement_version", String(50), nullable=True),
    Column("terms_agreed_at", TZAwareDatetime(), nullable=True),
    Column("terms_version", String(50), nullable=True),
    # Two-factor authentication fields
    Column("totp_secret_encrypted", String(255), nullable=True),
    Column("totp_enabled", Boolean, nullable=False, default=False),
    Column("totp_enabled_at", TZAwareDatetime(), nullable=True),
    # Email confirmation field
    Column("email_confirmed_at", TZAwareDatetime(), nullable=True),
    # Sessions and remember-me cookies issued before this time are rejected
    Column("sessions_invalidated_at", TZAwareDatetime(), nullable=True),
    Index("ix_users_oauth_provider_id", "oauth_provider", "oauth_id"),
)

# Assemblies table
assemblies = Table(
    "assemblies",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("title", String(255), nullable=False),
    Column("question", Text, nullable=False, default=""),
    Column("first_assembly_date", Date, nullable=True),
    Column("number_to_select", Integer, nullable=False, default=0),
    Column("status", EnumAsString(AssemblyStatus, 50), index=True, nullable=False),
    Column("created_at", TZAwareDatetime(), index=True, nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("reply_to_name", String(255), nullable=False, server_default=""),
    Column("reply_to_email", String(255), nullable=False, server_default=""),
    # Who created this assembly. SET NULL rather than CASCADE: deleting a user
    # must never delete their assemblies. Nullable because assemblies created
    # before this column existed have no recorded creator, and inventing one
    # would be worse than an honest NULL.
    Column(
        "created_by_user_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    ),
    Column("questions_updated_at", TZAwareDatetime(), nullable=True),
    # Where the organiser said the data is managed; "" means not yet said.
    Column("data_source", EnumAsString(DataSource, 20), nullable=False, server_default=""),
    Column("targets_source", EnumAsString(TargetsSource, 20), nullable=False, server_default=""),
    Column("respondents_source", EnumAsString(RespondentsSource, 20), nullable=False, server_default=""),
    # Off until the organiser asks for more than one registration page.
    Column("allow_multiple_registration_pages", Boolean, nullable=False, default=False, server_default=text("false")),
    # JSON column for flexible assembly configuration
    Column("config", JSON, nullable=True),
)

# User assembly roles table - many-to-many relationship
user_assembly_roles = Table(
    "user_assembly_roles",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    ),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    ),
    Column("role", EnumAsString(AssemblyRole, 50), nullable=False),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Index("ix_user_assembly_roles_user_assembly", "user_id", "assembly_id"),
)

# User invites table
user_invites = Table(
    "user_invites",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column("code", String(50), nullable=False, index=True, unique=True),
    Column("global_role", EnumAsString(GlobalRole, 50), nullable=False),
    Column(
        "created_by", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("expires_at", TZAwareDatetime(), nullable=False, index=True),
    Column(
        "used_by", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    ),
    Column("used_at", TZAwareDatetime(), nullable=True),
    Column("email", String(255), nullable=True, default=""),
)

# Signup survey answers table - one optional record per user
user_signup_surveys = Table(
    "user_signup_surveys",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        unique=True,
    ),
    Column("answers", JSON, nullable=False, default=dict),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)

# Password reset tokens table
password_reset_tokens = Table(
    "password_reset_tokens",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("token", String(100), nullable=False, index=True, unique=True),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow, index=True),
    Column("expires_at", TZAwareDatetime(), nullable=False, index=True),
    Column("used_at", TZAwareDatetime(), nullable=True),
)

# Email confirmation tokens table
email_confirmation_tokens = Table(
    "email_confirmation_tokens",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("token", String(100), nullable=False, index=True, unique=True),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow, index=True),
    Column("expires_at", TZAwareDatetime(), nullable=False, index=True),
    Column("used_at", TZAwareDatetime(), nullable=True),
)

# Selection settings table — shared selection algorithm config for all data sources
selection_settings = Table(
    "selection_settings",
    metadata,
    Column("selection_settings_id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("id_column", String(100), nullable=False, default="external_id"),
    Column("check_same_address", Boolean, nullable=False, default=True),
    Column("check_same_address_cols", JSON, nullable=False, default=list),
    Column("columns_to_keep", JSON, nullable=False, default=list),
    Column("selection_algorithm", String(50), nullable=False, default="maximin"),
)

# Assembly GSheets table
assembly_gsheets = Table(
    "assembly_gsheets",
    metadata,
    Column("assembly_gsheet_id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("url", String(500), nullable=False),
    Column("select_registrants_tab", String(100), nullable=False, default="Respondents"),
    Column("select_targets_tab", String(100), nullable=False, default="Categories"),
    Column("replace_registrants_tab", String(100), nullable=False, default="Remaining"),
    Column("replace_targets_tab", String(100), nullable=False, default="Replacement Categories"),
    Column("already_selected_tab", String(100), nullable=False, default="Selected"),
    Column("generate_remaining_tab", Boolean, nullable=False, default=True),
)

# Assembly CSV table
assembly_csv = Table(
    "assembly_csv",
    metadata,
    Column("assembly_csv_id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        unique=True,  # One-to-one relationship
    ),
    Column("last_import_filename", String(500), nullable=False, default=""),
    Column("last_import_timestamp", TZAwareDatetime(), nullable=True),
    Column("csv_id_column", String(100), nullable=False, default="external_id"),
    Column("settings_confirmed", Boolean, nullable=False, default=False),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)

# Assembly respondent export Google Sheet table
assembly_export_gsheets = Table(
    "assembly_export_gsheets",
    metadata,
    Column("assembly_export_gsheet_id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("export_kind", EnumAsString(GSheetExportKind, 50), nullable=False),
    Column("url", String(500), nullable=False, default=""),
    Column("worksheet_name", String(100), nullable=False, default=""),
    Column("spreadsheet_title", String(500), nullable=False, default=""),
    Column("worksheet_url", String(500), nullable=False, default=""),
    Column("auto_export", Boolean, nullable=False, default=False, server_default=text("false")),
    Column("auto_export_status_filter", String(50), nullable=False, default="", server_default=""),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    # One export sheet per assembly per kind.
    UniqueConstraint("assembly_id", "export_kind", name="uq_assembly_export_gsheets_assembly_kind"),
)

# Selection run records table
selection_run_records = Table(
    "selection_run_records",
    metadata,
    Column("task_id", PostgresUUID(as_uuid=True), primary_key=True),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("status", EnumAsString(SelectionRunStatus, 50), nullable=False, index=True),
    Column("task_type", EnumAsString(SelectionTaskType, 50), nullable=False, index=True),
    Column("celery_task_id", String(50), nullable=False, index=True),
    Column("log_messages", JSON, nullable=False, default=list),
    Column("settings_used", JSON, nullable=False, default=dict),
    Column("error_message", Text, nullable=False, default=""),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow, index=True),
    Column("completed_at", TZAwareDatetime(), nullable=True),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    ),
    Column("comment", Text, nullable=False, default=""),
    Column("selected_ids", JSON, nullable=True),
    Column("run_report", RunReportJSON(), nullable=True),
    Column("remaining_ids", JSON, nullable=True),
    Column("progress", JSON, nullable=True),
    Column("targets_used", JSON, nullable=False, default=list),
)

# User backup codes table for 2FA recovery
user_backup_codes = Table(
    "user_backup_codes",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("code_hash", String(255), nullable=False),
    Column("used_at", TZAwareDatetime(), nullable=True),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)

# TOTP verification attempts table for rate limiting
totp_verification_attempts = Table(
    "totp_verification_attempts",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("attempted_at", TZAwareDatetime(), nullable=False, default=aware_utcnow, index=True),
    Column("success", Boolean, nullable=False),
)

# Two-factor authentication audit log table
two_factor_audit_log = Table(
    "two_factor_audit_log",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    ),
    Column("action", String(50), nullable=False),
    Column("performed_by", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    Column("timestamp", TZAwareDatetime(), nullable=False, default=aware_utcnow, index=True),
    Column("metadata", JSON, nullable=True),
)

# Target categories table
target_categories = Table(
    "target_categories",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("name", String(255), nullable=False),
    Column("comment", Text, nullable=False, server_default="", default=""),
    Column("source_url", Text, nullable=False, server_default="", default=""),
    Column("sort_order", Integer, nullable=False, default=0),
    Column("values", TargetValueListJSON, nullable=False, default=list),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Index("ix_target_categories_assembly_sort", "assembly_id", "sort_order"),
    # Ensure target category names are unique per assembly
    Index("ix_target_categories_assembly_name", "assembly_id", "name", unique=True),
)

# What happened to each project, who did it, and the comments people leave.
# See docs/activity-log.md.
activity_log_entries = Table(
    "activity_log_entries",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    # Settles the order of entries with the same occurred_at.
    Column("seq", BigInteger, Identity(always=True), nullable=False),
    Column("assembly_id", PostgresUUID(as_uuid=True), ForeignKey("assemblies.id", ondelete="CASCADE"), nullable=False),
    Column("occurred_at", TZAwareDatetime(), nullable=False),
    # Plain strings rather than EnumAsString, which raises on a value it does
    # not know: during a deploy the old code reads what the new code wrote.
    Column("actor_kind", String(20), nullable=False),
    Column("actor_user_id", PostgresUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    Column("activity_type", String(100), nullable=False),
    # No foreign key: subjects live in several tables, and an entry outlives its subject.
    Column("subject_id", PostgresUUID(as_uuid=True), nullable=True),
    Column("details", JSON, nullable=False, default=dict, server_default=text("'{}'")),
    Column("comment_text", Text, nullable=False, default="", server_default=""),
    Column(
        "in_reply_to",
        PostgresUUID(as_uuid=True),
        ForeignKey("activity_log_entries.id", ondelete="SET NULL"),
        nullable=True,
    ),
    # About one respondent, or typed by someone, so shown only to people who may view respondents.
    Column("personal_data", Boolean, nullable=False, default=True, server_default=text("true")),
    Index("ix_activity_log_timeline", "assembly_id", text("occurred_at DESC"), text("seq DESC")),
    Index("ix_activity_log_type", "assembly_id", "activity_type"),
    Index("ix_activity_log_actor_kind", "assembly_id", "actor_kind", text("occurred_at DESC")),
    Index("ix_activity_log_subject", "subject_id"),
)

# The addresses a project's invitations were sent to. Personal data, tens of
# thousands of rows a project, read by postcode key and never row by row.
invited_addresses = Table(
    "invited_addresses",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("postcode_key", String(32), nullable=False),
    Column("postcode", String(32), nullable=False),
    Column("lines", JSON, nullable=False, default=list),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    # The matcher's search keys, for finding addresses like a typed one at other postcodes.
    Column("number_parts", ARRAY(String), nullable=False, default=list, server_default="{}"),
    Column("word_starts", ARRAY(String), nullable=False, default=list, server_default="{}"),
    # The index the address check reads: the addresses at one postcode.
    Index("ix_invited_addresses_assembly_postcode_key", "assembly_id", "postcode_key"),
    Index("ix_invited_addresses_number_parts", "number_parts", postgresql_using="gin"),
    Index("ix_invited_addresses_word_starts", "word_starts", postgresql_using="gin"),
)

# A project's address check: whether it is on and which questions hold the address.
address_check_settings = Table(
    "address_check_settings",
    metadata,
    Column("address_check_settings_id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("enabled", Boolean, nullable=False, default=False, server_default=text("false")),
    Column("postcode_field_key", String(255), nullable=False, default=""),
    Column("address_line_field_keys", JSON, nullable=False, default=list),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)

# Respondents table
respondents = Table(
    "respondents",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("external_id", String(255), nullable=False),
    Column("selection_status", EnumAsString(RespondentStatus, 50), nullable=False, index=True),
    Column(
        "selection_run_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("selection_run_records.task_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    ),
    Column("consent", Boolean, nullable=True),
    Column("stay_on_db", Boolean, nullable=True),
    Column("eligible", Boolean, nullable=True),
    Column("can_attend", Boolean, nullable=True),
    Column("email", String(255), nullable=False, default="", index=True),
    Column("source_type", EnumAsString(RespondentSourceType, 50), nullable=False),
    Column(
        "registration_page_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("registration_pages.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    ),
    Column("attributes", JSON, nullable=False, default=dict),
    Column("comments", RespondentCommentListJSON, nullable=False, default=list),
    # The address check: what the matcher calculated and why, what a person
    # decided, and the invited address it was matched to. The value that
    # counts is the decision if there is one, otherwise the calculated value.
    Column(
        "address_check_calc",
        EnumAsString(AddressCheckCalc, 16),
        nullable=False,
        default=AddressCheckCalc.NOT_CHECKED,
        server_default="",
    ),
    Column(
        "address_check_reason",
        EnumAsString(AddressCheckReason, 32),
        nullable=False,
        default=AddressCheckReason.NONE,
        server_default="",
    ),
    Column(
        "address_check_decision",
        EnumAsString(AddressCheckDecision, 16),
        nullable=False,
        default=AddressCheckDecision.NONE,
        server_default="",
    ),
    Column(
        "address_check_matched_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("invited_addresses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    ),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    # Unique constraint: external_id per assembly
    Index("ix_respondents_assembly_external", "assembly_id", "external_id", unique=True),
    # Composite index for selection queries
    Index("ix_respondents_selection", "assembly_id", "selection_status", "eligible", "can_attend"),
)

# Respondent field definitions table — per-assembly schema driving grouped display.
respondent_field_definitions = Table(
    "respondent_field_definitions",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("field_key", String(255), nullable=False),
    Column("label", String(255), nullable=False),
    Column("sort_order", Integer, nullable=False, default=0),
    Column("is_fixed", Boolean, nullable=False, default=False),
    Column("is_derived", Boolean, nullable=False, default=False),
    Column("derived_from", JSON, nullable=True),
    Column("derivation_type", EnumAsString(DerivationType, 32), nullable=True),
    Column("derivation_config", JSON, nullable=True),
    Column("field_type", EnumAsString(FieldType, 32), nullable=False, default=FieldType.TEXT),
    Column("options", ChoiceOptionListJSON, nullable=True),
    Column(
        "on_registration_page",
        EnumAsString(FieldOnRegistrationPage, 32),
        nullable=False,
        default=FieldOnRegistrationPage.YES_REQUIRED,
    ),
    Column("help_text", Text, nullable=False, default="", server_default=""),
    # The target category this field feeds (directly for an exact copy, or via
    # its derivation). SET NULL so deleting a category leaves the field behind
    # as a free editable field rather than dropping it.
    Column(
        "target_category_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("target_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    ),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    # Unique field_key per assembly
    Index("ix_respondent_field_definitions_assembly_key", "assembly_id", "field_key", unique=True),
    # Composite index for the ordered read path
    Index("ix_respondent_field_definitions_assembly_order", "assembly_id", "sort_order"),
)

# Headings and text an organiser places among the registration questions.
# sort_order shares one per-assembly scale with respondent_field_definitions.
registration_content_blocks = Table(
    "registration_content_blocks",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("sort_order", Integer, nullable=False, default=0),
    Column("heading", String(255), nullable=False, default="", server_default=""),
    Column("body_html", Text, nullable=False, default="", server_default=""),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)

# Large-mapping lookup rows for derived fields (e.g. postcode -> region).
# Kept out of respondent_field_definitions so the hot schema read never drags
# a table of hundreds of thousands of entries out of Postgres.
respondent_field_mapping_entries = Table(
    "respondent_field_mapping_entries",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "field_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("respondent_field_definitions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("lookup_key", String(255), nullable=False),
    Column("output_value", String(255), nullable=False),
    # Unique lookup_key per field; also the index the batch lookup hits.
    Index("ix_respondent_field_mapping_entries_field_key", "field_id", "lookup_key", unique=True),
)

# Registration pages table — an assembly may have many, for A/B variants and languages.
registration_pages = Table(
    "registration_pages",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("name", String(100), nullable=False, server_default=""),
    Column("language", String(20), nullable=False, server_default=""),
    Column("url_slug", String(100), nullable=False, default=""),
    Column("short_url_slug", String(30), nullable=False, default=""),
    Column(
        "status",
        EnumAsString(RegistrationPageStatus, 32),
        nullable=False,
        default=RegistrationPageStatus.TEST,
        index=True,
    ),
    Column("source_type", EnumAsString(RegistrationPageSource, 32), nullable=False),
    Column("thank_you_html", Text, nullable=False, default=""),
    Column("thank_you_use_default", Boolean, nullable=False, default=True, server_default=text("true")),
    Column("activity", RegistrationPageActivityListJSON, nullable=False, default=list),
    Column(
        "auto_reply_email_template_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("email_templates.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("auto_reply_enabled", Boolean, nullable=False, default=True, server_default=text("true")),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    # Partial unique indexes — only enforce uniqueness when the value is set.
    Index(
        "ix_registration_pages_assembly_name_unique",
        "assembly_id",
        "name",
        unique=True,
        postgresql_where=text("name != ''"),
    ),
    Index(
        "ix_registration_pages_url_slug_unique",
        "url_slug",
        unique=True,
        postgresql_where=text("url_slug != ''"),
    ),
    Index(
        "ix_registration_pages_short_url_slug_unique",
        "short_url_slug",
        unique=True,
        postgresql_where=text("short_url_slug != ''"),
    ),
)

# Registration page HTML sources table — the form HTML for an HTML-source page.
registration_page_html_sources = Table(
    "registration_page_html_sources",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "registration_page_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("registration_pages.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("form_html", Text, nullable=False, default=""),
    Column("intro_html", Text, nullable=False, default="", server_default=""),
    # Rows from before the column existed are "plain", so no live page changes;
    # new rows get the domain default, GOV.UK.
    Column(
        "content_style",
        EnumAsString(ContentStyle, 16),
        nullable=False,
        default=ContentStyle.GOVUK,
        server_default=ContentStyle.PLAIN.value,
    ),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("form_updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    # Rows from before the column existed keep their hand-edited form; new
    # pages are created with generation on by the service layer.
    Column("auto_generate_form", Boolean, nullable=False, default=False, server_default=text("false")),
)

# Registration images table — re-encoded PNG bytes shared by an assembly's pages.
registration_images = Table(
    "registration_images",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("byte_size", Integer, nullable=False),
    Column("width", Integer, nullable=False),
    Column("height", Integer, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("data", LargeBinary, nullable=False),
    Column("alt", String, nullable=False, server_default=""),
    Column("original_filename", String(255), nullable=False, server_default=""),
    Column("created_by", PostgresUUID(as_uuid=True), ForeignKey("users.id"), nullable=True),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Index("ix_registration_images_assembly_sha_unique", "assembly_id", "sha256", unique=True),
)

# Registration documents table — PDF bytes shared by an assembly's pages.
registration_documents = Table(
    "registration_documents",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("byte_size", Integer, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("data", LargeBinary, nullable=False),
    Column("label", String, nullable=False, server_default=""),
    Column("original_filename", String(255), nullable=False, server_default=""),
    Column("created_by", PostgresUUID(as_uuid=True), ForeignKey("users.id"), nullable=True),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Index("ix_registration_documents_assembly_sha_unique", "assembly_id", "sha256", unique=True),
)

# Email templates table — assembly-scoped, database-stored templated emails.
email_templates = Table(
    "email_templates",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "assembly_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("assemblies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("name", String(255), nullable=False, default=""),
    Column("subject", Text, nullable=False, default=""),
    Column("body_html", Text, nullable=False, default=""),
    Column("reply_to_name", String(255), nullable=False, server_default=""),
    Column("reply_to_email", String(255), nullable=False, server_default=""),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
    Column("updated_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)

# Respondent email send records — audit trail of templated emails sent to respondents.
respondent_email_send_records = Table(
    "respondent_email_send_records",
    metadata,
    Column("id", PostgresUUID(as_uuid=True), primary_key=True, default=uuid.uuid4),
    Column(
        "respondent_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("respondents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column(
        "email_template_id",
        PostgresUUID(as_uuid=True),
        ForeignKey("email_templates.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("to_email", String(255), nullable=False, default=""),
    Column("reply_to_email", String(255), nullable=False, default=""),
    Column("subject", Text, nullable=False, default=""),
    Column("outcome", EnumAsString(EmailSendOutcome, 16), nullable=False),
    Column("missing_variables", JSON, nullable=False, default=list),
    Column("created_at", TZAwareDatetime(), nullable=False, default=aware_utcnow),
)
