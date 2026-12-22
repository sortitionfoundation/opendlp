"""ABOUTME: Unit tests for turning activity log entries into sentences
ABOUTME: Checks that every activity type has one, that old entries still read, and the wording of the lines of changes"""

import uuid

import pytest

from opendlp.domain.activity_events import (
    AddressCheckTurnedOn,
    AutoExportFailed,
    AutoExportRecovered,
    CreatedFrom,
    DataExported,
    DataSourcesChanged,
    ExportDestination,
    ExportedData,
    FieldTypesGuessed,
    ProjectCreated,
    ProjectDetailsChanged,
    RespondentStatusChanged,
    RunFailureReason,
    SelectionFailed,
    SelectionStarted,
    TargetSourceConfigured,
    TargetsSaved,
    TeamMemberRoleChanged,
)
from opendlp.domain.activity_log import ActivityLogEntry, Actor
from opendlp.domain.assembly import Assembly
from opendlp.domain.respondent_field_schema import FieldType
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, RespondentStatus, SelectionTaskType
from opendlp.service_layer.activity_log_text import Names, describe, describe_changes, has_sentence
from tests.fakes.activity import EVENT_CLASSES, entry_for, sample_event

ASSEMBLY_ID = uuid.uuid4()

# What happened by itself.
NAMES_NOBODY = {SelectionFailed, AutoExportFailed, AutoExportRecovered}


def _user(uow, name):
    user = User(
        email=f"{name}@example.com",
        global_role=GlobalRole.USER,
        first_name=name,
        password_hash="hash",  # pragma: allowlist secret
    )
    uow.users.add(user)
    return user


@pytest.mark.parametrize("event_class", EVENT_CLASSES, ids=lambda c: c.__name__)
class TestEveryActivityType:
    def test_has_a_sentence_naming_who_did_it(self, uow, event_class):
        sam = _user(uow, "Sam")
        assert has_sentence(event_class.activity_type)
        sentence = describe(entry_for(sample_event(event_class), Actor.user(sam.id)), Names(uow))
        assert event_class in NAMES_NOBODY or "Sam" in sentence

    def test_an_entry_without_the_details_still_reads(self, uow, event_class):
        entry = ActivityLogEntry(ASSEMBLY_ID, event_class.activity_type, Actor.system())
        sentence = describe(entry, Names(uow))
        assert "None" not in sentence
        assert describe_changes(entry) == []


def _describe(uow, event):
    return describe(entry_for(event, Actor.user(_user(uow, "Sam").id)), Names(uow))


def _changes(event):
    return describe_changes(entry_for(event, Actor.system()))


def test_says_what_a_project_was_created_from(uow):
    sentence = _describe(uow, ProjectCreated(ASSEMBLY_ID, how=CreatedFrom.TARGETS_CSV))
    assert sentence == "Sam created the project from a CSV of targets"


def test_calls_a_role_what_the_interface_calls_it(uow):
    event = TeamMemberRoleChanged(
        ASSEMBLY_ID, _user(uow, "Kit").id, old_role=AssemblyRole.READ_ONLY, role=AssemblyRole.ASSEMBLY_MANAGER
    )
    assert _describe(uow, event) == "Sam changed the role of Kit from Read Only (all data) to Project Manager"


def test_someone_deleted_since_is_called_that(uow):
    event = TeamMemberRoleChanged(ASSEMBLY_ID, uuid.uuid4(), AssemblyRole.READ_ONLY, AssemblyRole.ASSEMBLY_MANAGER)
    assert "the role of a deleted user" in _describe(uow, event)


def test_the_lines_of_a_change_to_the_details():
    event = ProjectDetailsChanged(
        ASSEMBLY_ID,
        changes={
            "title": ["Old", "New"],
            "question": {"old_length": 10, "new_length": 900},
            "first_assembly_date": [None, "2027-01-02"],
            "reply_to_email": None,
        },
    )
    assert _changes(event) == [
        "Title: Old → New",
        "Framing question: from 10 to 900 characters",
        "First event date: nothing → 2027-01-02",
        "Reply-to email changed",
    ]


def test_the_lines_of_a_change_of_data_source():
    event = DataSourcesChanged(ASSEMBLY_ID, changes={"data_source": ["", "gsheet"], "targets_source": ["csv", ""]})
    assert _changes(event) == [
        "Data source: Decide later → In Google Sheets",
        "Target data source: Import from CSV → Decide later",
    ]


def test_the_lines_of_a_change_to_the_targets():
    event = TargetsSaved(
        ASSEMBLY_ID,
        changes={
            "added": ["Age"],
            "removed": ["Region"],
            "changed": {
                "Gender": {
                    "name": ["Sex", "Gender"],
                    "values": {"added": ["Other"], "changed": {"Woman": {"min": [1, 3]}}},
                }
            },
        },
    )
    assert _changes(event) == [
        "Added Age",
        "Removed Region",
        "Gender, Name: Sex → Gender",
        "Added Gender / Other",
        "Gender / Woman, Min: 1 → 3",
    ]


class TestARespondent:
    def _sentence(self, uow, status=RespondentStatus.CONFIRMED):
        assembly = Assembly(title="Climate")
        respondent = Respondent(
            assembly_id=assembly.id, external_id="R1", email="jo.bloggs@example.com", selection_status=status
        )
        uow.assemblies.add(assembly)
        uow.respondents.add(respondent)
        event = RespondentStatusChanged(
            assembly.id, respondent.id, old_status=RespondentStatus.SELECTED, status=RespondentStatus.CONFIRMED
        )
        return _describe(uow, event)

    def test_is_named_as_they_are_now(self, uow):
        assert self._sentence(uow) == "Sam changed the status of jo.bloggs from Selected to Confirmed"

    def test_is_not_named_once_erased(self, uow):
        sentence = self._sentence(uow, RespondentStatus.DELETED)
        assert sentence == "Sam changed the status of a deleted respondent from Selected to Confirmed"


def test_says_which_kind_of_selection_and_why_it_failed(uow):
    event = SelectionFailed(
        ASSEMBLY_ID, uuid.uuid4(), SelectionTaskType.TEST_SELECT_GSHEET, reason=RunFailureReason.TIMED_OUT
    )
    assert _describe(uow, event) == "A test selection failed: it took too long"


def test_says_when_the_address_check_was_left_out(uow):
    event = SelectionStarted(
        ASSEMBLY_ID,
        uuid.uuid4(),
        SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
        has_comment=False,
        address_check_left_out=True,
    )
    assert _describe(uow, event) == "Sam started a replacement selection"
    assert _changes(event) == ["The address check was not used"]


def test_says_what_was_exported_and_how_much_of_it(uow):
    event = DataExported(
        ASSEMBLY_ID,
        what=ExportedData.RESPONDENTS,
        destination=ExportDestination.CSV,
        count=30,
        statuses=(RespondentStatus.SELECTED, RespondentStatus.CONFIRMED),
    )
    assert _describe(uow, event) == "Sam downloaded the respondents (30) as a CSV"
    assert _changes(event) == ["Statuses: Selected, Confirmed"]


def test_says_what_checking_the_addresses_again_found(uow):
    event = AddressCheckTurnedOn(ASSEMBLY_ID, recheck={"ok": 5, "check": 2, "changed": 7, "bad_decisions_cleared": 0})
    assert _changes(event) == [
        "Addresses that are OK: 5",
        "Addresses to check: 2",
        "Respondents whose result changed: 7",
        "Decisions of Bad that were cleared: 0",
    ]


def test_names_the_types_worked_out_for_questions(uow):
    event = FieldTypesGuessed(ASSEMBLY_ID, types={"age": FieldType.INTEGER})
    assert _changes(event) == ["age: Whole number"]


def test_a_target_linked_directly_names_the_question(uow):
    event = TargetSourceConfigured(
        ASSEMBLY_ID, category_id=uuid.uuid4(), target_name="Gender", field_key="gender", derivation=None
    )
    assert _describe(uow, event) == "Sam linked the target Gender to the question gender"
