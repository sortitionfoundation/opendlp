"""ABOUTME: Turns activity log entries into sentences in the reader's language
ABOUTME: One function per activity type, each building its sentence from the entry's stored details"""

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from opendlp.domain import activity_events
from opendlp.domain.activity_log import ActivityLogEntry, ActorKind, actor_kind_labels
from opendlp.domain.address_check import address_check_decision_labels
from opendlp.domain.respondent_field_schema import (
    DERIVATION_TYPE_LABELS,
    FIELD_TYPE_LABELS,
    ON_REGISTRATION_PAGE_LABELS,
)
from opendlp.domain.value_objects import (
    DataSource,
    RespondentStatus,
    SelectionTaskType,
    assembly_role_labels,
    content_style_labels,
    data_source_labels,
    respondent_status_labels,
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

    def respondent(self, entry: ActivityLogEntry) -> str:
        """The respondent an entry is about. Only an entry flagged as personal data is about one."""
        respondent = self._uow.respondents.get(entry.subject_id) if entry.subject_id else None
        if respondent is None or respondent.selection_status is RespondentStatus.DELETED:
            return _("a deleted respondent")
        assembly = self._uow.assemblies.get(entry.assembly_id)
        return str(respondent.display_name(assembly.name_fields if assembly else []))

    def actor(self, activity: ActivityLogEntry | LastActivity) -> str:
        if activity.actor_kind == ActorKind.USER.value:
            # Deleting a user clears their id from the log, and a backfilled entry may never have had one.
            return self.user(activity.actor_user_id) if activity.actor_user_id else _("an unknown user")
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
    "language": _l("Language"),
    "url_slug": _l("URL"),
    "short_url_slug": _l("Short URL"),
    "intro_html": _l("Intro"),
    "content_style": _l("Intro style"),
    "form_html": _l("Form HTML"),
    "thank_you_html": _l("Thank-you page"),
    "thank_you_use_default": _l("Standard thank-you page"),
    "label": _l("Label"),
    "field_type": _l("Type"),
    "options": _l("Options"),
    "option_help_text": _l("Hints for the options"),
    "on_registration_page": _l("On the registration page"),
    "help_text": _l("Hint"),
    "heading": _l("Heading"),
    "body_html": _l("Text"),
    "subject": _l("Subject"),
    "email_body": _l("Email body"),
    "id_column": _l("ID column"),
    "csv_id_column": _l("ID column"),
    "settings_confirmed": _l("Settings reviewed"),
    "check_same_address": _l("Check for the same address"),
    "check_same_address_cols": _l("Address columns"),
    "columns_to_keep": _l("Columns to keep"),
    "selection_algorithm": _l("Selection algorithm"),
    "url": _l("URL"),
    "select_registrants_tab": _l("Respondents tab"),
    "select_targets_tab": _l("Targets tab"),
    "replace_registrants_tab": _l("Respondents tab for replacements"),
    "replace_targets_tab": _l("Targets tab for replacements"),
    "already_selected_tab": _l("Already selected tab"),
    "generate_remaining_tab": _l("Create a tab of the remaining respondents"),
}

# What the stored values of some of those fields are called.
_VALUE_LABELS: dict[str, Mapping[Any, Any]] = {
    "data_source": data_source_labels | {DataSource.UNDECIDED: _l("Decide later")},
    "targets_source": targets_source_labels,
    "respondents_source": respondents_source_labels,
    "content_style": content_style_labels,
    "field_type": FIELD_TYPE_LABELS,
    "on_registration_page": ON_REGISTRATION_PAGE_LABELS,
}


def describe_changes(entry: ActivityLogEntry) -> list[str]:
    """What the entry says changed, one line for each, such as "Title: Old -> New"."""
    if entry.details.get("address_check_left_out"):
        return [_("The address check was not used")]
    if entry.activity_type == activity_events.DataExported.activity_type:
        return list(_export_lines(entry))
    if entry.activity_type == activity_events.FieldTypesGuessed.activity_type:
        return list(_guessed_type_lines(entry))
    if entry.details.get("recheck"):
        return list(_recheck_lines(entry.details["recheck"]))
    changes = entry.details.get("changes")
    if not isinstance(changes, dict):
        return []
    if entry.activity_type.startswith("targets."):
        return list(_target_lines(changes))
    return list(_field_lines(changes))


def _export_lines(entry: ActivityLogEntry) -> Iterator[str]:
    statuses = entry.details.get("statuses")
    if statuses:
        labels = {_as_stored(status): label for status, label in respondent_status_labels.items()}
        yield _("Statuses: %(statuses)s", statuses=", ".join(str(labels.get(status, status)) for status in statuses))


def _guessed_type_lines(entry: ActivityLogEntry) -> Iterator[str]:
    for field_key, field_type in entry.details.get("types", {}).items():
        yield f"{field_key}: {_value_text('field_type', field_type)}"


def _recheck_lines(recheck: Mapping[str, int]) -> Iterator[str]:
    yield _("Addresses that are OK: %(count)s", count=recheck.get("ok", 0))
    yield _("Addresses to check: %(count)s", count=recheck.get("check", 0))
    yield _("Respondents whose result changed: %(count)s", count=recheck.get("changed", 0))
    yield _("Decisions of Bad that were cleared: %(count)s", count=recheck.get("bad_decisions_cleared", 0))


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
    if changes.get("reordered"):
        yield _("Changed the order")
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


@_sentence_for(activity_events.RespondentsImported)
def _respondents_imported(entry: ActivityLogEntry, who: str, names: Names) -> str:
    count = _count(entry, "added")
    if entry.details.get("replaced_existing"):
        return ngettext(
            "%(who)s replaced the respondents with %(num)s person from a CSV",
            "%(who)s replaced the respondents with %(num)s people from a CSV",
            count,
            who=who,
        )
    return ngettext(
        "%(who)s imported %(num)s respondent from a CSV",
        "%(who)s imported %(num)s respondents from a CSV",
        count,
        who=who,
    )


@_sentence_for(activity_events.RespondentCreated)
def _respondent_created(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s added the respondent %(name)s", who=who, name=names.respondent(entry))


@_sentence_for(activity_events.RespondentEdited)
def _respondent_edited(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s edited the details of %(name)s", who=who, name=names.respondent(entry))


@_sentence_for(activity_events.RespondentStatusChanged)
def _respondent_status_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s changed the status of %(name)s from %(old_status)s to %(status)s",
        who=who,
        name=names.respondent(entry),
        old_status=_label(entry, "old_status", respondent_status_labels),
        status=_label(entry, "status", respondent_status_labels),
    )


@_sentence_for(activity_events.RespondentDeleted)
def _respondent_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted the personal data of a respondent", who=who)


@_sentence_for(activity_events.RespondentCommentAdded)
def _respondent_comment_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s left a comment on %(name)s", who=who, name=names.respondent(entry))


@_sentence_for(activity_events.RespondentsReset)
def _respondents_reset(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return ngettext(
        "%(who)s reset %(num)s respondent to the pool",
        "%(who)s reset %(num)s respondents to the pool",
        _count(entry),
        who=who,
    )


@_sentence_for(activity_events.AllRespondentsDeleted)
def _all_respondents_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted all the respondents (%(count)s)", who=who, count=_count(entry))


_TEST_SELECTIONS = {SelectionTaskType.TEST_SELECT_GSHEET.value, SelectionTaskType.TEST_SELECT_FROM_DB.value}
_REPLACEMENT_SELECTIONS = {
    SelectionTaskType.SELECT_REPLACEMENT_GSHEET.value,
    SelectionTaskType.SELECT_REPLACEMENT_FROM_DB.value,
}


@_sentence_for(activity_events.SelectionStarted)
def _selection_started(entry: ActivityLogEntry, who: str, names: Names) -> str:
    task_type = _text(entry, "task_type")
    if task_type in _TEST_SELECTIONS:
        return _("%(who)s started a test selection", who=who)
    if task_type in _REPLACEMENT_SELECTIONS:
        return _("%(who)s started a replacement selection", who=who)
    return _("%(who)s started a selection", who=who)


@_sentence_for(activity_events.SelectionCompleted)
def _selection_completed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    task_type, count = _text(entry, "task_type"), _count(entry, "selected_count")
    if task_type in _TEST_SELECTIONS:
        return _("%(who)s's test selection finished. People selected: %(count)s", who=who, count=count)
    if task_type in _REPLACEMENT_SELECTIONS:
        return _("%(who)s's replacement selection finished. People selected: %(count)s", who=who, count=count)
    return _("%(who)s's selection finished. People selected: %(count)s", who=who, count=count)


_FAILURE_REASONS = {
    activity_events.RunFailureReason.ERROR: _l("something went wrong"),
    activity_events.RunFailureReason.BLOCKED: _l("another task was already writing to the project"),
    activity_events.RunFailureReason.TIMED_OUT: _l("it took too long"),
    activity_events.RunFailureReason.NOT_STARTED: _l("it could not be started"),
    activity_events.RunFailureReason.STOPPED: _l("it stopped unexpectedly"),
}


@_sentence_for(activity_events.SelectionFailed)
def _selection_failed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    task_type = _text(entry, "task_type")
    reason = _label(entry, "reason", _FAILURE_REASONS) or _("something went wrong")
    if task_type == SelectionTaskType.DELETE_OLD_TABS.value:
        return _("Deleting old tabs from the Google Sheet failed: %(reason)s", reason=reason)
    if task_type in _TEST_SELECTIONS:
        return _("A test selection failed: %(reason)s", reason=reason)
    if task_type in _REPLACEMENT_SELECTIONS:
        return _("A replacement selection failed: %(reason)s", reason=reason)
    return _("A selection failed: %(reason)s", reason=reason)


@_sentence_for(activity_events.SelectionCancelled)
def _selection_cancelled(entry: ActivityLogEntry, who: str, names: Names) -> str:
    task_type = _text(entry, "task_type")
    if task_type == SelectionTaskType.DELETE_OLD_TABS.value:
        return _("%(who)s cancelled deleting old tabs from the Google Sheet", who=who)
    if task_type in _TEST_SELECTIONS:
        return _("%(who)s cancelled a test selection", who=who)
    if task_type in _REPLACEMENT_SELECTIONS:
        return _("%(who)s cancelled a replacement selection", who=who)
    return _("%(who)s cancelled a selection", who=who)


@_sentence_for(activity_events.OldTabsDeleted)
def _old_tabs_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return ngettext(
        "%(who)s deleted %(num)s old tab from the Google Sheet",
        "%(who)s deleted %(num)s old tabs from the Google Sheet",
        _count(entry),
        who=who,
    )


_EXPORTED_DATA = {
    activity_events.ExportedData.RESPONDENTS: _l("the respondents"),
    activity_events.ExportedData.SELECTED: _l("the people selected"),
    activity_events.ExportedData.REMAINING: _l("the remaining respondents"),
    activity_events.ExportedData.TARGETS: _l("the targets"),
    activity_events.ExportedData.DASHBOARD: _l("the dashboard"),
    activity_events.ExportedData.SELECTION_REPORT: _l("the report on a selection"),
    activity_events.ExportedData.INVITED_ADDRESSES: _l("the invited addresses"),
}


@_sentence_for(activity_events.DataExported)
def _data_exported(entry: ActivityLogEntry, who: str, names: Names) -> str:
    what = _label(entry, "what", _EXPORTED_DATA) or _("some data")
    if entry.details.get("count") is not None:
        what = _("%(what)s (%(count)s)", what=what, count=_count(entry))
    if _text(entry, "destination") == activity_events.ExportDestination.GSHEET.value:
        return _("%(who)s exported %(what)s to Google Sheets", who=who, what=what)
    return _("%(who)s downloaded %(what)s as a CSV", who=who, what=what)


@_sentence_for(activity_events.AutoExportTurnedOn)
def _auto_export_turned_on(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s turned on the automatic export to Google Sheets", who=who)


@_sentence_for(activity_events.AutoExportTurnedOff)
def _auto_export_turned_off(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s turned off the automatic export to Google Sheets", who=who)


@_sentence_for(activity_events.AutoExportFailed)
def _auto_export_failed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("The automatic export to Google Sheets stopped working")


@_sentence_for(activity_events.AutoExportRecovered)
def _auto_export_recovered(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("The automatic export to Google Sheets is working again")


def _page_name(entry: ActivityLogEntry) -> str:
    return _text(entry, "page_name") or _("a registration page")


@_sentence_for(activity_events.RegistrationPageCreated)
def _page_created(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s created the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.RegistrationPageDuplicated)
def _page_duplicated(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s created the registration page %(page)s as a copy of %(source)s",
        who=who,
        page=_page_name(entry),
        source=_text(entry, "source_page_name"),
    )


@_sentence_for(activity_events.RegistrationPageDeleted)
def _page_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.RegistrationPageEdited)
def _page_edited(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s edited the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.FormGenerationTurnedOn)
def _form_generation_on(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s set the form of the registration page %(page)s to be generated from the questions",
        who=who,
        page=_page_name(entry),
    )


@_sentence_for(activity_events.FormGenerationTurnedOff)
def _form_generation_off(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s set the form of the registration page %(page)s to be edited by hand", who=who, page=_page_name(entry)
    )


@_sentence_for(activity_events.MultiplePagesAllowed)
def _multiple_pages_allowed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s allowed more than one registration page", who=who)


@_sentence_for(activity_events.MultiplePagesDisallowed)
def _multiple_pages_disallowed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s limited the project to one registration page", who=who)


@_sentence_for(activity_events.RegistrationPagePublished)
def _page_published(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s published the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.RegistrationPageUnpublished)
def _page_unpublished(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s unpublished the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.RegistrationPageClosed)
def _page_closed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    if _text(entry, "cause") == activity_events.PageStatusCause.ARCHIVING.value:
        return _(
            "%(who)s closed the registration page %(page)s by archiving the project", who=who, page=_page_name(entry)
        )
    return _("%(who)s closed the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.RegistrationPageReopened)
def _page_reopened(entry: ActivityLogEntry, who: str, names: Names) -> str:
    if entry.details.get("to_test"):
        return _("%(who)s reopened the registration page %(page)s in test mode", who=who, page=_page_name(entry))
    return _("%(who)s reopened the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.AutoReplyTurnedOn)
def _auto_reply_on(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s turned on the auto-reply of the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.AutoReplyTurnedOff)
def _auto_reply_off(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s turned off the auto-reply of the registration page %(page)s", who=who, page=_page_name(entry))


@_sentence_for(activity_events.AutoReplyTemplateChanged)
def _auto_reply_template_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s changed which email the registration page %(page)s sends as its auto-reply",
        who=who,
        page=_page_name(entry),
    )


@_sentence_for(activity_events.RespondentFieldAdded)
def _respondent_field_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s added the question %(field)s", who=who, field=_text(entry, "field_key"))


@_sentence_for(activity_events.RespondentFieldChanged)
def _respondent_field_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the question %(field)s", who=who, field=_text(entry, "field_key"))


@_sentence_for(activity_events.RespondentFieldDeleted)
def _respondent_field_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted the question %(field)s", who=who, field=_text(entry, "field_key"))


@_sentence_for(activity_events.RespondentFieldsAdded)
def _respondent_fields_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    keys = entry.details.get("field_keys") or []
    return ngettext(
        "%(who)s added %(num)s question: %(fields)s",
        "%(who)s added %(num)s questions: %(fields)s",
        len(keys),
        who=who,
        fields=", ".join(keys),
    )


@_sentence_for(activity_events.FieldTypesGuessed)
def _field_types_guessed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s set the types of questions from the answers given", who=who)


@_sentence_for(activity_events.FormItemsReordered)
def _form_items_reordered(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the order of the questions", who=who)


def _heading(entry: ActivityLogEntry) -> str:
    return _text(entry, "heading") or _("with no heading")


@_sentence_for(activity_events.ContentBlockAdded)
def _content_block_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s added text to the registration questions: %(heading)s", who=who, heading=_heading(entry))


@_sentence_for(activity_events.ContentBlockChanged)
def _content_block_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed text among the registration questions: %(heading)s", who=who, heading=_heading(entry))


@_sentence_for(activity_events.ContentBlockDeleted)
def _content_block_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted text from the registration questions: %(heading)s", who=who, heading=_heading(entry))


@_sentence_for(activity_events.TargetSourceConfigured)
def _target_source_configured(entry: ActivityLogEntry, who: str, names: Names) -> str:
    method = _label(entry, "derivation", DERIVATION_TYPE_LABELS)
    if method:
        return _(
            "%(who)s linked the target %(target)s to the questions (%(method)s)",
            who=who,
            target=_text(entry, "target_name"),
            method=method,
        )
    return _(
        "%(who)s linked the target %(target)s to the question %(field)s",
        who=who,
        target=_text(entry, "target_name"),
        field=_text(entry, "field_key"),
    )


@_sentence_for(activity_events.FieldAdopted)
def _field_adopted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s linked the target %(target)s to the question %(field)s",
        who=who,
        target=_text(entry, "target_name"),
        field=_text(entry, "field_key"),
    )


@_sentence_for(activity_events.TargetResynced)
def _target_resynced(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s updated the options of %(field)s from the target %(target)s",
        who=who,
        field=_text(entry, "field_key"),
        target=_text(entry, "target_name"),
    )


@_sentence_for(activity_events.TargetSourceUnlinked)
def _target_source_unlinked(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s unlinked the target %(target)s from its question", who=who, target=_text(entry, "target_name"))


@_sentence_for(activity_events.LargeMappingUploaded)
def _large_mapping_uploaded(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s uploaded a mapping file for %(field)s with %(count)s rows",
        who=who,
        field=_text(entry, "field_key"),
        count=_count(entry),
    )


@_sentence_for(activity_events.DerivedFieldRecomputed)
def _derived_field_recomputed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s worked out %(field)s again for every respondent. Values changed: %(count)s",
        who=who,
        field=_text(entry, "field_key"),
        count=_count(entry),
    )


@_sentence_for(activity_events.SelectionSettingsChanged)
def _selection_settings_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the selection settings", who=who)


@_sentence_for(activity_events.CSVConfigChanged)
def _csv_config_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the settings for CSV files", who=who)


@_sentence_for(activity_events.GSheetConfigured)
def _g_sheet_configured(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s set up the project's Google Sheet", who=who)


@_sentence_for(activity_events.GSheetConfigChanged)
def _g_sheet_config_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the settings of the project's Google Sheet", who=who)


@_sentence_for(activity_events.RegistrationImageAdded)
def _registration_image_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s added an image for the registration pages", who=who)


@_sentence_for(activity_events.RegistrationImageAltTextChanged)
def _registration_image_alt_text_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s changed the alt text of a registration page image", who=who)


@_sentence_for(activity_events.RegistrationImageDeleted)
def _registration_image_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted a registration page image", who=who)


@_sentence_for(activity_events.RegistrationDocumentAdded)
def _registration_document_added(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s added the document %(label)s for the registration pages", who=who, label=_text(entry, "label"))


@_sentence_for(activity_events.RegistrationDocumentRelabelled)
def _registration_document_relabelled(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s renamed the registration page document %(old_label)s to %(label)s",
        who=who,
        old_label=_text(entry, "old_label"),
        label=_text(entry, "label"),
    )


@_sentence_for(activity_events.RegistrationDocumentDeleted)
def _registration_document_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted the registration page document %(label)s", who=who, label=_text(entry, "label"))


@_sentence_for(activity_events.EmailTemplateCreated)
def _email_template_created(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s created the email %(name)s", who=who, name=_text(entry, "template_name"))


@_sentence_for(activity_events.EmailTemplateChanged)
def _email_template_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s edited the email %(name)s", who=who, name=_text(entry, "template_name"))


@_sentence_for(activity_events.EmailTemplateDeleted)
def _email_template_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted the email %(name)s", who=who, name=_text(entry, "template_name"))


@_sentence_for(activity_events.AddressCheckTurnedOn)
def _address_check_turned_on(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s turned on the address check", who=who)


@_sentence_for(activity_events.AddressCheckTurnedOff)
def _address_check_turned_off(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s turned off the address check", who=who)


@_sentence_for(activity_events.AddressCheckQuestionsChanged)
def _address_check_questions_changed(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s changed the questions the address check uses to %(fields)s",
        who=who,
        fields=", ".join([_text(entry, "postcode_field_key"), *entry.details.get("address_line_field_keys", [])]),
    )


@_sentence_for(activity_events.InvitedAddressesReplaced)
def _invited_addresses_replaced(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s uploaded the invited addresses (%(count)s)", who=who, count=_count(entry))


@_sentence_for(activity_events.InvitedAddressesDeleted)
def _invited_addresses_deleted(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s deleted all the invited addresses (%(count)s)", who=who, count=_count(entry))


@_sentence_for(activity_events.AddressCheckDecided)
def _address_check_decided(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _(
        "%(who)s decided the address check of %(name)s: %(decision)s",
        who=who,
        name=names.respondent(entry),
        decision=_label(entry, "decision", address_check_decision_labels),
    )


@_sentence_for(activity_events.AddressCheckDecisionCleared)
def _address_check_decision_cleared(entry: ActivityLogEntry, who: str, names: Names) -> str:
    return _("%(who)s cleared the address check decision for %(name)s", who=who, name=names.respondent(entry))
