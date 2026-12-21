"""ABOUTME: Contract tests for RespondentRepository.
ABOUTME: Each test runs against both fake and SQL backends to verify identical behaviour."""

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckDecision,
    AddressCheckReason,
    AddressCheckState,
    InvitedAddress,
)
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.respondents import Respondent, RespondentComment
from opendlp.domain.value_objects import RespondentAction, RespondentStatus, SelectionRunStatus, SelectionTaskType

if TYPE_CHECKING:
    from tests.contract.conftest import ContractBackend


def _make_respondent(
    backend: ContractBackend,
    assembly_id: uuid.UUID,
    external_id: str = "",
    status: RespondentStatus = RespondentStatus.POOL,
    eligible: bool | None = None,
    can_attend: bool | None = None,
    attributes: dict[str, Any] | None = None,
) -> Respondent:
    if not external_id:
        external_id = f"EXT-{uuid.uuid4().hex[:8]}"
    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=external_id,
        selection_status=status,
        eligible=eligible,
        can_attend=can_attend,
        attributes=attributes,
    )
    backend.repo.add(respondent)
    backend.commit()
    return respondent


class TestAddAndGet:
    def test_add_and_get_by_id(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        resp = _make_respondent(respondent_backend, assembly.id, external_id="R001")

        retrieved = respondent_backend.repo.get(resp.id)
        assert retrieved is not None
        assert retrieved.id == resp.id
        assert retrieved.external_id == "R001"

    def test_get_nonexistent_returns_none(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get(uuid.uuid4()) is None

    def test_all_returns_added_respondents(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        r1 = _make_respondent(respondent_backend, assembly.id, external_id="R001")
        r2 = _make_respondent(respondent_backend, assembly.id, external_id="R002")

        all_resp = list(respondent_backend.repo.all())
        ids = {r.id for r in all_resp}
        assert r1.id in ids
        assert r2.id in ids


class TestGetByExternalId:
    def test_finds_by_composite_key(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        resp = _make_respondent(respondent_backend, assembly.id, external_id="R001")

        retrieved = respondent_backend.repo.get_by_external_id(assembly.id, "R001")
        assert retrieved is not None
        assert retrieved.id == resp.id

    def test_returns_none_for_nonexistent(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get_by_external_id(uuid.uuid4(), "NOPE") is None


class TestGetByExternalIds:
    def test_returns_matches_ordered_by_external_id(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        for external_id in ("R003", "R001", "R002"):
            _make_respondent(respondent_backend, assembly.id, external_id=external_id)

        found = respondent_backend.repo.get_by_external_ids(assembly.id, ["R003", "R001"])

        assert [r.external_id for r in found] == ["R001", "R003"]

    def test_scoped_to_assembly(self, respondent_backend: ContractBackend):
        a1 = respondent_backend.make_assembly()
        a2 = respondent_backend.make_assembly()
        mine = _make_respondent(respondent_backend, a1.id, external_id="R001")
        _make_respondent(respondent_backend, a2.id, external_id="R001")

        found = respondent_backend.repo.get_by_external_ids(a1.id, ["R001"])

        assert [r.id for r in found] == [mine.id]

    def test_includes_deleted_respondents(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")
        _make_respondent(respondent_backend, assembly.id, external_id="R002", status=RespondentStatus.DELETED)

        found = respondent_backend.repo.get_by_external_ids(assembly.id, ["R001", "R002"])

        assert [r.external_id for r in found] == ["R001", "R002"]

    def test_ids_with_no_respondent_are_absent(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")

        found = respondent_backend.repo.get_by_external_ids(assembly.id, ["R001", "NOPE"])

        assert [r.external_id for r in found] == ["R001"]

    def test_no_ids_gives_nothing(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")

        assert respondent_backend.repo.get_by_external_ids(assembly.id, []) == []


class TestGetByAssemblyId:
    def test_returns_respondents_for_assembly(self, respondent_backend: ContractBackend):
        a1 = respondent_backend.make_assembly()
        a2 = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, a1.id, external_id="R001")
        _make_respondent(respondent_backend, a1.id, external_id="R002")
        _make_respondent(respondent_backend, a2.id, external_id="R003")

        results = respondent_backend.repo.get_by_assembly_id(a1.id)
        assert len(results) == 2

    def test_filters_by_status(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", status=RespondentStatus.POOL)
        selected = _make_respondent(
            respondent_backend, assembly.id, external_id="R002", status=RespondentStatus.SELECTED
        )

        results = respondent_backend.repo.get_by_assembly_id(assembly.id, status=RespondentStatus.SELECTED)
        assert len(results) == 1
        assert results[0].id == selected.id

    def test_filters_eligible_only(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        # eligible=None (unknown) should be included
        _make_respondent(respondent_backend, assembly.id, external_id="R001", eligible=None, can_attend=None)
        # eligible=True should be included
        _make_respondent(respondent_backend, assembly.id, external_id="R002", eligible=True, can_attend=True)
        # eligible=False should be excluded
        _make_respondent(respondent_backend, assembly.id, external_id="R003", eligible=False)
        # can_attend=False should be excluded
        _make_respondent(respondent_backend, assembly.id, external_id="R004", can_attend=False)

        results = respondent_backend.repo.get_by_assembly_id(assembly.id, eligible_only=True)
        assert len(results) == 2


class TestCountByAssemblyId:
    def test_counts_respondents(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")
        _make_respondent(respondent_backend, assembly.id, external_id="R002")

        assert respondent_backend.repo.count_by_assembly_id(assembly.id) == 2

    def test_returns_zero_for_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.count_by_assembly_id(uuid.uuid4()) == 0


class TestCountAvailableForSelection:
    def test_counts_available(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        # Available: POOL + eligible not False + can_attend not False
        _make_respondent(respondent_backend, assembly.id, external_id="R001")
        _make_respondent(respondent_backend, assembly.id, external_id="R002", eligible=True, can_attend=True)
        # Not available: SELECTED
        _make_respondent(respondent_backend, assembly.id, external_id="R003", status=RespondentStatus.SELECTED)
        # Not available: eligible=False
        _make_respondent(respondent_backend, assembly.id, external_id="R004", eligible=False)
        # Not available: can_attend=False
        _make_respondent(respondent_backend, assembly.id, external_id="R005", can_attend=False)

        assert respondent_backend.repo.count_available_for_selection(assembly.id, address_check=False) == 2


class TestDelete:
    def test_delete_removes_respondent(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        resp = _make_respondent(respondent_backend, assembly.id, external_id="R001")

        respondent_backend.repo.delete(resp)
        respondent_backend.commit()

        assert respondent_backend.repo.get(resp.id) is None


class TestBulkAdd:
    def test_adds_multiple_respondents(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        items = [Respondent(assembly_id=assembly.id, external_id=f"BULK-{i}") for i in range(3)]

        respondent_backend.repo.bulk_add(items)
        respondent_backend.commit()

        assert respondent_backend.repo.count_by_assembly_id(assembly.id) == 3


class TestBulkMarkAsSelected:
    def test_marks_matching_respondents_as_selected(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")
        _make_respondent(respondent_backend, assembly.id, external_id="R002")
        _make_respondent(respondent_backend, assembly.id, external_id="R003")

        # Create a real SelectionRunRecord so the FK constraint is satisfied
        run_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
        )
        respondent_backend.persist(run_record)
        respondent_backend.commit()

        author_id = uuid.uuid4()
        respondent_backend.repo.bulk_mark_as_selected(assembly.id, ["R001", "R003"], run_record.task_id, author_id)
        respondent_backend.commit()

        r1 = respondent_backend.repo.get_by_external_id(assembly.id, "R001")
        r2 = respondent_backend.repo.get_by_external_id(assembly.id, "R002")
        r3 = respondent_backend.repo.get_by_external_id(assembly.id, "R003")
        assert r1 is not None and r1.selection_status == RespondentStatus.SELECTED
        assert r2 is not None and r2.selection_status == RespondentStatus.POOL
        assert r3 is not None and r3.selection_status == RespondentStatus.SELECTED
        # Each selected respondent gets a SELECT comment carrying the run id.
        select_comments_r1 = [c for c in r1.comments if c.action.value == "SELECT"]
        assert len(select_comments_r1) == 1
        assert select_comments_r1[0].selection_run_id == run_record.task_id
        assert select_comments_r1[0].author_id == author_id
        assert not any(c.action.value == "SELECT" for c in r2.comments)


class TestResetAllToPool:
    def test_resets_all_respondents(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", status=RespondentStatus.SELECTED)
        _make_respondent(respondent_backend, assembly.id, external_id="R002", status=RespondentStatus.CONFIRMED)

        count = respondent_backend.repo.reset_all_to_pool(assembly.id, uuid.uuid4(), uuid.uuid4())
        respondent_backend.commit()

        assert count == 2
        results = respondent_backend.repo.get_by_assembly_id(assembly.id)
        assert all(r.selection_status == RespondentStatus.POOL for r in results)

    def test_returns_zero_when_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.reset_all_to_pool(uuid.uuid4(), uuid.uuid4(), uuid.uuid4()) == 0

    def test_counts_only_respondents_whose_status_changed(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-SEL", status=RespondentStatus.SELECTED)
        _make_respondent(respondent_backend, assembly.id, external_id="R-POOL", status=RespondentStatus.POOL)

        count = respondent_backend.repo.reset_all_to_pool(assembly.id, uuid.uuid4(), uuid.uuid4())
        respondent_backend.commit()

        assert count == 1

    def test_adds_reset_comment_to_each_reset_respondent(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        selected = _make_respondent(
            respondent_backend, assembly.id, external_id="R-SEL", status=RespondentStatus.SELECTED
        )
        withdrawn = _make_respondent(
            respondent_backend, assembly.id, external_id="R-WD", status=RespondentStatus.WITHDRAWN
        )
        author_id = uuid.uuid4()
        reset_run_id = uuid.uuid4()

        respondent_backend.repo.reset_all_to_pool(assembly.id, author_id, reset_run_id)
        respondent_backend.commit()

        for respondent_id, old_status in ((selected.id, "SELECTED"), (withdrawn.id, "WITHDRAWN")):
            reloaded = respondent_backend.fresh_get_respondent(respondent_id)
            assert reloaded is not None
            reset_comments = [c for c in reloaded.comments if c.action == RespondentAction.RESET]
            assert len(reset_comments) == 1
            assert reset_comments[0].author_id == author_id
            assert reset_comments[0].selection_run_id == reset_run_id
            assert reset_comments[0].text == f"Status: {old_status} → POOL. Reset all to pool"

    def test_does_not_comment_on_pool_respondents(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        pooled = _make_respondent(respondent_backend, assembly.id, external_id="R-POOL", status=RespondentStatus.POOL)

        respondent_backend.repo.reset_all_to_pool(assembly.id, uuid.uuid4(), uuid.uuid4())
        respondent_backend.commit()

        reloaded = respondent_backend.fresh_get_respondent(pooled.id)
        assert reloaded is not None
        assert reloaded.comments == []


class TestGetAttributeColumns:
    def test_returns_sorted_keys(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R001",
            attributes={"gender": "Female", "age": "30-40", "region": "North"},
        )

        columns = respondent_backend.repo.get_attribute_columns(assembly.id)
        assert columns == ["age", "gender", "region"]

    def test_returns_empty_for_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get_attribute_columns(uuid.uuid4()) == []


class TestDeleteAllForAssembly:
    def test_deletes_all_for_assembly(self, respondent_backend: ContractBackend):
        a1 = respondent_backend.make_assembly()
        a2 = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, a1.id, external_id="R001")
        _make_respondent(respondent_backend, a1.id, external_id="R002")
        _make_respondent(respondent_backend, a2.id, external_id="R003")

        count = respondent_backend.repo.delete_all_for_assembly(a1.id)
        respondent_backend.commit()

        assert count == 2
        assert respondent_backend.repo.get_by_assembly_id(a1.id) == []
        # a2's respondents should be untouched
        assert len(respondent_backend.repo.get_by_assembly_id(a2.id)) == 1

    def test_returns_zero_when_none_to_delete(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.delete_all_for_assembly(uuid.uuid4()) == 0


class TestGetByAssemblyIdPaginated:
    def test_returns_paginated_results(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        for i in range(5):
            _make_respondent(respondent_backend, assembly.id, external_id=f"R{i:03d}")

        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(assembly.id, page=1, per_page=2)

        assert len(results) == 2
        assert total_count == 5

    def test_returns_correct_page(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        for i in range(5):
            _make_respondent(respondent_backend, assembly.id, external_id=f"R{i:03d}")

        page1, _ = respondent_backend.repo.get_by_assembly_id_paginated(assembly.id, page=1, per_page=2)
        page2, _ = respondent_backend.repo.get_by_assembly_id_paginated(assembly.id, page=2, per_page=2)

        # Pages should have different respondents
        page1_ids = {r.id for r in page1}
        page2_ids = {r.id for r in page2}
        assert page1_ids.isdisjoint(page2_ids)

    def test_filters_by_status(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", status=RespondentStatus.POOL)
        _make_respondent(respondent_backend, assembly.id, external_id="R002", status=RespondentStatus.SELECTED)
        _make_respondent(respondent_backend, assembly.id, external_id="R003", status=RespondentStatus.POOL)

        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(
            assembly.id, page=1, per_page=10, status=RespondentStatus.POOL
        )

        assert len(results) == 2
        assert total_count == 2
        assert all(r.selection_status == RespondentStatus.POOL for r in results)

    def test_filters_eligible_only(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        # eligible=None (unknown) should be included
        _make_respondent(respondent_backend, assembly.id, external_id="R001", eligible=None, can_attend=None)
        # eligible=True should be included
        _make_respondent(respondent_backend, assembly.id, external_id="R002", eligible=True, can_attend=True)
        # eligible=False should be excluded
        _make_respondent(respondent_backend, assembly.id, external_id="R003", eligible=False)
        # can_attend=False should be excluded
        _make_respondent(respondent_backend, assembly.id, external_id="R004", can_attend=False)

        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(
            assembly.id, page=1, per_page=10, eligible_only=True
        )

        assert len(results) == 2
        assert total_count == 2

    def test_hides_deleted_by_default(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        live = _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(assembly.id, page=1, per_page=10)

        assert {r.id for r in results} == {live.id}
        assert total_count == 1

    def test_includes_deleted_when_requested(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        live = _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        dead = _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(
            assembly.id, page=1, per_page=10, include_deleted=True
        )

        assert {r.id for r in results} == {live.id, dead.id}
        assert total_count == 2

    def test_explicit_status_deleted_returns_only_deleted(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        dead = _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(
            assembly.id, page=1, per_page=10, status=RespondentStatus.DELETED
        )

        assert {r.id for r in results} == {dead.id}
        assert total_count == 1

    def test_returns_empty_for_no_respondents(self, respondent_backend: ContractBackend):
        results, total_count = respondent_backend.repo.get_by_assembly_id_paginated(uuid.uuid4(), page=1, per_page=10)

        assert results == []
        assert total_count == 0


class TestGetAttributeValueCounts:
    def test_returns_value_counts(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(respondent_backend, assembly.id, external_id="R002", attributes={"gender": "Male"})
        _make_respondent(respondent_backend, assembly.id, external_id="R003", attributes={"gender": "Female"})

        counts = respondent_backend.repo.get_attribute_value_counts(assembly.id, "gender")
        assert counts == {"Female": 2, "Male": 1}

    def test_returns_empty_for_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get_attribute_value_counts(uuid.uuid4(), "gender") == {}


class TestCommentsRoundTrip:
    def test_round_trips_comments_through_repository(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        author = uuid.uuid4()
        created = datetime(2026, 4, 17, 12, 0, tzinfo=UTC)
        respondent = Respondent(
            assembly_id=assembly.id,
            external_id="RC-001",
            comments=[
                RespondentComment(
                    text="first note",
                    author_id=author,
                    created_at=created,
                    action=RespondentAction.NONE,
                ),
                RespondentComment(
                    text="deleted",
                    author_id=author,
                    created_at=created,
                    action=RespondentAction.DELETE,
                ),
            ],
        )
        respondent_backend.repo.add(respondent)
        respondent_backend.commit()

        retrieved = respondent_backend.fresh_get_respondent(respondent.id)
        assert retrieved is not None
        assert len(retrieved.comments) == 2
        assert retrieved.comments[0].text == "first note"
        assert retrieved.comments[0].author_id == author
        assert retrieved.comments[0].created_at == created
        assert retrieved.comments[0].action is RespondentAction.NONE
        assert retrieved.comments[1].action is RespondentAction.DELETE

    def test_default_comments_is_empty_list(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        respondent = Respondent(assembly_id=assembly.id, external_id="RC-002")
        respondent_backend.repo.add(respondent)
        respondent_backend.commit()

        retrieved = respondent_backend.fresh_get_respondent(respondent.id)
        assert retrieved is not None
        assert retrieved.comments == []


class TestIncludeDeletedFiltering:
    def test_get_by_assembly_id_hides_deleted_by_default(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        live = _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        results = respondent_backend.repo.get_by_assembly_id(assembly.id)
        assert {r.id for r in results} == {live.id}

    def test_get_by_assembly_id_includes_deleted_when_requested(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        live = _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        dead = _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        results = respondent_backend.repo.get_by_assembly_id(assembly.id, include_deleted=True)
        assert {r.id for r in results} == {live.id, dead.id}

    def test_get_by_assembly_id_explicit_status_deleted_returns_only_deleted(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        dead = _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        results = respondent_backend.repo.get_by_assembly_id(assembly.id, status=RespondentStatus.DELETED)
        assert {r.id for r in results} == {dead.id}

    def test_count_by_assembly_id_excludes_deleted_by_default(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        assert respondent_backend.repo.count_by_assembly_id(assembly.id) == 1

    def test_count_by_assembly_id_includes_deleted_when_requested(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-LIVE")
        _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        assert respondent_backend.repo.count_by_assembly_id(assembly.id, include_deleted=True) == 2

    def test_reset_all_to_pool_skips_deleted(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-SEL", status=RespondentStatus.SELECTED)
        dead = _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        count = respondent_backend.repo.reset_all_to_pool(assembly.id, uuid.uuid4(), uuid.uuid4())
        respondent_backend.commit()

        assert count == 1
        reloaded_dead = respondent_backend.fresh_get_respondent(dead.id)
        assert reloaded_dead is not None
        assert reloaded_dead.selection_status == RespondentStatus.DELETED
        assert not any(c.action == RespondentAction.RESET for c in reloaded_dead.comments)

    def test_get_attribute_value_counts_excludes_deleted(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R-LIVE",
            attributes={"gender": "Female"},
        )
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R-DEAD",
            attributes={"gender": "Female"},
            status=RespondentStatus.DELETED,
        )

        counts = respondent_backend.repo.get_attribute_value_counts(assembly.id, "gender")
        assert counts == {"Female": 1}

    def test_get_attribute_value_counts_counts_the_pool_and_those_taken_from_it(
        self, respondent_backend: ContractBackend
    ):
        """Pool, selected and confirmed are the assembly's respondents. The rest are not.

        A withdrawn person has left the pool a target is measured against, and a
        test submission was never in it.
        """
        assembly = respondent_backend.make_assembly()
        for external_id, status in [
            ("R-POOL", RespondentStatus.POOL),
            ("R-SELECTED", RespondentStatus.SELECTED),
            ("R-CONFIRMED", RespondentStatus.CONFIRMED),
            ("R-WITHDRAWN", RespondentStatus.WITHDRAWN),
            ("R-TEST", RespondentStatus.TEST_SUBMISSION),
            ("R-DELETED", RespondentStatus.DELETED),
        ]:
            _make_respondent(
                respondent_backend,
                assembly.id,
                external_id=external_id,
                attributes={"gender": "Female"},
                status=status,
            )

        counts = respondent_backend.repo.get_attribute_value_counts(assembly.id, "gender")
        assert counts == {"Female": 3}

    def test_get_attribute_distinct_counts_agrees_with_counting_each_column(self, respondent_backend: ContractBackend):
        """The one-query version must answer exactly what the per-column one did.

        It replaced a loop of GROUP BY queries whose results were only ever
        measured with len(), so the two have to stay in step.
        """
        assembly = respondent_backend.make_assembly()
        for external_id, attributes in [
            ("R-1", {"gender": "Female", "age": "30-40"}),
            ("R-2", {"gender": "Male", "age": "30-40"}),
            ("R-3", {"gender": "Female", "age": "50-60"}),
        ]:
            _make_respondent(respondent_backend, assembly.id, external_id=external_id, attributes=attributes)

        distinct_counts = respondent_backend.repo.get_attribute_distinct_counts(assembly.id, ["gender", "age"])

        assert distinct_counts == {"gender": 2, "age": 2}
        for column, count in distinct_counts.items():
            assert count == len(respondent_backend.repo.get_attribute_value_counts(assembly.id, column))

    def test_get_attribute_distinct_counts_excludes_respondents_outside_the_pool(
        self, respondent_backend: ContractBackend
    ):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-POOL", attributes={"gender": "Female"})
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R-DEAD",
            attributes={"gender": "Male"},
            status=RespondentStatus.DELETED,
        )

        assert respondent_backend.repo.get_attribute_distinct_counts(assembly.id, ["gender"]) == {"gender": 1}

    def test_get_attribute_distinct_counts_with_no_columns_asks_nothing(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()

        assert respondent_backend.repo.get_attribute_distinct_counts(assembly.id, []) == {}

    def test_get_attribute_columns_skips_deleted_sample(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        # Insert the DELETED respondent first so if the sample picks "first row"
        # naively it would hit the DELETED one with blanked attrs.
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R-DEAD",
            attributes={},
            status=RespondentStatus.DELETED,
        )
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R-LIVE",
            attributes={"gender": "Female", "age": "30-40"},
        )

        columns = respondent_backend.repo.get_attribute_columns(assembly.id)
        assert columns == ["age", "gender"]

    def test_count_available_for_selection_excludes_deleted(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R-POOL")
        _make_respondent(respondent_backend, assembly.id, external_id="R-DEAD", status=RespondentStatus.DELETED)

        assert respondent_backend.repo.count_available_for_selection(assembly.id, address_check=False) == 1


class TestGetSelectedAttributeValueCounts:
    def test_counts_only_selected_and_confirmed(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R002",
            attributes={"gender": "Male"},
            status=RespondentStatus.SELECTED,
        )
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R003",
            attributes={"gender": "Female"},
            status=RespondentStatus.CONFIRMED,
        )
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R004",
            attributes={"gender": "Female"},
            status=RespondentStatus.WITHDRAWN,
        )

        counts = respondent_backend.repo.get_selected_attribute_value_counts(assembly.id, "gender")
        assert counts == {"Male": 1, "Female": 1}

    def test_returns_empty_when_none_selected(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})

        counts = respondent_backend.repo.get_selected_attribute_value_counts(assembly.id, "gender")
        assert counts == {}

    def test_returns_empty_for_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get_selected_attribute_value_counts(uuid.uuid4(), "gender") == {}


class TestCountByStatus:
    def test_groups_respondents_by_status(self, respondent_backend: ContractBackend):
        """Every status present is counted, including DELETED."""
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")
        _make_respondent(respondent_backend, assembly.id, external_id="R002")
        _make_respondent(respondent_backend, assembly.id, external_id="R003", status=RespondentStatus.SELECTED)
        _make_respondent(respondent_backend, assembly.id, external_id="R004", status=RespondentStatus.WITHDRAWN)
        _make_respondent(respondent_backend, assembly.id, external_id="R005", status=RespondentStatus.DELETED)

        assert respondent_backend.repo.count_by_status(assembly.id) == {
            RespondentStatus.POOL: 2,
            RespondentStatus.SELECTED: 1,
            RespondentStatus.WITHDRAWN: 1,
            RespondentStatus.DELETED: 1,
        }

    def test_omits_statuses_that_are_not_present(self, respondent_backend: ContractBackend):
        """Absent statuses have no entry - the caller fills the zeros."""
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")

        assert respondent_backend.repo.count_by_status(assembly.id) == {RespondentStatus.POOL: 1}

    def test_returns_empty_for_an_assembly_with_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.count_by_status(uuid.uuid4()) == {}

    def test_counts_only_the_given_assembly(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        other = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001")
        _make_respondent(respondent_backend, other.id, external_id="R002")

        assert respondent_backend.repo.count_by_status(assembly.id) == {RespondentStatus.POOL: 1}


class TestGetAttributeValueCountsByStatus:
    def test_splits_each_value_by_status(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(respondent_backend, assembly.id, external_id="R002", attributes={"gender": "Female"})
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R003",
            attributes={"gender": "Female"},
            status=RespondentStatus.CONFIRMED,
        )
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R004",
            attributes={"gender": "Male"},
            status=RespondentStatus.SELECTED,
        )

        assert respondent_backend.repo.get_attribute_value_counts_by_status(assembly.id, "gender") == {
            "Female": {RespondentStatus.POOL: 2, RespondentStatus.CONFIRMED: 1},
            "Male": {RespondentStatus.SELECTED: 1},
        }

    def test_excludes_deleted_respondents(self, respondent_backend: ContractBackend):
        """A deleted respondent's details are blanked, so they belong in no distribution."""
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R002",
            attributes={"gender": "Female"},
            status=RespondentStatus.DELETED,
        )

        assert respondent_backend.repo.get_attribute_value_counts_by_status(assembly.id, "gender") == {
            "Female": {RespondentStatus.POOL: 1},
        }

    def test_counts_withdrawn_respondents(self, respondent_backend: ContractBackend):
        """Withdrawn is a status like any other here - the service decides what to include."""
        assembly = respondent_backend.make_assembly()
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R001",
            attributes={"gender": "Female"},
            status=RespondentStatus.WITHDRAWN,
        )

        assert respondent_backend.repo.get_attribute_value_counts_by_status(assembly.id, "gender") == {
            "Female": {RespondentStatus.WITHDRAWN: 1},
        }

    def test_skips_respondents_without_the_attribute(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(respondent_backend, assembly.id, external_id="R002", attributes={"age": "30-44"})

        assert respondent_backend.repo.get_attribute_value_counts_by_status(assembly.id, "gender") == {
            "Female": {RespondentStatus.POOL: 1},
        }

    def test_returns_empty_for_an_unknown_attribute(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})

        assert respondent_backend.repo.get_attribute_value_counts_by_status(assembly.id, "nosuch") == {}

    def test_a_non_string_value_is_keyed_as_text(self, respondent_backend: ContractBackend):
        """``attributes`` is dict[str, Any], and the SQL reads it with ->>, which renders text.

        Targets are compared against these keys as strings, so a number that came
        in unquoted has to arrive here as "42" from both backends or the fake and
        the real repository disagree about whether a target value matches.
        """
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"household": 42})

        assert respondent_backend.repo.get_attribute_value_counts_by_status(assembly.id, "household") == {
            "42": {RespondentStatus.POOL: 1},
        }

    def test_returns_empty_for_an_assembly_with_no_respondents(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get_attribute_value_counts_by_status(uuid.uuid4(), "gender") == {}


class TestGetAttributeValueAvailableCounts:
    def test_counts_pool_respondents_who_are_not_ruled_out(self, respondent_backend: ContractBackend):
        """Unset eligible / can_attend still count - only an explicit False excludes."""
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R002",
            attributes={"gender": "Female"},
            eligible=True,
            can_attend=True,
        )

        assert respondent_backend.repo.get_attribute_value_available_counts(
            assembly.id, "gender", address_check=False
        ) == {"Female": 2}

    def test_excludes_the_ineligible_and_those_who_cannot_attend(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R002",
            attributes={"gender": "Female"},
            eligible=False,
        )
        _make_respondent(
            respondent_backend,
            assembly.id,
            external_id="R003",
            attributes={"gender": "Female"},
            can_attend=False,
        )

        assert respondent_backend.repo.get_attribute_value_available_counts(
            assembly.id, "gender", address_check=False
        ) == {"Female": 1}

    def test_counts_only_the_pool(self, respondent_backend: ContractBackend):
        """Selected, confirmed and withdrawn respondents are no longer available to select."""
        assembly = respondent_backend.make_assembly()
        _make_respondent(respondent_backend, assembly.id, external_id="R001", attributes={"gender": "Female"})
        for index, status in enumerate(
            (RespondentStatus.SELECTED, RespondentStatus.CONFIRMED, RespondentStatus.WITHDRAWN),
        ):
            _make_respondent(
                respondent_backend,
                assembly.id,
                external_id=f"R10{index}",
                attributes={"gender": "Female"},
                status=status,
            )

        assert respondent_backend.repo.get_attribute_value_available_counts(
            assembly.id, "gender", address_check=False
        ) == {"Female": 1}

    def test_returns_empty_for_an_assembly_with_no_respondents(self, respondent_backend: ContractBackend):
        assert (
            respondent_backend.repo.get_attribute_value_available_counts(uuid.uuid4(), "gender", address_check=False)
            == {}
        )


class TestGetByAssemblyIdStatuses:
    def _add_with_created_at(self, backend, assembly_id, external_id, created_at, status=RespondentStatus.POOL):
        respondent = Respondent(
            assembly_id=assembly_id,
            external_id=external_id,
            selection_status=status,
            created_at=created_at,
        )
        backend.repo.add(respondent)
        backend.commit()
        return respondent

    def test_orders_by_created_at_ascending(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        self._add_with_created_at(respondent_backend, assembly.id, "R-new", datetime(2026, 3, 1, tzinfo=UTC))
        self._add_with_created_at(respondent_backend, assembly.id, "R-old", datetime(2026, 1, 1, tzinfo=UTC))
        self._add_with_created_at(respondent_backend, assembly.id, "R-mid", datetime(2026, 2, 1, tzinfo=UTC))

        result = respondent_backend.repo.get_by_assembly_id_statuses(assembly.id)

        assert [r.external_id for r in result] == ["R-old", "R-mid", "R-new"]

    def test_none_returns_all_except_deleted(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        self._add_with_created_at(
            respondent_backend, assembly.id, "R-pool", datetime(2026, 1, 1, tzinfo=UTC), RespondentStatus.POOL
        )
        self._add_with_created_at(
            respondent_backend, assembly.id, "R-del", datetime(2026, 1, 2, tzinfo=UTC), RespondentStatus.DELETED
        )

        result = respondent_backend.repo.get_by_assembly_id_statuses(assembly.id)

        assert {r.external_id for r in result} == {"R-pool"}

    def test_filters_to_given_statuses_ordered(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        self._add_with_created_at(
            respondent_backend, assembly.id, "R-pool", datetime(2026, 1, 1, tzinfo=UTC), RespondentStatus.POOL
        )
        self._add_with_created_at(
            respondent_backend, assembly.id, "R-conf", datetime(2026, 1, 3, tzinfo=UTC), RespondentStatus.CONFIRMED
        )
        self._add_with_created_at(
            respondent_backend, assembly.id, "R-sel", datetime(2026, 1, 2, tzinfo=UTC), RespondentStatus.SELECTED
        )

        result = respondent_backend.repo.get_by_assembly_id_statuses(
            assembly.id, [RespondentStatus.SELECTED, RespondentStatus.CONFIRMED]
        )

        assert [r.external_id for r in result] == ["R-sel", "R-conf"]


def _attributed_respondent(
    backend: ContractBackend,
    assembly_id: uuid.UUID,
    page_id: uuid.UUID | None,
    status: RespondentStatus = RespondentStatus.POOL,
) -> Respondent:
    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=f"EXT-{uuid.uuid4().hex[:8]}",
        registration_page_id=page_id,
        selection_status=status,
    )
    backend.repo.add(respondent)
    backend.commit()
    return respondent


class TestRegistrationPageAttribution:
    def test_registration_page_id_round_trips(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        page = respondent_backend.make_registration_page(assembly_id=assembly.id)
        respondent = _attributed_respondent(respondent_backend, assembly.id, page.id)

        retrieved = respondent_backend.fresh_get_respondent(respondent.id)
        assert retrieved is not None
        assert retrieved.registration_page_id == page.id

    def test_defaults_to_none_for_respondents_from_elsewhere(self, respondent_backend: ContractBackend):
        """CSV, GSheet and manual respondents never came through a registration page."""
        assembly = respondent_backend.make_assembly()
        respondent = _attributed_respondent(respondent_backend, assembly.id, None)

        retrieved = respondent_backend.fresh_get_respondent(respondent.id)
        assert retrieved is not None
        assert retrieved.registration_page_id is None

    def test_counts_are_grouped_by_page(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        first = respondent_backend.make_registration_page(assembly_id=assembly.id, name="English")
        second = respondent_backend.make_registration_page(assembly_id=assembly.id, name="Espanol")
        _attributed_respondent(respondent_backend, assembly.id, first.id)
        _attributed_respondent(respondent_backend, assembly.id, first.id)
        _attributed_respondent(respondent_backend, assembly.id, second.id)
        _attributed_respondent(respondent_backend, assembly.id, None)

        counts = respondent_backend.repo.count_by_registration_page(assembly.id)
        assert counts == {first.id: 2, second.id: 1}

    def test_counts_are_grouped_by_page_and_status(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        page = respondent_backend.make_registration_page(assembly_id=assembly.id)
        _attributed_respondent(respondent_backend, assembly.id, page.id)
        _attributed_respondent(respondent_backend, assembly.id, page.id)
        _attributed_respondent(respondent_backend, assembly.id, page.id, RespondentStatus.TEST_SUBMISSION)
        _attributed_respondent(respondent_backend, assembly.id, None)
        _attributed_respondent(respondent_backend, assembly.id, None, RespondentStatus.WITHDRAWN)

        counts = respondent_backend.repo.count_by_registration_page_and_status(assembly.id)
        assert counts == {
            page.id: {RespondentStatus.POOL: 2, RespondentStatus.TEST_SUBMISSION: 1},
            None: {RespondentStatus.POOL: 1, RespondentStatus.WITHDRAWN: 1},
        }

    def test_counts_by_page_and_status_ignore_other_assemblies(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        other = respondent_backend.make_assembly()
        _attributed_respondent(respondent_backend, other.id, None)

        assert respondent_backend.repo.count_by_registration_page_and_status(assembly.id) == {}


class TestCountByAssemblyIds:
    def test_counts_each_assembly_leaving_out_deleted_and_empty(self, respondent_backend: ContractBackend):
        busy = respondent_backend.make_assembly()
        quiet = respondent_backend.make_assembly()
        empty = respondent_backend.make_assembly()
        elsewhere = respondent_backend.make_assembly()
        for _ in range(3):
            _make_respondent(respondent_backend, busy.id)
        _make_respondent(respondent_backend, busy.id, status=RespondentStatus.DELETED)
        _make_respondent(respondent_backend, quiet.id)
        _make_respondent(respondent_backend, elsewhere.id)

        counts = respondent_backend.repo.count_by_assembly_ids([busy.id, quiet.id, empty.id])

        assert counts == {busy.id: 3, quiet.id: 1}

    def test_no_ids_no_counts(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.count_by_assembly_ids([]) == {}


def _persist_run(backend: ContractBackend, assembly_id: uuid.UUID) -> uuid.UUID:
    """A completed selection run record, so a respondent's selection_run_id has a row to point at."""
    run_record = SelectionRunRecord(
        assembly_id=assembly_id,
        task_id=uuid.uuid4(),
        status=SelectionRunStatus.COMPLETED,
        task_type=SelectionTaskType.SELECT_FROM_DB,
    )
    backend.persist(run_record)
    backend.commit()
    return run_record.task_id


def _selected_in(
    backend: ContractBackend,
    assembly_id: uuid.UUID,
    external_id: str,
    run_id: uuid.UUID | None,
    status: RespondentStatus = RespondentStatus.SELECTED,
) -> Respondent:
    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=external_id,
        selection_status=status,
        selection_run_id=run_id,
    )
    backend.repo.add(respondent)
    backend.commit()
    return respondent


class TestSelectionRunFiltering:
    def test_count_by_selection_run_groups_by_run(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        first = _persist_run(respondent_backend, assembly.id)
        second = _persist_run(respondent_backend, assembly.id)
        _selected_in(respondent_backend, assembly.id, "R001", first)
        _selected_in(respondent_backend, assembly.id, "R002", first, RespondentStatus.CONFIRMED)
        _selected_in(respondent_backend, assembly.id, "R003", second)
        _selected_in(respondent_backend, assembly.id, "R004", None, RespondentStatus.POOL)

        assert respondent_backend.repo.count_by_selection_run(assembly.id) == {first: 2, second: 1}

    def test_count_by_selection_run_is_scoped_to_the_assembly(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        other = respondent_backend.make_assembly()
        run = _persist_run(respondent_backend, other.id)
        _selected_in(respondent_backend, other.id, "R001", run)

        assert respondent_backend.repo.count_by_selection_run(assembly.id) == {}

    def test_paginated_filters_by_selection_run(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        first = _persist_run(respondent_backend, assembly.id)
        second = _persist_run(respondent_backend, assembly.id)
        _selected_in(respondent_backend, assembly.id, "R001", first)
        _selected_in(respondent_backend, assembly.id, "R002", second)
        _selected_in(respondent_backend, assembly.id, "R003", second, RespondentStatus.CONFIRMED)

        results, total = respondent_backend.repo.get_by_assembly_id_paginated(
            assembly.id, page=1, per_page=10, selection_run_id=second
        )

        assert total == 2
        assert {r.external_id for r in results} == {"R002", "R003"}

    def test_paginated_combines_selection_run_and_status(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        run = _persist_run(respondent_backend, assembly.id)
        _selected_in(respondent_backend, assembly.id, "R001", run)
        _selected_in(respondent_backend, assembly.id, "R002", run, RespondentStatus.CONFIRMED)

        results, total = respondent_backend.repo.get_by_assembly_id_paginated(
            assembly.id, page=1, per_page=10, status=RespondentStatus.CONFIRMED, selection_run_id=run
        )

        assert total == 1
        assert [r.external_id for r in results] == ["R002"]

    def test_statuses_query_filters_by_selection_run(self, respondent_backend: ContractBackend):
        assembly = respondent_backend.make_assembly()
        first = _persist_run(respondent_backend, assembly.id)
        second = _persist_run(respondent_backend, assembly.id)
        _selected_in(respondent_backend, assembly.id, "R001", first)
        _selected_in(respondent_backend, assembly.id, "R002", second)
        _selected_in(respondent_backend, assembly.id, "R003", None, RespondentStatus.POOL)

        result = respondent_backend.repo.get_by_assembly_id_statuses(assembly.id, None, selection_run_id=first)

        assert [r.external_id for r in result] == ["R001"]


def _checked(
    backend: ContractBackend,
    assembly_id: uuid.UUID,
    calc: AddressCheckCalc = AddressCheckCalc.NOT_CHECKED,
    decision: AddressCheckDecision = AddressCheckDecision.NONE,
    reason: AddressCheckReason = AddressCheckReason.NONE,
    status: RespondentStatus = RespondentStatus.POOL,
    created_at: datetime | None = None,
    matched_id: uuid.UUID | None = None,
) -> Respondent:
    respondent = Respondent(
        assembly_id=assembly_id,
        external_id=f"EXT-{uuid.uuid4().hex[:8]}",
        selection_status=status,
        address_check_calc=calc,
        address_check_decision=decision,
        address_check_reason=reason,
        address_check_matched_id=matched_id,
        created_at=created_at,
    )
    backend.repo.add(respondent)
    backend.commit()
    return respondent


class TestAddressCheckColumns:
    def test_the_four_values_round_trip(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        address = InvitedAddress(assembly_id=assembly.id, postcode="AB1 2CD", lines=["12 HIGH ST"])
        backend.persist(address)
        backend.commit()
        respondent = _checked(
            backend,
            assembly.id,
            calc=AddressCheckCalc.CHECK,
            decision=AddressCheckDecision.OK,
            reason=AddressCheckReason.FLAT_DIFFERS,
            matched_id=address.id,
        )

        fresh = backend.fresh_get_respondent(respondent.id)
        assert fresh is not None
        assert fresh.address_check_calc is AddressCheckCalc.CHECK
        assert fresh.address_check_decision is AddressCheckDecision.OK
        assert fresh.address_check_reason is AddressCheckReason.FLAT_DIFFERS
        assert fresh.address_check_matched_id == address.id
        assert fresh.address_check is AddressCheckState.OK

    def test_a_respondent_made_without_them_is_not_checked(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        respondent = _make_respondent(backend, backend.make_assembly().id)

        fresh = backend.fresh_get_respondent(respondent.id)
        assert fresh is not None
        assert fresh.address_check is AddressCheckState.NOT_CHECKED
        assert fresh.address_check_matched_id is None


class TestCountByAddressCheck:
    def test_the_decision_counts_before_the_calculated_value(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        _checked(backend, assembly.id)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, decision=AddressCheckDecision.OK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK, decision=AddressCheckDecision.BAD)
        _checked(backend, backend.make_assembly().id, calc=AddressCheckCalc.CHECK)

        assert backend.repo.count_by_address_check(assembly.id) == {
            AddressCheckState.NOT_CHECKED: 1,
            AddressCheckState.OK: 2,
            AddressCheckState.CHECK: 2,
            AddressCheckState.BAD: 1,
        }

    def test_deleted_respondents_are_left_out(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK, status=RespondentStatus.DELETED)

        assert backend.repo.count_by_address_check(assembly.id) == {AddressCheckState.OK: 1}

    def test_a_status_narrows_the_count(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, status=RespondentStatus.SELECTED)

        assert backend.repo.count_by_address_check(assembly.id, status=RespondentStatus.POOL) == {
            AddressCheckState.OK: 1
        }

    def test_no_respondents_gives_an_empty_count(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.count_by_address_check(respondent_backend.make_assembly().id) == {}


class TestGetForUpdate:
    def test_gives_the_respondent_as_stored(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        stored = _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, reason=AddressCheckReason.WORDS_DIFFER)

        found = backend.repo.get_for_update(stored.id)

        assert found is not None
        assert (found.id, found.address_check_calc) == (stored.id, AddressCheckCalc.CHECK)

    def test_nobody_by_that_id_is_none(self, respondent_backend: ContractBackend):
        assert respondent_backend.repo.get_for_update(uuid.uuid4()) is None


class TestGetWaitingForAddressCheck:
    def test_check_and_not_checked_wait_and_decided_do_not(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        check = _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, reason=AddressCheckReason.WORDS_DIFFER)
        unchecked = _checked(backend, assembly.id)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, decision=AddressCheckDecision.OK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, decision=AddressCheckDecision.BAD)

        assert {r.id for r in backend.repo.get_waiting_for_address_check(assembly.id)} == {check.id, unchecked.id}

    def test_only_the_pool_and_test_submissions_wait(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        pool = _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK)
        test = _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, status=RespondentStatus.TEST_SUBMISSION)
        for status in (RespondentStatus.SELECTED, RespondentStatus.CONFIRMED, RespondentStatus.DELETED):
            _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, status=status)

        assert {r.id for r in backend.repo.get_waiting_for_address_check(assembly.id)} == {pool.id, test.id}

    def test_ordered_by_reason_then_oldest_first(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        older, newer = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
        several = _checked(
            backend, assembly.id, AddressCheckCalc.CHECK, reason=AddressCheckReason.SEVERAL_MATCH, created_at=older
        )
        late_typo = _checked(
            backend,
            assembly.id,
            AddressCheckCalc.CHECK,
            reason=AddressCheckReason.POSTCODE_NOT_ON_LIST,
            created_at=newer,
        )
        early_typo = _checked(
            backend,
            assembly.id,
            AddressCheckCalc.CHECK,
            reason=AddressCheckReason.POSTCODE_NOT_ON_LIST,
            created_at=older,
        )
        unchecked = _checked(backend, assembly.id, created_at=newer)

        waiting = backend.repo.get_waiting_for_address_check(assembly.id)
        assert [r.id for r in waiting] == [unchecked.id, early_typo.id, late_typo.id, several.id]

        page = backend.repo.get_waiting_for_address_check(assembly.id, limit=2, offset=1)
        assert [r.id for r in page] == [early_typo.id, late_typo.id]
        assert [r.id for r in backend.repo.get_waiting_for_address_check(assembly.id, offset=3)] == [several.id]
        assert backend.repo.count_waiting_for_address_check(assembly.id) == 4
        assert backend.repo.count_waiting_for_address_check(backend.make_assembly().id) == 0


class TestGetByMatchedAddress:
    def test_returns_everyone_matched_to_the_address(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        here = InvitedAddress(assembly_id=assembly.id, postcode="AB1 2CD", lines=["12 HIGH ST"])
        there = InvitedAddress(assembly_id=assembly.id, postcode="AB1 2CD", lines=["14 HIGH ST"])
        backend.persist(here, there)
        backend.commit()
        first = _checked(backend, assembly.id, calc=AddressCheckCalc.OK, matched_id=here.id)
        second = _checked(backend, assembly.id, calc=AddressCheckCalc.OK, matched_id=here.id)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK, matched_id=there.id)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK, matched_id=here.id, status=RespondentStatus.DELETED)

        assert {r.id for r in backend.repo.get_by_matched_address(assembly.id, here.id)} == {first.id, second.id}


class TestPaginatedAddressCheckFilter:
    def test_filters_on_the_value_that_counts(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        check = _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK, decision=AddressCheckDecision.BAD)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK)

        found, total = backend.repo.get_by_assembly_id_paginated(assembly.id, address_check=AddressCheckState.CHECK)
        assert total == 1
        assert [r.id for r in found] == [check.id]

    def test_no_filter_returns_everyone(self, respondent_backend: ContractBackend):
        backend = respondent_backend
        assembly = backend.make_assembly()
        _checked(backend, assembly.id, calc=AddressCheckCalc.CHECK)
        _checked(backend, assembly.id, calc=AddressCheckCalc.OK)

        _found, total = backend.repo.get_by_assembly_id_paginated(assembly.id)
        assert total == 2


class TestTheAddressCheckGate:
    """Available for selection, with the project's address check applied and without."""

    def _pool(self, backend: ContractBackend) -> uuid.UUID:
        """One respondent of each address check value in the pool, and an OK one who is not available anyway."""
        assembly = backend.make_assembly()
        for calc, decision in [
            (AddressCheckCalc.OK, AddressCheckDecision.NONE),
            (AddressCheckCalc.CHECK, AddressCheckDecision.OK),
            (AddressCheckCalc.CHECK, AddressCheckDecision.NONE),
            (AddressCheckCalc.OK, AddressCheckDecision.BAD),
            (AddressCheckCalc.NOT_CHECKED, AddressCheckDecision.NONE),
        ]:
            respondent = _checked(backend, assembly.id, calc=calc, decision=decision)
            respondent.attributes = {"gender": "Female"}
        selected = _checked(backend, assembly.id, calc=AddressCheckCalc.OK, status=RespondentStatus.SELECTED)
        selected.attributes = {"gender": "Female"}
        backend.commit()
        return assembly.id

    def test_count_available(self, respondent_backend: ContractBackend):
        assembly_id = self._pool(respondent_backend)
        assert respondent_backend.repo.count_available_for_selection(assembly_id, address_check=True) == 2
        assert respondent_backend.repo.count_available_for_selection(assembly_id, address_check=False) == 5

    def test_available_counts_by_value(self, respondent_backend: ContractBackend):
        assembly_id = self._pool(respondent_backend)
        repo = respondent_backend.repo
        assert repo.get_attribute_value_available_counts(assembly_id, "gender", address_check=True) == {"Female": 2}
        assert repo.get_attribute_value_available_counts(assembly_id, "gender", address_check=False) == {"Female": 5}

    def test_the_pool_a_selection_reads(self, respondent_backend: ContractBackend):
        assembly_id = self._pool(respondent_backend)
        gated = respondent_backend.repo.get_by_assembly_id(
            assembly_id, status=RespondentStatus.POOL, eligible_only=True, address_check=AddressCheckState.OK
        )
        assert len(gated) == 2
        assert {r.address_check for r in gated} == {AddressCheckState.OK}
        ungated = respondent_backend.repo.get_by_assembly_id(
            assembly_id, status=RespondentStatus.POOL, eligible_only=True
        )
        assert len(ungated) == 5

    def test_the_filter_reads_each_value(self, respondent_backend: ContractBackend):
        assembly_id = self._pool(respondent_backend)
        counts = {
            state: len(respondent_backend.repo.get_by_assembly_id(assembly_id, address_check=state))
            for state in AddressCheckState
        }
        assert counts == {
            AddressCheckState.NOT_CHECKED: 1,
            AddressCheckState.OK: 3,
            AddressCheckState.CHECK: 1,
            AddressCheckState.BAD: 1,
        }
