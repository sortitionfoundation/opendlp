"""ABOUTME: Unit tests that every way a respondent is created or edited runs the address check
ABOUTME: Manual entry, import, registration, backoffice edit, and erasure; every address is made up"""

import pytest

from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
)
from opendlp.domain.respondent_field_schema import FieldOnRegistrationPage
from opendlp.domain.value_objects import AssemblyStatus, RespondentAction
from opendlp.service_layer import respondent_service
from opendlp.service_layer.registration_submission_service import submit_registration_by_assembly_id
from tests.unit.address_check_helpers import (
    POSTCODE,
    add_admin,
    add_invited,
    add_project,
    add_question,
    add_respondent,
    configure,
)

MATCHING = {"postcode": POSTCODE, "line1": "12 High St", "line2": ""}
NOT_MATCHING = {"postcode": POSTCODE, "line1": "99 Nowhere Lane", "line2": ""}


@pytest.fixture
def project(uow):
    """A project with the check on and one invited address."""
    assembly = add_project(uow)
    configure(assembly, enabled=True)
    return {"user": add_admin(uow), "assembly": assembly, "invited": add_invited(uow, assembly, "12 HIGH STREET")}


def _address_comments(respondent):
    return [c for c in respondent.comments if c.action is RespondentAction.ADDRESS_CHECK]


class TestManualEntry:
    def test_a_new_respondent_is_checked(self, uow, project):
        created = respondent_service.create_respondent(
            uow, project["user"].id, project["assembly"].id, "R1", dict(MATCHING)
        )
        assert created.address_check is AddressCheckState.OK
        assert created.address_check_matched_id == project["invited"].id
        assert _address_comments(created) == []
        assert uow.invited_address_locks == [(project["assembly"].id, True)]

    def test_an_address_not_on_the_list_waits_for_a_decision(self, uow, project):
        created = respondent_service.create_respondent(
            uow, project["user"].id, project["assembly"].id, "R1", dict(NOT_MATCHING)
        )
        assert created.address_check is AddressCheckState.CHECK
        assert created.address_check_reason is AddressCheckReason.NO_NUMBER_MATCH

    def test_nothing_is_checked_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        created = respondent_service.create_respondent(
            uow, project["user"].id, project["assembly"].id, "R1", dict(MATCHING)
        )
        assert uow.invited_address_locks == []
        assert created.address_check is AddressCheckState.NOT_CHECKED


IMPORT_ROWS = [
    {"id": "R1", **MATCHING},
    {"id": "R2", **NOT_MATCHING},
    {"id": "R3", "postcode": "QQ1 1QQ", "line1": "1 Lost Lane", "line2": ""},
]


class TestImport:
    def _import(self, uow, project):
        respondent_service.import_respondents_from_rows(
            uow,
            project["user"].id,
            project["assembly"].id,
            ["id", "postcode", "line1", "line2"],
            [dict(row) for row in IMPORT_ROWS],
            id_column="id",
        )
        return {r.external_id: r for r in uow.respondents.get_by_assembly_id(project["assembly"].id)}

    def test_every_imported_respondent_is_checked(self, uow, project):
        imported = self._import(uow, project)
        assert {key: r.address_check for key, r in imported.items()} == {
            "R1": AddressCheckState.OK,
            "R2": AddressCheckState.CHECK,
            "R3": AddressCheckState.CHECK,
        }
        assert imported["R3"].address_check_reason is AddressCheckReason.POSTCODE_NOT_ON_LIST
        assert uow.invited_address_locks == [(project["assembly"].id, True)]

    def test_nothing_is_checked_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        imported = self._import(uow, project)
        assert {r.address_check for r in imported.values()} == {AddressCheckState.NOT_CHECKED}


class TestRegistration:
    @pytest.fixture
    def published(self, uow, project):
        project["assembly"].status = AssemblyStatus.ACTIVE
        for definition in uow.respondent_field_definitions.list_by_assembly(project["assembly"].id):
            definition.on_registration_page = (
                FieldOnRegistrationPage.YES_OPTIONAL
                if definition.field_key == "line2"
                else FieldOnRegistrationPage.YES_REQUIRED
            )
        return project

    def test_a_registration_is_checked(self, uow, published):
        result = submit_registration_by_assembly_id(
            uow, assembly_id=published["assembly"].id, form_data=dict(MATCHING), is_test=False
        )
        assert result.respondent.address_check is AddressCheckState.OK
        assert uow.invited_address_locks == [(published["assembly"].id, True)]

    def test_a_registration_from_an_address_not_invited_is_still_accepted(self, uow, published):
        result = submit_registration_by_assembly_id(
            uow, assembly_id=published["assembly"].id, form_data=dict(NOT_MATCHING), is_test=False
        )
        assert result.respondent is not None
        assert result.respondent.address_check is AddressCheckState.CHECK

    def test_a_test_submission_is_checked_too(self, uow, published):
        result = submit_registration_by_assembly_id(
            uow, assembly_id=published["assembly"].id, form_data=dict(MATCHING), is_test=True
        )
        assert result.respondent.address_check is AddressCheckState.OK


class TestEdit:
    def _edit(self, uow, project, respondent, attributes):
        respondent_service.update_respondent(
            uow, project["user"].id, project["assembly"].id, respondent.id, "corrected", attributes=attributes
        )

    def test_editing_the_address_runs_the_check_again(self, uow, project):
        respondent = add_respondent(
            uow, project["assembly"], "99 Nowhere Lane", address_check_calc=AddressCheckCalc.CHECK
        )

        self._edit(uow, project, respondent, {"line1": "12 High Street"})

        assert respondent.address_check is AddressCheckState.OK
        assert respondent.address_check_matched_id == project["invited"].id
        assert _address_comments(respondent) == []
        assert uow.invited_address_locks == [(project["assembly"].id, True)]

    def test_editing_the_address_clears_a_decision_made_about_the_old_one(self, uow, project):
        respondent = add_respondent(
            uow,
            project["assembly"],
            "12 High St",
            address_check_calc=AddressCheckCalc.OK,
            address_check_decision=AddressCheckDecision.BAD,
        )

        self._edit(uow, project, respondent, {"postcode": "QQ1 1QQ"})

        assert respondent.address_check_decision is AddressCheckDecision.NONE
        assert respondent.address_check is AddressCheckState.CHECK
        (comment,) = _address_comments(respondent)
        assert comment.author_id == project["user"].id
        assert comment.text == "Address check: BAD → CHECK. Decision cleared: the address was edited"

    def test_editing_something_else_leaves_the_check_and_the_decision_alone(self, uow, project):
        add_question(uow, project["assembly"], "notes")
        respondent = add_respondent(
            uow,
            project["assembly"],
            "99 Nowhere Lane",
            address_check_calc=AddressCheckCalc.OK,
            address_check_decision=AddressCheckDecision.BAD,
        )

        self._edit(uow, project, respondent, {"notes": "rang back"})

        assert respondent.address_check_calc is AddressCheckCalc.OK
        assert respondent.address_check is AddressCheckState.BAD
        assert _address_comments(respondent) == []

    def test_an_edit_that_only_changes_spacing_or_case_is_not_an_address_change(self, uow, project):
        respondent = add_respondent(
            uow, project["assembly"], "99 Nowhere Lane", address_check_decision=AddressCheckDecision.OK
        )

        self._edit(uow, project, respondent, {"line1": "99 Nowhere Lane "})

        assert respondent.address_check_decision is AddressCheckDecision.OK

    def test_nothing_happens_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        respondent = add_respondent(
            uow, project["assembly"], "99 Nowhere Lane", address_check_decision=AddressCheckDecision.BAD
        )

        self._edit(uow, project, respondent, {"line1": "12 High Street"})

        assert respondent.address_check_decision is AddressCheckDecision.BAD
        assert respondent.address_check_calc is AddressCheckCalc.NOT_CHECKED


class TestErasure:
    def test_blanking_a_respondent_clears_their_address_check(self, uow, project):
        respondent = add_respondent(
            uow,
            project["assembly"],
            "12 High St",
            address_check_calc=AddressCheckCalc.OK,
            address_check_reason=AddressCheckReason.NONE,
            address_check_decision=AddressCheckDecision.BAD,
            address_check_matched_id=project["invited"].id,
        )

        respondent_service.delete_respondent(
            uow, project["user"].id, project["assembly"].id, respondent.id, "asked to be forgotten"
        )

        assert respondent.address_check is AddressCheckState.NOT_CHECKED
        assert respondent.address_check_decision is AddressCheckDecision.NONE
        assert respondent.address_check_matched_id is None
        assert uow.invited_addresses.get(project["invited"].id) is not None
