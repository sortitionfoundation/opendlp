"""ABOUTME: Unit tests for reviewing addresses: the queue, what one review shows, deciding and undoing
ABOUTME: Runs against the in-memory unit of work; every address is made up"""

import uuid

import pytest

from opendlp.domain import events
from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
    InvitedAddress,
)
from opendlp.domain.value_objects import AssemblyRole, RespondentAction, RespondentStatus
from opendlp.service_layer.address_check_service import AddressCheckError, recheck_pool
from opendlp.service_layer.address_review_service import (
    address_review_queue,
    clear_address_check_decision,
    decide_address_check,
    get_address_review,
)
from opendlp.service_layer.exceptions import InsufficientPermissions, ProjectArchived, RespondentNotFoundError
from tests.fakes.activity import was_recorded
from tests.unit.address_check_helpers import (
    add_admin,
    add_invited,
    add_member,
    add_project,
    add_respondent,
    configure,
)


@pytest.fixture
def project(uow):
    """The check on, three invited addresses, and four respondents already checked."""
    assembly = add_project(uow)
    configure(assembly, enabled=True)
    user = add_admin(uow)
    invited = {
        "twelve": add_invited(uow, assembly, "12 HIGH STREET", "ANYTOWN"),
        "fourteen": add_invited(uow, assembly, "14 HIGH STREET", "ANYTOWN"),
        "elsewhere": add_invited(uow, assembly, "15 VICTORIA ROAD", "ELSEWHERE", postcode="ZZ9 9ZZ"),
    }
    respondents = {
        "matches": add_respondent(uow, assembly, "12 High St"),
        "wrong_number": add_respondent(uow, assembly, "99 High Street"),
        "wrong_postcode": add_respondent(uow, assembly, "15 Victoria Road", postcode="ZZ9 9ZY"),
        "no_address": add_respondent(uow, assembly, "", postcode=""),
    }
    recheck_pool(uow, assembly.id, caused_by=user.id)
    uow.events.clear()
    return {"assembly": assembly, "user": user, "invited": invited, **respondents}


class TestQueue:
    def test_lists_those_waiting_and_nobody_else(self, uow, project):
        queue = address_review_queue(uow, project["user"].id, project["assembly"].id).entries
        assert {entry.respondent_id for entry in queue} == {
            project["wrong_number"].id,
            project["wrong_postcode"].id,
            project["no_address"].id,
        }
        assert {entry.state for entry in queue} == {AddressCheckState.CHECK}

    def test_each_entry_carries_the_reason_and_a_name(self, uow, project):
        project["assembly"].respondents = [project["wrong_number"]]
        project["wrong_number"].attributes["name"] = "Ada Example"
        queue = {
            e.respondent_id: e for e in address_review_queue(uow, project["user"].id, project["assembly"].id).entries
        }
        entry = queue[project["wrong_number"].id]
        assert entry.reason is AddressCheckReason.NO_NUMBER_MATCH
        assert entry.external_id == project["wrong_number"].external_id

    def test_a_decided_respondent_leaves_the_queue(self, uow, project):
        decide_address_check(
            uow, project["user"].id, project["assembly"].id, project["wrong_number"].id, AddressCheckDecision.BAD
        )
        queue = address_review_queue(uow, project["user"].id, project["assembly"].id).entries
        assert project["wrong_number"].id not in {entry.respondent_id for entry in queue}

    def test_empty_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        queue = address_review_queue(uow, project["user"].id, project["assembly"].id)
        assert (queue.entries, queue.total) == ([], 0)

    def test_an_assembly_manager_may_review(self, uow, project):
        manager = add_member(uow, project["assembly"], AssemblyRole.ASSEMBLY_MANAGER)
        assert address_review_queue(uow, manager.id, project["assembly"].id).total == 3

    def test_a_page_of_the_queue_says_how_many_wait_in_all(self, uow, project):
        whole = address_review_queue(uow, project["user"].id, project["assembly"].id).entries
        page = address_review_queue(uow, project["user"].id, project["assembly"].id, limit=2, offset=1)
        assert page.entries == whole[1:3]
        assert page.total == 3

    @pytest.mark.parametrize("role", [AssemblyRole.CONFIRMATION_CALLER, AssemblyRole.READ_ONLY])
    def test_review_is_for_managers_only(self, uow, project, role):
        member = add_member(uow, project["assembly"], role)
        with pytest.raises(InsufficientPermissions):
            address_review_queue(uow, member.id, project["assembly"].id)


REVIEW_FUNCTIONS = {
    "queue": lambda uow, user, project: address_review_queue(uow, user.id, project["assembly"].id),
    "review": lambda uow, user, project: get_address_review(
        uow, user.id, project["assembly"].id, project["wrong_number"].id
    ),
    "decide": lambda uow, user, project: decide_address_check(
        uow, user.id, project["assembly"].id, project["wrong_number"].id, AddressCheckDecision.OK
    ),
    "undo": lambda uow, user, project: clear_address_check_decision(
        uow, user.id, project["assembly"].id, project["wrong_number"].id
    ),
}


class TestWhoMayReview:
    @pytest.mark.parametrize("function", REVIEW_FUNCTIONS)
    @pytest.mark.parametrize("role", [AssemblyRole.CONFIRMATION_CALLER, AssemblyRole.READ_ONLY])
    def test_a_member_who_is_not_a_manager_is_refused(self, uow, project, function, role):
        member = add_member(uow, project["assembly"], role)
        with pytest.raises(InsufficientPermissions):
            REVIEW_FUNCTIONS[function](uow, member, project)

    @pytest.mark.parametrize("function", REVIEW_FUNCTIONS)
    def test_nobody_reviews_an_archived_project(self, uow, project, function):
        project["assembly"].archive()
        with pytest.raises(ProjectArchived):
            REVIEW_FUNCTIONS[function](uow, project["user"], project)


class TestOneReview:
    def _review(self, uow, project, key):
        return get_address_review(uow, project["user"].id, project["assembly"].id, project[key].id)

    def test_shows_what_was_typed_and_the_addresses_at_that_postcode(self, uow, project):
        review = self._review(uow, project, "wrong_number")
        assert (review.postcode, review.lines) == ("AB1 2CD", ("99 High Street",))
        assert (review.state, review.reason) == (AddressCheckState.CHECK, AddressCheckReason.NO_NUMBER_MATCH)
        assert {c.invited_address_id for c in review.candidates} == {
            project["invited"]["twelve"].id,
            project["invited"]["fourteen"].id,
        }
        assert all(c.same_postcode for c in review.candidates)

    def test_a_mistyped_postcode_gets_suggestions_from_the_whole_list(self, uow, project):
        review = self._review(uow, project, "wrong_postcode")
        assert review.reason is AddressCheckReason.POSTCODE_NOT_ON_LIST
        assert review.candidates == []
        assert [s.invited_address_id for s in review.suggestions] == [project["invited"]["elsewhere"].id]
        assert review.suggestions[0].same_postcode is False

    def test_no_suggestions_when_the_matcher_says_ok(self, uow, project):
        review = self._review(uow, project, "matches")
        assert review.suggestions == []
        assert review.candidates[0].invited_address_id == project["invited"]["twelve"].id

    def test_the_same_number_on_another_street_does_not_hide_the_suggestions(self, uow, project):
        """A mistyped postcode that is on the list too, where someone else lives at a number 12."""
        uow.invited_addresses.add(InvitedAddress(project["assembly"].id, "ZZ9 9ZZ", ["12 MILL LANE"]))
        typed = add_respondent(uow, project["assembly"], "12 Mill Lane")
        review = get_address_review(uow, project["user"].id, project["assembly"].id, typed.id)
        assert review.candidates[0].numbers_match
        assert review.suggestions[0].lines == ("12 MILL LANE",)

    def test_no_suggestions_when_a_check_has_the_numbers_and_words_at_the_postcode(self, uow, project):
        """The street type is what differs, so the reviewer needs no other postcode."""
        uow.invited_addresses.add(InvitedAddress(project["assembly"].id, "ZZ9 9ZZ", ["12 HIGH ROAD"]))
        typed = add_respondent(uow, project["assembly"], "12 High Road")
        recheck_pool(uow, project["assembly"].id, caused_by=project["user"].id)
        review = get_address_review(uow, project["user"].id, project["assembly"].id, typed.id)
        assert (review.calc, review.suggestions) == (AddressCheckCalc.CHECK, [])

    def test_an_empty_address_has_nothing_to_offer(self, uow, project):
        review = self._review(uow, project, "no_address")
        assert review.reason is AddressCheckReason.NO_ADDRESS
        assert (review.candidates, review.suggestions) == ([], [])

    def test_shows_the_matched_address_and_who_else_is_matched_to_it(self, uow, project):
        twin = add_respondent(uow, project["assembly"], "12 High Street")
        recheck_pool(uow, project["assembly"].id, caused_by=project["user"].id)

        review = self._review(uow, project, "matches")

        assert review.matched.id == project["invited"]["twelve"].id
        assert [entry.respondent_id for entry in review.also_matched] == [twin.id]

    def test_reading_a_review_stores_nothing(self, uow, project):
        before = (project["wrong_number"].address_check_calc, len(project["wrong_number"].comments))
        self._review(uow, project, "wrong_number")
        assert (project["wrong_number"].address_check_calc, len(project["wrong_number"].comments)) == before
        assert uow.events == []

    def test_refused_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        with pytest.raises(AddressCheckError, match="switched off"):
            self._review(uow, project, "wrong_number")

    def test_a_respondent_of_another_project_is_not_found(self, uow, project):
        other = add_respondent(uow, add_project(uow), "12 High St")
        with pytest.raises(RespondentNotFoundError):
            get_address_review(uow, project["user"].id, project["assembly"].id, other.id)

    def test_a_deleted_respondent_is_refused(self, uow, project):
        project["wrong_number"].selection_status = RespondentStatus.DELETED
        with pytest.raises(AddressCheckError, match="deleted"):
            self._review(uow, project, "wrong_number")


class TestDecide:
    def _decide(self, uow, project, key, decision, **kwargs):
        decide_address_check(uow, project["user"].id, project["assembly"].id, project[key].id, decision, **kwargs)

    def test_ok_with_the_address_chosen(self, uow, project):
        chosen = project["invited"]["fourteen"].id
        self._decide(uow, project, "wrong_number", AddressCheckDecision.OK, matched_id=chosen, note=" rang them ")

        respondent = project["wrong_number"]
        assert respondent.address_check is AddressCheckState.OK
        assert respondent.address_check_calc is AddressCheckCalc.CHECK
        assert respondent.address_check_matched_id == chosen
        comment = respondent.comments[-1]
        assert (comment.action, comment.author_id) == (RespondentAction.ADDRESS_CHECK, project["user"].id)
        assert comment.text == "Address check: CHECK → OK. rang them"
        assert was_recorded(uow, events.RespondentsChanged, project["assembly"].id)

    def test_ok_without_naming_an_address_and_without_a_note(self, uow, project):
        self._decide(uow, project, "wrong_postcode", AddressCheckDecision.OK)
        assert project["wrong_postcode"].address_check is AddressCheckState.OK
        assert project["wrong_postcode"].address_check_matched_id is None
        assert project["wrong_postcode"].comments[-1].text == "Address check: CHECK → OK."

    def test_bad_never_keeps_a_matched_address(self, uow, project):
        self._decide(uow, project, "matches", AddressCheckDecision.BAD, matched_id=project["invited"]["twelve"].id)
        assert project["matches"].address_check is AddressCheckState.BAD
        assert project["matches"].address_check_matched_id is None

    def test_a_decision_can_be_changed(self, uow, project):
        self._decide(uow, project, "wrong_number", AddressCheckDecision.BAD)
        self._decide(uow, project, "wrong_number", AddressCheckDecision.OK, note="the client agreed")
        assert project["wrong_number"].address_check is AddressCheckState.OK
        assert project["wrong_number"].comments[-1].text == "Address check: BAD → OK. the client agreed"

    def test_a_decision_holds_the_respondent_and_the_addresses_until_it_is_saved(self, uow, project):
        """Two reviewers at once would otherwise each write back the comments they read, and one would be lost."""
        self._decide(uow, project, "wrong_number", AddressCheckDecision.BAD)
        assert uow.invited_address_locks[-1] == (project["assembly"].id, True)

    def test_an_address_of_another_project_is_refused(self, uow, project):
        foreign = add_invited(uow, add_project(uow), "14 HIGH STREET")
        with pytest.raises(AddressCheckError, match="not one of this project's invited addresses"):
            self._decide(uow, project, "wrong_number", AddressCheckDecision.OK, matched_id=foreign.id)
        assert project["wrong_number"].address_check is AddressCheckState.CHECK

    def test_an_address_that_does_not_exist_is_refused(self, uow, project):
        with pytest.raises(AddressCheckError):
            self._decide(uow, project, "wrong_number", AddressCheckDecision.OK, matched_id=uuid.uuid4())

    def test_no_decision_is_not_a_decision(self, uow, project):
        with pytest.raises(AddressCheckError, match="Choose OK or Bad"):
            self._decide(uow, project, "wrong_number", AddressCheckDecision.NONE)

    def test_refused_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        with pytest.raises(AddressCheckError, match="switched off"):
            self._decide(uow, project, "wrong_number", AddressCheckDecision.OK)

    def test_a_deleted_respondent_is_refused(self, uow, project):
        project["wrong_number"].selection_status = RespondentStatus.DELETED
        with pytest.raises(AddressCheckError, match="deleted"):
            self._decide(uow, project, "wrong_number", AddressCheckDecision.OK)

    def test_refused_on_an_archived_project(self, uow, project):
        project["assembly"].archive()
        with pytest.raises(ProjectArchived):
            self._decide(uow, project, "wrong_number", AddressCheckDecision.OK)

    def test_a_read_only_member_may_not_decide(self, uow, project):
        reader = add_member(uow, project["assembly"], AssemblyRole.READ_ONLY)
        with pytest.raises(InsufficientPermissions):
            decide_address_check(
                uow, reader.id, project["assembly"].id, project["wrong_number"].id, AddressCheckDecision.OK
            )


class TestUndo:
    def _clear(self, uow, project, key, **kwargs):
        clear_address_check_decision(uow, project["user"].id, project["assembly"].id, project[key].id, **kwargs)

    def test_puts_the_respondent_back_in_the_queue(self, uow, project):
        decide_address_check(
            uow, project["user"].id, project["assembly"].id, project["wrong_number"].id, AddressCheckDecision.BAD
        )
        uow.events.clear()

        self._clear(uow, project, "wrong_number", note="wrong person")

        respondent = project["wrong_number"]
        assert respondent.address_check is AddressCheckState.CHECK
        assert respondent.comments[-1].text == "Address check: BAD → CHECK. Decision cleared. wrong person"
        assert was_recorded(uow, events.RespondentsChanged, project["assembly"].id)

    def test_puts_back_the_address_the_matcher_found(self, uow, project):
        decide_address_check(
            uow, project["user"].id, project["assembly"].id, project["matches"].id, AddressCheckDecision.BAD
        )
        assert project["matches"].address_check_matched_id is None

        self._clear(uow, project, "matches")

        assert project["matches"].address_check is AddressCheckState.OK
        assert project["matches"].address_check_matched_id == project["invited"]["twelve"].id

    def test_with_no_decision_there_is_nothing_to_undo(self, uow, project):
        comments = len(project["wrong_number"].comments)
        self._clear(uow, project, "wrong_number")
        assert len(project["wrong_number"].comments) == comments
        assert uow.events == []

    def test_refused_while_the_check_is_off(self, uow, project):
        project["assembly"].address_check.set_enabled(False)
        with pytest.raises(AddressCheckError, match="switched off"):
            self._clear(uow, project, "wrong_number")
