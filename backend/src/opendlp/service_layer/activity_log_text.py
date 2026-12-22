"""ABOUTME: Turns activity log entries into sentences in the reader's language
ABOUTME: One function per activity type, each building its sentence from the entry's stored details"""

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from opendlp.domain.activity_log import ActivityLogEntry, ActorKind, actor_kind_labels
from opendlp.translations import gettext as _

if TYPE_CHECKING:
    from opendlp.domain.activity_events import ActivityEvent
    from opendlp.service_layer.repositories import LastActivity
    from opendlp.service_layer.unit_of_work import AbstractUnitOfWork

COMMENT_ADDED = "comment.added"
COMMENT_REDACTED = "comment.redacted"


class Names:
    """Looks up what the things an entry refers to are called now.

    An entry holds ids. What they refer to may since have been renamed, erased
    or deleted, so each lookup has something to say when there is nothing left
    to find.
    """

    def __init__(self, uow: AbstractUnitOfWork) -> None:
        self._uow = uow

    def user(self, user_id: str | uuid.UUID | None) -> str:
        user = self._uow.users.get(_as_uuid(user_id)) if user_id else None
        return user.display_name if user else _("a deleted user")

    def actor(self, activity: ActivityLogEntry | LastActivity) -> str:
        if activity.actor_kind == ActorKind.USER.value:
            return self.user(activity.actor_user_id)
        labels = {kind.value: label for kind, label in actor_kind_labels.items()}
        return str(labels.get(activity.actor_kind, actor_kind_labels[ActorKind.SYSTEM]))


def _as_uuid(value: str | uuid.UUID) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(value)


#: Given the entry, who did it, and the names of things, returns the sentence.
Sentence = Callable[[ActivityLogEntry, str, Names], str]

_SENTENCES: dict[str, Sentence] = {}


def _sentence_for(*events: type[ActivityEvent] | str) -> Callable[[Sentence], Sentence]:
    """Register a function as the one that describes these events, or these activity types.

    It must cope with any key being missing from the entry's details: old
    entries are described by new code.
    """

    def register(sentence: Sentence) -> Sentence:
        for event in events:
            _SENTENCES[event if isinstance(event, str) else event.activity_type] = sentence
        return sentence

    return register


def describe(entry: ActivityLogEntry, names: Names) -> str:
    """The entry as a sentence in the current language."""
    who = names.actor(entry)
    sentence = _SENTENCES.get(entry.activity_type)
    if sentence is None:
        # Written by a newer release than this one, as happens during a deploy.
        return _("%(who)s made a change", who=who)
    return sentence(entry, who, names)


def has_sentence(activity_type: str) -> bool:
    return activity_type in _SENTENCES


def _count(entry: ActivityLogEntry, key: str = "count") -> int:
    value: Any = entry.details.get(key, 0)
    return value if isinstance(value, int) else 0


@_sentence_for(COMMENT_ADDED)
def _comment_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    if entry.in_reply_to:
        return _("%(who)s replied", who=who)
    return _("%(who)s left a comment", who=who)


@_sentence_for(COMMENT_REDACTED)
def _comment_redacted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s removed the text of a comment", who=who)
