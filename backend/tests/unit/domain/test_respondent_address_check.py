"""ABOUTME: Unit tests for the address check state a Respondent holds and the methods that change it
ABOUTME: Covers the value that counts, the matcher's write, a person's decision, and erasure"""

import uuid

import pytest

from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
    address_check_calc_labels,
    address_check_decision_labels,
    address_check_reason_labels,
    address_check_state_labels,
)
from opendlp.domain.address_matching import MatchResult
from opendlp.domain.respondents import Respondent, is_reserved_import_header, validate_no_field_name_collisions
from opendlp.domain.value_objects import RespondentAction, RespondentStatus

AUTHOR = uuid.uuid4()
ADDRESS = uuid.uuid4()
OTHER_ADDRESS = uuid.uuid4()

OK_RESULT = MatchResult(AddressCheckCalc.OK, AddressCheckReason.NONE, ADDRESS, ())
CHECK_RESULT = MatchResult(AddressCheckCalc.CHECK, AddressCheckReason.WORDS_DIFFER, None, ())


def respondent(**kwargs) -> Respondent:
    return Respondent(assembly_id=uuid.uuid4(), external_id="R1", **kwargs)


class TestTheValueThatCounts:
    @pytest.mark.parametrize(
        ("calc", "decision", "expected"),
        [
            (AddressCheckCalc.NOT_CHECKED, AddressCheckDecision.NONE, AddressCheckState.NOT_CHECKED),
            (AddressCheckCalc.OK, AddressCheckDecision.NONE, AddressCheckState.OK),
            (AddressCheckCalc.CHECK, AddressCheckDecision.NONE, AddressCheckState.CHECK),
            (AddressCheckCalc.NOT_CHECKED, AddressCheckDecision.OK, AddressCheckState.OK),
            (AddressCheckCalc.CHECK, AddressCheckDecision.OK, AddressCheckState.OK),
            (AddressCheckCalc.OK, AddressCheckDecision.OK, AddressCheckState.OK),
            (AddressCheckCalc.NOT_CHECKED, AddressCheckDecision.BAD, AddressCheckState.BAD),
            (AddressCheckCalc.CHECK, AddressCheckDecision.BAD, AddressCheckState.BAD),
            (AddressCheckCalc.OK, AddressCheckDecision.BAD, AddressCheckState.BAD),
        ],
    )
    def test_every_combination(self, calc, decision, expected):
        assert respondent(address_check_calc=calc, address_check_decision=decision).address_check is expected

    def test_a_new_respondent_is_not_checked(self):
        resp = respondent()
        assert resp.address_check is AddressCheckState.NOT_CHECKED
        assert resp.address_check_reason is AddressCheckReason.NONE
        assert resp.address_check_matched_id is None

    def test_waiting_means_check_or_not_checked(self):
        assert {state for state in AddressCheckState if state.is_waiting} == {
            AddressCheckState.CHECK,
            AddressCheckState.NOT_CHECKED,
        }

    def test_every_state_and_reason_has_a_label(self):
        assert set(address_check_state_labels) == set(AddressCheckState)
        assert set(address_check_reason_labels) == set(AddressCheckReason)

    def test_what_was_calculated_and_what_was_decided_have_labels_too(self):
        assert set(address_check_calc_labels) == set(AddressCheckCalc)
        assert set(address_check_decision_labels) == set(AddressCheckDecision)

    def test_a_label_reads_the_same_wherever_the_value_is_shown(self):
        assert str(address_check_calc_labels[AddressCheckCalc.CHECK]) == str(
            address_check_state_labels[AddressCheckState.CHECK]
        )
        assert str(address_check_decision_labels[AddressCheckDecision.BAD]) == str(
            address_check_state_labels[AddressCheckState.BAD]
        )


class TestRecordAddressCheck:
    def test_stores_the_matchers_result(self):
        resp = respondent()
        assert resp.record_address_check(OK_RESULT) is True
        assert resp.address_check_calc is AddressCheckCalc.OK
        assert resp.address_check_matched_id == ADDRESS

    def test_stores_the_reason_for_a_check(self):
        resp = respondent()
        resp.record_address_check(CHECK_RESULT)
        assert resp.address_check_reason is AddressCheckReason.WORDS_DIFFER
        assert resp.address_check_matched_id is None

    def test_says_when_nothing_changed(self):
        resp = respondent()
        resp.record_address_check(OK_RESULT)
        assert resp.record_address_check(OK_RESULT) is False

    def test_writes_no_comment(self):
        resp = respondent()
        resp.record_address_check(CHECK_RESULT)
        resp.record_address_check(OK_RESULT)
        assert resp.comments == []

    def test_never_changes_a_decision(self):
        resp = respondent(address_check_decision=AddressCheckDecision.BAD)
        resp.record_address_check(OK_RESULT)
        assert resp.address_check_decision is AddressCheckDecision.BAD
        assert resp.address_check is AddressCheckState.BAD
        assert resp.address_check_calc is AddressCheckCalc.OK

    def test_leaves_the_address_a_reviewer_picked(self):
        resp = respondent()
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR, matched_id=OTHER_ADDRESS)
        resp.record_address_check(OK_RESULT)
        assert resp.address_check_matched_id == OTHER_ADDRESS

    def test_clears_a_decision_when_told_who_overrode_it(self):
        resp = respondent(address_check_calc=AddressCheckCalc.CHECK, address_check_decision=AddressCheckDecision.OK)
        resp.record_address_check(CHECK_RESULT, clear_decision_by=AUTHOR, clear_reason="the address was edited")

        assert resp.address_check_decision is AddressCheckDecision.NONE
        assert resp.address_check is AddressCheckState.CHECK
        (comment,) = resp.comments
        assert comment.action is RespondentAction.ADDRESS_CHECK
        assert comment.author_id == AUTHOR
        assert comment.text == "Address check: OK → CHECK. Decision cleared: the address was edited"

    def test_clearing_takes_the_matchers_address(self):
        resp = respondent(address_check_decision=AddressCheckDecision.BAD)
        resp.record_address_check(OK_RESULT, clear_decision_by=AUTHOR, clear_reason="now on the list")
        assert resp.address_check is AddressCheckState.OK
        assert resp.address_check_matched_id == ADDRESS
        assert resp.comments[0].text == "Address check: BAD → OK. Decision cleared: now on the list"

    def test_with_no_decision_to_clear_there_is_no_comment(self):
        resp = respondent()
        resp.record_address_check(CHECK_RESULT, clear_decision_by=AUTHOR, clear_reason="the address was edited")
        assert resp.comments == []


class TestDecideAddressCheck:
    def test_ok_with_the_address_it_is(self):
        resp = respondent(address_check_calc=AddressCheckCalc.CHECK)
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR, matched_id=ADDRESS, note="Same flat")

        assert resp.address_check is AddressCheckState.OK
        assert resp.address_check_matched_id == ADDRESS
        (comment,) = resp.comments
        assert comment.action is RespondentAction.ADDRESS_CHECK
        assert comment.text == "Address check: CHECK → OK. Same flat"

    def test_ok_needs_no_address_and_no_note(self):
        resp = respondent(address_check_calc=AddressCheckCalc.CHECK)
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR)
        assert resp.address_check_matched_id is None
        assert resp.comments[0].text == "Address check: CHECK → OK."

    def test_ok_with_no_address_keeps_the_one_already_matched(self):
        """So that "who else is at this address" still finds them."""
        resp = respondent(address_check_calc=AddressCheckCalc.OK, address_check_matched_id=ADDRESS)
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR)
        assert resp.address_check_matched_id == ADDRESS

    def test_bad_forgets_any_matched_address(self):
        resp = respondent(address_check_calc=AddressCheckCalc.OK, address_check_matched_id=ADDRESS)
        resp.decide_address_check(AddressCheckDecision.BAD, AUTHOR, matched_id=ADDRESS)
        assert resp.address_check is AddressCheckState.BAD
        assert resp.address_check_matched_id is None

    def test_changing_a_decision_records_both_values(self):
        resp = respondent(address_check_calc=AddressCheckCalc.CHECK)
        resp.decide_address_check(AddressCheckDecision.BAD, AUTHOR)
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR, note="The client agreed")
        assert resp.comments[-1].text == "Address check: BAD → OK. The client agreed"

    def test_a_decision_on_an_unchecked_respondent_names_that(self):
        resp = respondent()
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR)
        assert resp.comments[0].text == "Address check: NOT CHECKED → OK."

    def test_none_is_not_a_decision(self):
        with pytest.raises(ValueError, match="OK or BAD"):
            respondent().decide_address_check(AddressCheckDecision.NONE, AUTHOR)

    def test_the_comment_holds_no_address(self):
        resp = respondent(attributes={"line1": "12 Secret Street", "postcode": "AB1 2CD"})
        resp.decide_address_check(AddressCheckDecision.BAD, AUTHOR)
        assert "Secret" not in resp.comments[0].text
        assert "AB1" not in resp.comments[0].text


class TestClearAddressCheckDecision:
    def test_the_calculated_value_counts_again(self):
        resp = respondent(address_check_calc=AddressCheckCalc.CHECK)
        resp.decide_address_check(AddressCheckDecision.OK, AUTHOR, matched_id=ADDRESS)
        resp.clear_address_check_decision(AUTHOR, note="Marked the wrong person")

        assert resp.address_check is AddressCheckState.CHECK
        assert resp.address_check_matched_id is None
        assert resp.comments[-1].text == "Address check: OK → CHECK. Decision cleared. Marked the wrong person"

    def test_with_no_decision_nothing_happens(self):
        resp = respondent(address_check_calc=AddressCheckCalc.OK, address_check_matched_id=ADDRESS)
        resp.clear_address_check_decision(AUTHOR)
        assert resp.comments == []
        assert resp.address_check_matched_id == ADDRESS


class TestErasureAndCopies:
    def test_deleting_personal_data_empties_all_four(self):
        resp = respondent(
            address_check_calc=AddressCheckCalc.CHECK,
            address_check_reason=AddressCheckReason.FLAT_DIFFERS,
            address_check_decision=AddressCheckDecision.OK,
            address_check_matched_id=ADDRESS,
        )
        resp.delete_personal_data(AUTHOR, "Asked to be forgotten")

        assert resp.selection_status is RespondentStatus.DELETED
        assert resp.address_check_calc is AddressCheckCalc.NOT_CHECKED
        assert resp.address_check_reason is AddressCheckReason.NONE
        assert resp.address_check_decision is AddressCheckDecision.NONE
        assert resp.address_check_matched_id is None

    def test_a_detached_copy_carries_all_four(self):
        resp = respondent(
            address_check_calc=AddressCheckCalc.CHECK,
            address_check_reason=AddressCheckReason.FLAT_DIFFERS,
            address_check_decision=AddressCheckDecision.OK,
            address_check_matched_id=ADDRESS,
        )
        copy = resp.create_detached_copy()
        assert copy.address_check_calc is AddressCheckCalc.CHECK
        assert copy.address_check_reason is AddressCheckReason.FLAT_DIFFERS
        assert copy.address_check_decision is AddressCheckDecision.OK
        assert copy.address_check_matched_id == ADDRESS


class TestReservedNames:
    @pytest.mark.parametrize(
        "name",
        [
            "address_check",
            "Address Check",
            "address_check_calc",
            "address_check_reason",
            "address_check_decision",
            "address_check_matched_id",
        ],
    )
    def test_the_address_check_names_cannot_be_questions(self, name):
        with pytest.raises(ValueError, match="reserved"):
            validate_no_field_name_collisions([name])

    def test_an_import_column_called_address_check_is_reserved(self):
        assert is_reserved_import_header("address_check") is True

    def test_other_address_names_are_free(self):
        validate_no_field_name_collisions(["address_line_1", "address_checked_by"])


class TestAvailableForSelection:
    @pytest.mark.parametrize(
        ("calc", "decision", "available"),
        [
            (AddressCheckCalc.OK, AddressCheckDecision.NONE, True),
            (AddressCheckCalc.CHECK, AddressCheckDecision.OK, True),
            (AddressCheckCalc.CHECK, AddressCheckDecision.NONE, False),
            (AddressCheckCalc.OK, AddressCheckDecision.BAD, False),
            (AddressCheckCalc.NOT_CHECKED, AddressCheckDecision.NONE, False),
        ],
    )
    def test_with_the_check_on_only_ok_is_available(self, calc, decision, available):
        respondent = Respondent(
            assembly_id=uuid.uuid4(), external_id="R1", address_check_calc=calc, address_check_decision=decision
        )
        assert respondent.is_available_for_selection(address_check=True) is available

    @pytest.mark.parametrize("calc", list(AddressCheckCalc))
    @pytest.mark.parametrize("decision", list(AddressCheckDecision))
    def test_with_the_check_off_the_address_check_is_ignored(self, calc, decision):
        respondent = Respondent(
            assembly_id=uuid.uuid4(), external_id="R1", address_check_calc=calc, address_check_decision=decision
        )
        assert respondent.is_available_for_selection(address_check=False) is True

    def test_an_ok_address_does_not_make_an_ineligible_respondent_available(self):
        respondent = Respondent(
            assembly_id=uuid.uuid4(), external_id="R1", address_check_calc=AddressCheckCalc.OK, eligible=False
        )
        assert respondent.is_available_for_selection(address_check=True) is False

    def test_nor_one_who_is_not_in_the_pool(self):
        respondent = Respondent(
            assembly_id=uuid.uuid4(),
            external_id="R1",
            address_check_calc=AddressCheckCalc.OK,
            selection_status=RespondentStatus.SELECTED,
        )
        assert respondent.is_available_for_selection(address_check=True) is False
