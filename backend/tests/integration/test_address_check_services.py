"""ABOUTME: Integration tests for the address check's services against PostgreSQL: the list, edits, erasure, review
ABOUTME: Covers what the fakes cannot: ids kept across a replace, the foreign key, and the recheck in one transaction"""

import pytest
from sqlalchemy import text

from opendlp.domain.address_check import AddressCheckDecision, AddressCheckSettings, AddressCheckState
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User
from opendlp.domain.value_objects import GlobalRole
from opendlp.service_layer.address_check_service import enable_address_check
from opendlp.service_layer.address_review_service import (
    address_review_queue,
    clear_address_check_decision,
    decide_address_check,
    get_address_review,
)
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.invited_address_service import delete_invited_addresses, replace_invited_addresses
from opendlp.service_layer.respondent_service import delete_respondent, update_respondent
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork

FIRST_LIST = "AB1 2CD,12 HIGH STREET\nAB1 2CD,14 HIGH STREET\n"
SECOND_LIST = "AB1 2CD,12 HIGH STREET\nAB1 2CD,16 HIGH STREET\n"


@pytest.fixture
def project(postgres_session_factory) -> dict:
    """A project with the check on, a two-address list, and a respondent at each address."""
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin)
        uow.flush()
        assembly = create_assembly(uow, title="Address check", created_by_user_id=admin.id)
        assembly = uow.assemblies.get(assembly.id)
        assembly.address_check = AddressCheckSettings(
            assembly_id=assembly.id, postcode_field_key="postcode", address_line_field_keys=["line1"]
        )
        for external_id, line1 in [("twelve", "12 High St"), ("fourteen", "14 High St"), ("sixteen", "16 High St")]:
            uow.respondents.add(
                Respondent(
                    assembly_id=assembly.id,
                    external_id=external_id,
                    attributes={"postcode": "AB1 2CD", "line1": line1},
                )
            )
        replace_invited_addresses(uow, admin.id, assembly.id, FIRST_LIST)
        enable_address_check(uow, admin.id, assembly.id)
        ids = {"admin": admin.id, "assembly": assembly.id}
        uow.commit()
    return ids


def _could_lock(uow, assembly_id, *, shared: bool) -> bool:
    function = "pg_try_advisory_xact_lock_shared" if shared else "pg_try_advisory_xact_lock"
    key = f"invited-addresses:{assembly_id}"
    return bool(uow.session.execute(text(f"SELECT {function}(hashtext(:key))"), {"key": key}).scalar())


class TestTheLockOnTheInvitedAddresses:
    def test_a_respondent_being_checked_waits_while_the_list_is_replaced(self, postgres_session_factory, project):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as replacing:
            replace_invited_addresses(replacing, project["admin"], project["assembly"], SECOND_LIST)
            with SqlAlchemyUnitOfWork(postgres_session_factory) as checking:
                assert not _could_lock(checking, project["assembly"], shared=True)
            replacing.commit()
        with SqlAlchemyUnitOfWork(postgres_session_factory) as checking:
            assert _could_lock(checking, project["assembly"], shared=True)

    def test_two_respondents_can_be_checked_at_once_but_the_list_cannot_change_meanwhile(
        self, postgres_session_factory, project
    ):
        with SqlAlchemyUnitOfWork(postgres_session_factory) as one:
            one.lock_invited_addresses(project["assembly"], shared=True)
            with SqlAlchemyUnitOfWork(postgres_session_factory) as other:
                assert _could_lock(other, project["assembly"], shared=True)
            with SqlAlchemyUnitOfWork(postgres_session_factory) as replacing:
                assert not _could_lock(replacing, project["assembly"], shared=False)


def test_a_decision_being_made_holds_the_respondent(postgres_session_factory, project):
    """A second reviewer waits for the first, then reads the comments the first one wrote."""
    free = text("SELECT id FROM respondents WHERE id = :id FOR UPDATE SKIP LOCKED")
    with SqlAlchemyUnitOfWork(postgres_session_factory) as first:
        respondent_id = _respondents(first, project["assembly"])["sixteen"].id
        decide_address_check(first, project["admin"], project["assembly"], respondent_id, AddressCheckDecision.BAD)
        with SqlAlchemyUnitOfWork(postgres_session_factory) as second:
            assert second.session.execute(free, {"id": respondent_id}).first() is None
        first.commit()
    with SqlAlchemyUnitOfWork(postgres_session_factory) as second:
        assert second.session.execute(free, {"id": respondent_id}).first() is not None
        assert second.respondents.get_for_update(respondent_id).address_check is AddressCheckState.BAD


def _respondents(uow, assembly_id) -> dict[str, Respondent]:
    return {r.external_id: r for r in uow.respondents.get_by_assembly_id(assembly_id)}


def test_switching_on_checked_everyone(postgres_session_factory, project):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        states = {key: r.address_check for key, r in _respondents(uow, project["assembly"]).items()}
    assert states == {
        "twelve": AddressCheckState.OK,
        "fourteen": AddressCheckState.OK,
        "sixteen": AddressCheckState.CHECK,
    }


def test_a_replace_keeps_ids_drops_links_and_rechecks(postgres_session_factory, project):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        before = _respondents(uow, project["assembly"])
        kept_id = before["twelve"].address_check_matched_id
        before["sixteen"].decide_address_check(AddressCheckDecision.BAD, project["admin"])
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        result = replace_invited_addresses(uow, project["admin"], project["assembly"], SECOND_LIST)
        uow.commit()

    assert (result.report.added, result.report.removed, result.report.unchanged) == (1, 1, 1)
    assert result.recheck.bad_decisions_cleared == 1
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        after = _respondents(uow, project["assembly"])
        assert after["twelve"].address_check_matched_id == kept_id
        assert after["fourteen"].address_check is AddressCheckState.CHECK
        assert after["fourteen"].address_check_matched_id is None
        assert after["sixteen"].address_check is AddressCheckState.OK
        assert after["sixteen"].address_check_matched_id is not None
        assert [c.author_id for c in after["sixteen"].comments][-1] == project["admin"]


def test_deleting_the_list_keeps_results_and_switches_off(postgres_session_factory, project):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assert delete_invited_addresses(uow, project["admin"], project["assembly"]) == 2
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assert uow.assemblies.get(project["assembly"]).address_check.enabled is False
        after = _respondents(uow, project["assembly"])
        assert after["twelve"].address_check is AddressCheckState.OK
        assert after["twelve"].address_check_matched_id is None
        assert uow.invited_addresses.count_for_assembly(project["assembly"]) == 0


def test_an_address_edit_is_rechecked_and_saved(postgres_session_factory, project):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        sixteen = _respondents(uow, project["assembly"])["sixteen"]
        sixteen.decide_address_check(AddressCheckDecision.BAD, project["admin"])
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        sixteen = _respondents(uow, project["assembly"])["sixteen"]
        update_respondent(
            uow, project["admin"], project["assembly"], sixteen.id, "moved", attributes={"line1": "14 High Street"}
        )
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        sixteen = _respondents(uow, project["assembly"])["sixteen"]
        assert sixteen.address_check is AddressCheckState.OK
        assert sixteen.address_check_decision is AddressCheckDecision.NONE
        assert sixteen.address_check_matched_id is not None
        assert sixteen.comments[-1].text == "Address check: BAD → OK. Decision cleared: the address was edited"


def test_erasing_a_respondent_clears_the_check_and_keeps_the_address(postgres_session_factory, project):
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        twelve = _respondents(uow, project["assembly"])["twelve"]
        delete_respondent(uow, project["admin"], project["assembly"], twelve.id, "asked to be forgotten")
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        erased = uow.respondents.get_by_external_id(project["assembly"], "twelve")
        assert erased.address_check is AddressCheckState.NOT_CHECKED
        assert erased.address_check_matched_id is None
        assert uow.invited_addresses.count_for_assembly(project["assembly"]) == 2


def test_a_review_decision_is_saved_and_can_be_undone(postgres_session_factory, project):
    admin, assembly_id = project["admin"], project["assembly"]
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        (waiting,) = address_review_queue(uow, admin, assembly_id).entries
        review = get_address_review(uow, admin, assembly_id, waiting.respondent_id)
        assert waiting.external_id == "sixteen"
        assert len(review.candidates) == 2
        chosen = review.candidates[0].invited_address_id
        decide_address_check(uow, admin, assembly_id, waiting.respondent_id, AddressCheckDecision.OK, chosen, "rang")
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        assert address_review_queue(uow, admin, assembly_id).total == 0
        sixteen = _respondents(uow, assembly_id)["sixteen"]
        assert sixteen.address_check is AddressCheckState.OK
        assert sixteen.address_check_matched_id == chosen
        review = get_address_review(uow, admin, assembly_id, sixteen.id)
        assert review.matched.id == chosen
        assert len(review.also_matched) == 1
        clear_address_check_decision(uow, admin, assembly_id, sixteen.id)
        uow.commit()

    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        sixteen = _respondents(uow, assembly_id)["sixteen"]
        assert sixteen.address_check is AddressCheckState.CHECK
        assert sixteen.address_check_matched_id is None
        assert [c.text for c in sixteen.comments][-2:] == [
            "Address check: CHECK → OK. rang",
            "Address check: OK → CHECK. Decision cleared.",
        ]


def test_a_mistyped_postcode_is_suggested_the_address_from_the_uploaded_list(postgres_session_factory, project):
    """The suggestions are found by the keys stored at upload, not by reading the whole list."""
    admin, assembly_id = project["admin"], project["assembly"]
    with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
        replace_invited_addresses(
            uow, admin, assembly_id, FIRST_LIST + "ZZ9 9ZZ,99 HIGH STREET\nAB1 2CE,99 MILL LANE\nAB1 2CE,ROSE COTTAGE\n"
        )
        numbered = Respondent(
            assembly_id=assembly_id, external_id="typo", attributes={"postcode": "AB1 2CX", "line1": "99 Mill Lane"}
        )
        named = Respondent(
            assembly_id=assembly_id, external_id="named", attributes={"postcode": "AB1 2CX", "line1": "Rose Cotage"}
        )
        uow.respondents.add(numbered)
        uow.respondents.add(named)
        uow.flush()

        by_number = get_address_review(uow, admin, assembly_id, numbered.id).suggestions
        by_name = get_address_review(uow, admin, assembly_id, named.id).suggestions

        assert [(s.postcode, s.lines) for s in by_number] == [
            ("AB1 2CE", ("99 MILL LANE",)),
            ("ZZ9 9ZZ", ("99 HIGH STREET",)),
        ]
        assert [(s.postcode, s.lines) for s in by_name] == [("AB1 2CE", ("ROSE COTTAGE",))]
