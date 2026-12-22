"""ABOUTME: Turns activity log entries into sentences in the reader's language
ABOUTME: One function per activity type, each building its sentence from the entry's stored details"""

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from opendlp.domain import activity_events
from opendlp.domain.activity_log import ActivityLogEntry, ActorKind, actor_kind_labels
from opendlp.domain.value_objects import (
    DataSource,
    assembly_role_labels,
    data_source_labels,
    respondents_source_labels,
    targets_source_labels,
)
from opendlp.translations import gettext as _
from opendlp.translations import lazy_gettext as _l
from opendlp.translations import ngettext

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from enum import Enum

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


# What the fields named in an entry's ``changes`` are called.
_FIELD_LABELS = {
    "title": _l("Title"),
    "question": _l("Framing question"),
    "first_assembly_date": _l("First event date"),
    "number_to_select": _l("Panel size"),
    "reply_to_name": _l("Reply-to name"),
    "reply_to_email": _l("Reply-to email"),
    "data_source": _l("Data source"),
    "targets_source": _l("Target data source"),
    "respondents_source": _l("Respondents data source"),
    "name": _l("Name"),
    "comment": _l("Comment"),
    "source_url": _l("Source of population figures"),
    "min": _l("Min"),
    "max": _l("Max"),
    "percentage": _l("Population share"),
}

# What the stored values of some of those fields are called.
_VALUE_LABELS: dict[str, Mapping[Any, Any]] = {
    "data_source": data_source_labels | {DataSource.UNDECIDED: _l("Decide later")},
    "targets_source": targets_source_labels,
    "respondents_source": respondents_source_labels,
}


def describe_changes(entry: ActivityLogEntry) -> list[str]:
    """What the entry says changed, one line for each, such as "Title: Old -> New"."""
    changes = entry.details.get("changes")
    if not isinstance(changes, dict):
        return []
    if entry.activity_type.startswith("targets."):
        return list(_target_lines(changes))
    return list(_field_lines(changes))


def _field_lines(changes: Mapping[str, Any], prefix: str = "") -> Iterator[str]:
    for field, change in changes.items():
        label = prefix + str(_FIELD_LABELS.get(field, field))
        if isinstance(change, dict):
            yield _(
                "%(field)s: from %(old)s to %(new)s characters",
                field=label,
                old=change.get("old_length", 0),
                new=change.get("new_length", 0),
            )
        elif isinstance(change, list) and len(change) == 2:
            old, new = (_value_text(field, value) for value in change)
            yield _("%(field)s: %(old)s → %(new)s", field=label, old=old, new=new)
        else:
            yield _("%(field)s changed", field=label)


def _value_text(field: str, value: Any) -> str:
    labels = {_as_stored(key): label for key, label in _VALUE_LABELS.get(field, {}).items()}
    if value in labels:
        return str(labels[value])
    if value is None or value == "":
        return _("nothing")
    if isinstance(value, bool):
        return _("on") if value else _("off")
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or _("nothing")
    return str(value)


def _as_stored(value: Enum) -> Any:
    return value.value


def _target_lines(changes: Mapping[str, Any], target: str = "") -> Iterator[str]:
    """The lines for an entry's ``target_changes``, and for the values of one target, which have the same shape."""
    prefix = f"{target} / " if target else ""
    for name in changes.get("added", []):
        yield _("Added %(name)s", name=prefix + name)
    for name in changes.get("removed", []):
        yield _("Removed %(name)s", name=prefix + name)
    for name, change in changes.get("changed", {}).items():
        yield from _field_lines({k: v for k, v in change.items() if k != "values"}, prefix=f"{prefix}{name}, ")
        yield from _target_lines(change.get("values", {}), target=name)


def has_sentence(activity_type: str) -> bool:
    return activity_type in _SENTENCES


def _count(entry: ActivityLogEntry, key: str = "count") -> int:
    value: Any = entry.details.get(key, 0)
    return value if isinstance(value, int) else 0


def _text(entry: ActivityLogEntry, key: str) -> str:
    return str(entry.details.get(key) or "")


def _label(entry: ActivityLogEntry, key: str, labels: Mapping[Any, Any]) -> str:
    """The label of an enum member kept in the entry's details, or what was stored if there is none."""
    stored = entry.details.get(key)
    return str({_as_stored(member): label for member, label in labels.items()}.get(stored, stored or ""))


@_sentence_for(COMMENT_ADDED)
def _comment_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    if entry.in_reply_to:
        return _("%(who)s replied", who=who)
    return _("%(who)s left a comment", who=who)


@_sentence_for(COMMENT_REDACTED)
def _comment_redacted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s removed the text of a comment", who=who)


@_sentence_for(activity_events.ProjectCreated)
def _project_created(entry: ActivityLogEntry, who: str, names: Names) -> str:
    match _text(entry, "how"):
        case activity_events.CreatedFrom.GSHEET.value:
            return _("%(who)s created the project, with its data in Google Sheets", who=who)
        case activity_events.CreatedFrom.TARGETS_CSV.value:
            return _("%(who)s created the project from a CSV of targets", who=who)
        case activity_events.CreatedFrom.RESPONDENTS_CSV.value:
            return _("%(who)s created the project from a CSV of respondents", who=who)
        case _:
            return _("%(who)s created the project", who=who)


@_sentence_for(activity_events.ProjectCloned)
def _project_cloned(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s created the project as a copy of %(title)s", who=who, title=_text(entry, "source_title"))


@_sentence_for(activity_events.ProjectDetailsChanged)
def _project_details_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the project details", who=who)


@_sentence_for(activity_events.DataSourcesChanged)
def _data_sources_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed where the project's data comes from", who=who)


@_sentence_for(activity_events.ProjectArchived)
def _project_archived(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s archived the project", who=who)


@_sentence_for(activity_events.ProjectUnarchived)
def _project_unarchived(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s unarchived the project", who=who)


@_sentence_for(activity_events.TeamMemberAdded)
def _team_member_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s added %(member)s to the team as %(role)s",
        who=who,
        member=names.user(entry.subject_id),
        role=_label(entry, "role", assembly_role_labels),
    )


@_sentence_for(activity_events.TeamMemberRoleChanged)
def _team_member_role_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s changed the role of %(member)s from %(old_role)s to %(role)s",
        who=who,
        member=names.user(entry.subject_id),
        old_role=_label(entry, "old_role", assembly_role_labels),
        role=_label(entry, "role", assembly_role_labels),
    )


@_sentence_for(activity_events.TeamMemberRemoved)
def _team_member_removed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s removed %(member)s from the team", who=who, member=names.user(entry.subject_id))


@_sentence_for(activity_events.TargetsSaved)
def _targets_saved(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the targets", who=who)


@_sentence_for(activity_events.TargetsRecalculated)
def _targets_recalculated(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("The min and max of targets were worked out again for the panel size %(who)s set", who=who)


@_sentence_for(activity_events.TargetsImported)
def _targets_imported(entry: ActivityLogEntry, who: str, names: Names) -> str:
    count = _count(entry, "category_count")
    if entry.details.get("replaced_existing"):
        return _("%(who)s replaced the targets with %(count)s from a CSV", who=who, count=count)
    return ngettext(
        "%(who)s imported %(num)s target from a CSV", "%(who)s imported %(num)s targets from a CSV", count, who=who
    )


@_sentence_for(activity_events.TargetsDeleted)
def _targets_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted all the targets (%(count)s)", who=who, count=_count(entry, "category_count"))


@_sentence_for(activity_events.TargetSuggestionsAccepted)
def _target_suggestions_accepted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    if entry.details.get("all_at_once"):
        return _("%(who)s accepted all the suggested changes to the targets", who=who)
    return _("%(who)s accepted a suggested change to the targets", who=who)
