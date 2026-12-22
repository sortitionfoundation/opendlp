"""ABOUTME: The domain events that appear in a project's activity log
ABOUTME: One frozen dataclass per kind of activity; docs/activity-log.md says how to add one"""

import uuid
from dataclasses import dataclass, fields
from typing import Any, ClassVar

from opendlp.domain.activity_log import as_json_value
from opendlp.domain.events import Event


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
