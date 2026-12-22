"""ABOUTME: The domain events that appear in a project's activity log
ABOUTME: One frozen dataclass per kind of activity; docs/activity-log.md says how to add one"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any, ClassVar

from opendlp.domain.activity_log import as_json_value
from opendlp.domain.address_check import AddressCheckDecision
from opendlp.domain.events import (
    Event,
    RegistrationQuestionsChanged,
    RespondentsChanged,
    RespondentSchemaChanged,
)
from opendlp.domain.respondent_field_schema import DerivationType
from opendlp.domain.value_objects import (
    AssemblyRole,
    GSheetExportKind,
    RespondentSourceType,
    RespondentStatus,
    SelectionTaskType,
)


@dataclass(frozen=True)
class ActivityEvent(Event):
    """Something that belongs in a project's activity log.

    Recording one writes a log entry. Its fields become the entry's
    ``details``, except the subject's id, which has a column of its own.
    """

    #: Stored in the log. Never change one that has been released: old entries carry it.
    activity_type: ClassVar[str]
    #: The field holding the id of what this is about, if it is about one thing.
    subject_field: ClassVar[str] = ""
    #: Whether the entry is about one respondent, so shown only to people who may view respondents.
    personal_data: ClassVar[bool] = False

    assembly_id: uuid.UUID

    @property
    def subject_id(self) -> uuid.UUID | None:
        return getattr(self, self.subject_field) if self.subject_field else None

    def activity_details(self) -> dict[str, Any]:
        """The fields as they are stored, ready for JSON."""
        return {
            field.name: as_json_value(getattr(self, field.name))
            for field in fields(self)
            if field.name not in ("assembly_id", self.subject_field)
        }


# The project itself


class CreatedFrom(Enum):
    """What a project was created with."""

    BLANK = "blank"
    GSHEET = "gsheet"
    TARGETS_CSV = "targets_csv"
    RESPONDENTS_CSV = "respondents_csv"
    CLONE = "clone"


@dataclass(frozen=True)
class ProjectCreated(ActivityEvent):
    activity_type: ClassVar[str] = "project.created"

    how: CreatedFrom


@dataclass(frozen=True)
class ProjectCloned(ActivityEvent):
    """This project was made by copying another."""

    activity_type: ClassVar[str] = "project.cloned"

    source_assembly_id: uuid.UUID
    source_title: str
    #: How many of each part were copied.
    copied: Mapping[str, int]


@dataclass(frozen=True)
class ProjectDetailsChanged(ActivityEvent):
    activity_type: ClassVar[str] = "project.details_changed"

    #: By field name, as ``value_change`` returns it. None for a field whose values are not logged.
    changes: Mapping[str, Any]


@dataclass(frozen=True)
class DataSourcesChanged(ActivityEvent):
    activity_type: ClassVar[str] = "project.data_sources_changed"

    changes: Mapping[str, Any]


@dataclass(frozen=True)
class ProjectArchived(ActivityEvent):
    activity_type: ClassVar[str] = "project.archived"

    #: The registration pages that archiving closed.
    pages_closed: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class ProjectUnarchived(ActivityEvent):
    activity_type: ClassVar[str] = "project.unarchived"


# The team


@dataclass(frozen=True)
class TeamMemberAdded(ActivityEvent):
    activity_type: ClassVar[str] = "team.member_added"
    subject_field: ClassVar[str] = "user_id"

    user_id: uuid.UUID
    role: AssemblyRole


@dataclass(frozen=True)
class TeamMemberRoleChanged(ActivityEvent):
    activity_type: ClassVar[str] = "team.role_changed"
    subject_field: ClassVar[str] = "user_id"

    user_id: uuid.UUID
    old_role: AssemblyRole
    role: AssemblyRole


@dataclass(frozen=True)
class TeamMemberRemoved(ActivityEvent):
    activity_type: ClassVar[str] = "team.member_removed"
    subject_field: ClassVar[str] = "user_id"

    user_id: uuid.UUID
    role: AssemblyRole


# Targets


@dataclass(frozen=True)
class TargetsSaved(ActivityEvent):
    activity_type: ClassVar[str] = "targets.saved"

    #: As ``target_changes`` returns it.
    changes: Mapping[str, Any]


@dataclass(frozen=True)
class TargetsRecalculated(ActivityEvent):
    """Targets worked out from a percentage moved because the panel size did."""

    activity_type: ClassVar[str] = "targets.recalculated"

    category_count: int


@dataclass(frozen=True)
class TargetsImported(ActivityEvent):
    activity_type: ClassVar[str] = "targets.imported"

    replaced_existing: bool
    category_count: int
    value_count: int


@dataclass(frozen=True)
class TargetsDeleted(ActivityEvent):
    activity_type: ClassVar[str] = "targets.deleted"

    category_count: int


@dataclass(frozen=True)
class TargetSuggestionsAccepted(ActivityEvent):
    activity_type: ClassVar[str] = "targets.suggestions_accepted"

    #: As ``target_changes`` returns it.
    changes: Mapping[str, Any]
    #: Whether every outstanding suggestion was accepted at once.
    all_at_once: bool


# Respondents


@dataclass(frozen=True)
class RespondentsImported(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "respondents.imported"

    added: int
    skipped: int
    replaced_existing: bool
    source: RespondentSourceType


@dataclass(frozen=True)
class RespondentCreated(ActivityEvent, RespondentsChanged):
    """Someone on the team added one respondent. A registration is not activity of the team's."""

    activity_type: ClassVar[str] = "respondent.created"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID


@dataclass(frozen=True)
class RespondentEdited(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "respondent.edited"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID
    #: The names of what was edited, never the answers.
    fields: tuple[str, ...]


@dataclass(frozen=True)
class RespondentStatusChanged(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "respondent.status_changed"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID
    old_status: RespondentStatus
    status: RespondentStatus


@dataclass(frozen=True)
class RespondentDeleted(ActivityEvent, RespondentsChanged):
    """One respondent's details were erased."""

    activity_type: ClassVar[str] = "respondent.deleted"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID


@dataclass(frozen=True)
class RespondentCommentAdded(ActivityEvent):
    """Someone commented on a respondent. The comment itself is kept with the respondent only."""

    activity_type: ClassVar[str] = "respondent.comment_added"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID


@dataclass(frozen=True)
class RespondentsReset(ActivityEvent, RespondentsChanged):
    """Every respondent went back to the pool."""

    activity_type: ClassVar[str] = "respondents.reset"
    subject_field: ClassVar[str] = "run_id"

    run_id: uuid.UUID
    count: int


@dataclass(frozen=True)
class AllRespondentsDeleted(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "respondents.all_deleted"

    count: int


# Selection


class RunFailureReason(Enum):
    ERROR = "error"
    BLOCKED = "blocked"
    TIMED_OUT = "timed_out"
    NOT_STARTED = "not_started"
    STOPPED = "stopped"


@dataclass(frozen=True)
class SelectionStarted(ActivityEvent):
    activity_type: ClassVar[str] = "selection.started"
    subject_field: ClassVar[str] = "run_id"

    run_id: uuid.UUID
    task_type: SelectionTaskType
    #: Whether whoever started it left a comment, which is on the run record.
    has_comment: bool
    #: Whether it ignored the project's address check, which was on.
    address_check_left_out: bool


@dataclass(frozen=True)
class SelectionCompleted(ActivityEvent):
    activity_type: ClassVar[str] = "selection.completed"
    subject_field: ClassVar[str] = "run_id"

    run_id: uuid.UUID
    task_type: SelectionTaskType
    selected_count: int


@dataclass(frozen=True)
class SelectionFailed(ActivityEvent):
    """A selection, or a deletion of old tabs, stopped without finishing."""

    activity_type: ClassVar[str] = "selection.failed"
    subject_field: ClassVar[str] = "run_id"

    run_id: uuid.UUID
    task_type: SelectionTaskType
    reason: RunFailureReason


@dataclass(frozen=True)
class SelectionCancelled(ActivityEvent):
    activity_type: ClassVar[str] = "selection.cancelled"
    subject_field: ClassVar[str] = "run_id"

    run_id: uuid.UUID
    task_type: SelectionTaskType


@dataclass(frozen=True)
class OldTabsDeleted(ActivityEvent):
    """The output tabs of earlier selections were deleted from the project's Google Sheet."""

    activity_type: ClassVar[str] = "gsheet.old_tabs_deleted"
    subject_field: ClassVar[str] = "run_id"

    run_id: uuid.UUID
    count: int


# Data leaving OpenDLP


class ExportedData(Enum):
    RESPONDENTS = "respondents"
    SELECTED = "selected"
    REMAINING = "remaining"
    TARGETS = "targets"
    DASHBOARD = "dashboard"
    SELECTION_REPORT = "selection_report"
    INVITED_ADDRESSES = "invited_addresses"


class ExportDestination(Enum):
    CSV = "csv"
    GSHEET = "gsheet"


@dataclass(frozen=True)
class DataExported(ActivityEvent):
    """Someone took a copy of some of the project's data, which nothing done in OpenDLP can erase."""

    activity_type: ClassVar[str] = "export.done"

    what: ExportedData
    destination: ExportDestination
    #: How many people or addresses were in it. None for a table that lists neither.
    count: int | None = None
    #: The statuses of the respondents exported. Empty means all but the deleted.
    statuses: tuple[RespondentStatus, ...] = ()
    #: The selection run whose people these are.
    run_id: uuid.UUID | None = None
    spreadsheet_id: str = ""


@dataclass(frozen=True)
class AutoExportTurnedOn(ActivityEvent):
    activity_type: ClassVar[str] = "export.auto_on"

    kind: GSheetExportKind
    spreadsheet_id: str


@dataclass(frozen=True)
class AutoExportTurnedOff(ActivityEvent):
    activity_type: ClassVar[str] = "export.auto_off"

    kind: GSheetExportKind


@dataclass(frozen=True)
class AutoExportFailed(ActivityEvent):
    """The automatic export stopped working. Recorded once, not for each run that fails."""

    activity_type: ClassVar[str] = "export.auto_failed"

    kind: GSheetExportKind


@dataclass(frozen=True)
class AutoExportRecovered(ActivityEvent):
    """The automatic export worked again after failing."""

    activity_type: ClassVar[str] = "export.auto_recovered"

    kind: GSheetExportKind


# Registration pages. Each says the page's name, which is all that is left of it once it is deleted.


class PageStatusCause(Enum):
    """What the person was doing when a registration page's status changed."""

    THIS_PAGE = "this_page"
    ALL_PAGES = "all_pages"
    ARCHIVING = "archiving"


@dataclass(frozen=True)
class RegistrationPageCreated(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.created"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str


@dataclass(frozen=True)
class RegistrationPageDuplicated(ActivityEvent):
    """A registration page was made by copying another. The subject is the copy."""

    activity_type: ClassVar[str] = "registration_page.duplicated"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    source_page_id: uuid.UUID
    source_page_name: str


@dataclass(frozen=True)
class RegistrationPageDeleted(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.deleted"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str


@dataclass(frozen=True)
class RegistrationPageEdited(ActivityEvent):
    """A registration page's content, name, language or addresses changed."""

    activity_type: ClassVar[str] = "registration_page.edited"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    #: By field name: ``length_change`` for the HTML, ``value_change`` for the rest.
    changes: Mapping[str, Any]


@dataclass(frozen=True)
class FormGenerationTurnedOn(ActivityEvent):
    """A page's form is generated from the questions. Generating it again is not logged."""

    activity_type: ClassVar[str] = "registration_page.form_generation_on"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str


@dataclass(frozen=True)
class FormGenerationTurnedOff(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.form_generation_off"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str


@dataclass(frozen=True)
class MultiplePagesAllowed(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.multiple_allowed"


@dataclass(frozen=True)
class MultiplePagesDisallowed(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.multiple_disallowed"


@dataclass(frozen=True)
class RegistrationPagePublished(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.published"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    cause: PageStatusCause = PageStatusCause.THIS_PAGE


@dataclass(frozen=True)
class RegistrationPageUnpublished(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.unpublished"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    cause: PageStatusCause = PageStatusCause.THIS_PAGE


@dataclass(frozen=True)
class RegistrationPageClosed(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.closed"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    cause: PageStatusCause = PageStatusCause.THIS_PAGE


@dataclass(frozen=True)
class RegistrationPageReopened(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.reopened"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    #: It was in test when it was closed, so it went back to test and not live.
    to_test: bool = False
    cause: PageStatusCause = PageStatusCause.THIS_PAGE


@dataclass(frozen=True)
class AutoReplyTurnedOn(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.auto_reply_on"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str


@dataclass(frozen=True)
class AutoReplyTurnedOff(ActivityEvent):
    activity_type: ClassVar[str] = "registration_page.auto_reply_off"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str


@dataclass(frozen=True)
class AutoReplyTemplateChanged(ActivityEvent):
    """A page was given another email to send as its auto-reply, or none."""

    activity_type: ClassVar[str] = "registration_page.auto_reply_template_changed"
    subject_field: ClassVar[str] = "page_id"

    page_id: uuid.UUID
    page_name: str
    template_id: uuid.UUID | None


# Respondent fields, which are also the registration questions, and the headings and text among them


@dataclass(frozen=True)
class RespondentFieldAdded(ActivityEvent, RegistrationQuestionsChanged, RespondentSchemaChanged):
    activity_type: ClassVar[str] = "respondent_field.added"
    subject_field: ClassVar[str] = "field_id"

    field_id: uuid.UUID
    field_key: str


@dataclass(frozen=True)
class RespondentFieldChanged(ActivityEvent, RegistrationQuestionsChanged, RespondentSchemaChanged):
    """A field's label, type, options, hint or place on the registration page changed."""

    activity_type: ClassVar[str] = "respondent_field.changed"
    subject_field: ClassVar[str] = "field_id"

    field_id: uuid.UUID
    field_key: str
    changes: Mapping[str, Any]


@dataclass(frozen=True)
class RespondentFieldDeleted(ActivityEvent, RegistrationQuestionsChanged, RespondentSchemaChanged):
    activity_type: ClassVar[str] = "respondent_field.deleted"
    subject_field: ClassVar[str] = "field_id"

    field_id: uuid.UUID
    field_key: str


@dataclass(frozen=True)
class RespondentFieldsAdded(ActivityEvent, RegistrationQuestionsChanged, RespondentSchemaChanged):
    """Several fields were added at once: the standard ones, or those a CSV has columns for."""

    activity_type: ClassVar[str] = "respondent_fields.added"

    field_keys: tuple[str, ...]


@dataclass(frozen=True)
class FieldTypesGuessed(ActivityEvent, RegistrationQuestionsChanged):
    """The types of these fields were worked out from the answers respondents have given."""

    activity_type: ClassVar[str] = "respondent_fields.types_guessed"

    types: Mapping[str, Any]


@dataclass(frozen=True)
class FormItemsReordered(ActivityEvent, RegistrationQuestionsChanged, RespondentSchemaChanged):
    activity_type: ClassVar[str] = "respondent_fields.reordered"


@dataclass(frozen=True)
class ContentBlockAdded(ActivityEvent, RegistrationQuestionsChanged):
    activity_type: ClassVar[str] = "content_block.added"
    subject_field: ClassVar[str] = "block_id"

    block_id: uuid.UUID
    heading: str


@dataclass(frozen=True)
class ContentBlockChanged(ActivityEvent, RegistrationQuestionsChanged):
    activity_type: ClassVar[str] = "content_block.changed"
    subject_field: ClassVar[str] = "block_id"

    block_id: uuid.UUID
    heading: str
    changes: Mapping[str, Any]


@dataclass(frozen=True)
class ContentBlockDeleted(ActivityEvent, RegistrationQuestionsChanged):
    activity_type: ClassVar[str] = "content_block.deleted"
    subject_field: ClassVar[str] = "block_id"

    block_id: uuid.UUID
    heading: str


# Where a target's data comes from


@dataclass(frozen=True)
class TargetSourceConfigured(ActivityEvent):
    activity_type: ClassVar[str] = "target_source.configured"
    subject_field: ClassVar[str] = "category_id"

    category_id: uuid.UUID
    target_name: str
    field_key: str
    #: How the field gets its values. None when it is a question answered directly.
    derivation: DerivationType | None


@dataclass(frozen=True)
class FieldAdopted(ActivityEvent):
    """A field that already had the target's name was linked to it."""

    activity_type: ClassVar[str] = "target_source.field_adopted"
    subject_field: ClassVar[str] = "category_id"

    category_id: uuid.UUID
    target_name: str
    field_key: str


@dataclass(frozen=True)
class TargetResynced(ActivityEvent):
    """The options of the field a target is linked to were made the target's values again."""

    activity_type: ClassVar[str] = "target_source.resynced"
    subject_field: ClassVar[str] = "category_id"

    category_id: uuid.UUID
    target_name: str
    field_key: str


@dataclass(frozen=True)
class TargetSourceUnlinked(ActivityEvent):
    activity_type: ClassVar[str] = "target_source.unlinked"
    subject_field: ClassVar[str] = "category_id"

    category_id: uuid.UUID
    target_name: str


@dataclass(frozen=True)
class LargeMappingUploaded(ActivityEvent):
    """The lookup table a field gets its values from was replaced."""

    activity_type: ClassVar[str] = "target_source.mapping_uploaded"
    subject_field: ClassVar[str] = "field_id"

    field_id: uuid.UUID
    field_key: str
    count: int


@dataclass(frozen=True)
class DerivedFieldRecomputed(ActivityEvent):
    activity_type: ClassVar[str] = "target_source.recomputed"
    subject_field: ClassVar[str] = "field_id"

    field_id: uuid.UUID
    field_key: str
    #: How many respondents have another value than before.
    count: int


# Settings


@dataclass(frozen=True)
class SelectionSettingsChanged(ActivityEvent):
    activity_type: ClassVar[str] = "settings.selection_changed"

    changes: Mapping[str, Any]


@dataclass(frozen=True)
class CSVConfigChanged(ActivityEvent):
    activity_type: ClassVar[str] = "settings.csv_changed"

    changes: Mapping[str, Any]


@dataclass(frozen=True)
class GSheetConfigured(ActivityEvent):
    """The project was given a Google Sheet."""

    activity_type: ClassVar[str] = "gsheet.configured"

    spreadsheet_id: str


@dataclass(frozen=True)
class GSheetConfigChanged(ActivityEvent):
    activity_type: ClassVar[str] = "gsheet.config_changed"

    changes: Mapping[str, Any]


# What registration pages use: images, documents and emails


@dataclass(frozen=True)
class RegistrationImageAdded(ActivityEvent):
    activity_type: ClassVar[str] = "registration_image.added"
    subject_field: ClassVar[str] = "image_id"

    image_id: uuid.UUID


@dataclass(frozen=True)
class RegistrationImageAltTextChanged(ActivityEvent):
    activity_type: ClassVar[str] = "registration_image.alt_text_changed"
    subject_field: ClassVar[str] = "image_id"

    image_id: uuid.UUID


@dataclass(frozen=True)
class RegistrationImageDeleted(ActivityEvent):
    activity_type: ClassVar[str] = "registration_image.deleted"
    subject_field: ClassVar[str] = "image_id"

    image_id: uuid.UUID


@dataclass(frozen=True)
class RegistrationDocumentAdded(ActivityEvent):
    activity_type: ClassVar[str] = "registration_document.added"
    subject_field: ClassVar[str] = "document_id"

    document_id: uuid.UUID
    label: str


@dataclass(frozen=True)
class RegistrationDocumentRelabelled(ActivityEvent):
    activity_type: ClassVar[str] = "registration_document.relabelled"
    subject_field: ClassVar[str] = "document_id"

    document_id: uuid.UUID
    label: str
    old_label: str


@dataclass(frozen=True)
class RegistrationDocumentDeleted(ActivityEvent):
    activity_type: ClassVar[str] = "registration_document.deleted"
    subject_field: ClassVar[str] = "document_id"

    document_id: uuid.UUID
    label: str


@dataclass(frozen=True)
class EmailTemplateCreated(ActivityEvent):
    activity_type: ClassVar[str] = "email_template.created"
    subject_field: ClassVar[str] = "template_id"

    template_id: uuid.UUID
    template_name: str


@dataclass(frozen=True)
class EmailTemplateChanged(ActivityEvent):
    activity_type: ClassVar[str] = "email_template.changed"
    subject_field: ClassVar[str] = "template_id"

    template_id: uuid.UUID
    template_name: str
    changes: Mapping[str, Any]


@dataclass(frozen=True)
class EmailTemplateDeleted(ActivityEvent):
    activity_type: ClassVar[str] = "email_template.deleted"
    subject_field: ClassVar[str] = "template_id"

    template_id: uuid.UUID
    template_name: str


# The address check. Counts and ids only: never an address, nor the note of whoever reviewed it.


@dataclass(frozen=True)
class AddressCheckTurnedOn(ActivityEvent):
    activity_type: ClassVar[str] = "address_check.on"

    #: What checking everyone again found, by name. None if nobody was checked.
    recheck: Mapping[str, int] | None


@dataclass(frozen=True)
class AddressCheckTurnedOff(ActivityEvent):
    activity_type: ClassVar[str] = "address_check.off"


@dataclass(frozen=True)
class AddressCheckQuestionsChanged(ActivityEvent):
    activity_type: ClassVar[str] = "address_check.questions_changed"

    postcode_field_key: str
    address_line_field_keys: tuple[str, ...]
    #: What checking everyone again found, by name. None if nobody was checked.
    recheck: Mapping[str, int] | None


@dataclass(frozen=True)
class InvitedAddressesReplaced(ActivityEvent):
    activity_type: ClassVar[str] = "invited_addresses.replaced"

    count: int
    added: int
    removed: int
    #: What checking everyone again found, by name. None if nobody was checked.
    recheck: Mapping[str, int] | None


@dataclass(frozen=True)
class InvitedAddressesDeleted(ActivityEvent):
    """Every invited address was deleted, which switches the check off."""

    activity_type: ClassVar[str] = "invited_addresses.deleted"

    count: int


@dataclass(frozen=True)
class AddressCheckDecided(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "address_check.decided"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID
    decision: AddressCheckDecision


@dataclass(frozen=True)
class AddressCheckDecisionCleared(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "address_check.decision_cleared"
    subject_field: ClassVar[str] = "respondent_id"
    personal_data: ClassVar[bool] = True

    respondent_id: uuid.UUID
