"""ABOUTME: The activity log's domain objects - who did what to a project, and when
ABOUTME: Actor, ActivityLogEntry, and the helpers that decide how a changed value is stored"""

import dataclasses
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime
from enum import Enum
from typing import Any

from opendlp.translations import lazy_gettext as _l

#: Text longer than this is recorded by its length instead of its value.
MAX_LOGGED_TEXT = 500

MAX_COMMENT_LENGTH = 2000


class ActorKind(Enum):
    """What sort of actor did something. PUBLIC is someone with no account, on a registration page."""

    USER = "user"
    PUBLIC = "public"
    SYSTEM = "system"


# What stands in for a name when the actor is not a user.
actor_kind_labels = {
    ActorKind.USER: _l("A team member"),
    ActorKind.PUBLIC: _l("A member of the public"),
    ActorKind.SYSTEM: _l("The system"),
}


@dataclasses.dataclass(frozen=True)
class Actor:
    """Who is behind the work in progress. The entrypoint sets it on the UnitOfWork."""

    kind: ActorKind
    user_id: uuid.UUID | None = None

    @classmethod
    def user(cls, user_id: uuid.UUID | None) -> Actor:
        """A person with an account. The id is None only for a user who has since been deleted."""
        return cls(ActorKind.USER, user_id)

    @classmethod
    def public(cls) -> Actor:
        return cls(ActorKind.PUBLIC)

    @classmethod
    def system(cls) -> Actor:
        return cls(ActorKind.SYSTEM)


class ActivityLogEntry:
    """One thing that happened to a project, or one comment on it.

    ``details`` holds ids, counts and non-personal values, never a sentence:
    entries are turned into words when they are read. ``personal_data`` marks an
    entry that is about one respondent, or that someone typed; it is shown only
    to people who may view respondents.
    """

    def __init__(
        self,
        assembly_id: uuid.UUID,
        activity_type: str,
        actor: Actor,
        occurred_at: datetime | None = None,
        subject_id: uuid.UUID | None = None,
        details: Mapping[str, Any] | None = None,
        comment_text: str = "",
        in_reply_to: uuid.UUID | None = None,
        personal_data: bool = True,
        entry_id: uuid.UUID | None = None,
    ) -> None:
        self.id = entry_id or uuid.uuid4()
        self.assembly_id = assembly_id
        self.activity_type = activity_type
        # Kept as the stored text, so that an entry of a kind this release does
        # not know can still be loaded.
        self.actor_kind = actor.kind.value
        self.actor_user_id = actor.user_id
        self.occurred_at = occurred_at or datetime.now(UTC)
        self.subject_id = subject_id
        self.details: dict[str, Any] = dict(details or {})
        self.comment_text = comment_text
        self.in_reply_to = in_reply_to
        self.personal_data = personal_data
        # Given by the database when the entry is stored.
        self.seq: int | None = None

    def redact(self) -> None:
        """Blank the text someone typed, keeping the entry."""
        self.comment_text = ""
        self.details = {**self.details, "redacted": True}

    @property
    def is_redacted(self) -> bool:
        return bool(self.details.get("redacted"))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ActivityLogEntry) and self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)


def as_json_value(value: Any) -> Any:
    """Turn a value an event carries into one that can be stored as JSON."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(as_json_value(key)): as_json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [as_json_value(item) for item in value]
    return value


def length_change(old: str, new: str) -> dict[str, int]:
    """What to store for a change to content: a page's intro, a form's HTML, an email's body.

    Always the lengths, however short it is. Content can be very long, and may
    name a contact person.
    """
    return {"old_length": len(old), "new_length": len(new)}


def value_change(old: Any, new: Any) -> list[Any] | dict[str, int]:
    """What to store for a changed value: old and new, or their lengths if either is long text."""
    texts = [value for value in (old, new) if isinstance(value, str)]
    if any(len(text) > MAX_LOGGED_TEXT for text in texts):
        return length_change(old or "", new or "")
    return [as_json_value(old), as_json_value(new)]


def changed_values(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """The ``value_change`` of every key whose value differs between two readings of the same thing."""
    return {key: value_change(old.get(key), value) for key, value in new.items() if old.get(key) != value}
