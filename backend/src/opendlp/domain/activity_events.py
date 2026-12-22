"""ABOUTME: The domain events that appear in a project's activity log
ABOUTME: One frozen dataclass per kind of activity; docs/activity-log.md says how to add one"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any, ClassVar

from opendlp.domain.activity_log import as_json_value
from opendlp.domain.events import Event
from opendlp.domain.value_objects import AssemblyRole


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
