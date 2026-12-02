"""ABOUTME: Contract tests for SelectionRunRecordRepository.
ABOUTME: Each test runs against both fake and SQL backends to verify identical behaviour."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.value_objects import WRITING_TASK_TYPES, SelectionRunStatus, SelectionTaskType

if TYPE_CHECKING:
    from tests.contract.conftest import ContractBackend


def _make_record(
    backend: ContractBackend,
    assembly_id: uuid.UUID,
    status: SelectionRunStatus = SelectionRunStatus.PENDING,
    task_type: SelectionTaskType = SelectionTaskType.SELECT_FROM_DB,
    created_at: datetime | None = None,
) -> SelectionRunRecord:
    record = SelectionRunRecord(
        assembly_id=assembly_id,
        task_id=uuid.uuid4(),
        status=status,
        task_type=task_type,
        created_at=created_at,
    )
    backend.repo.add(record)
    backend.commit()
    return record


class TestAddAndGet:
    def test_add_and_get_by_task_id(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        record = _make_record(selection_run_backend, assembly.id)

        retrieved = selection_run_backend.repo.get(record.task_id)
        assert retrieved is not None
        assert retrieved.task_id == record.task_id
        assert retrieved.assembly_id == assembly.id

    def test_get_nonexistent_returns_none(self, selection_run_backend: ContractBackend):
        assert selection_run_backend.repo.get(uuid.uuid4()) is None

    def test_all_returns_added_records(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        r1 = _make_record(selection_run_backend, assembly.id)
        r2 = _make_record(selection_run_backend, assembly.id)

        all_records = list(selection_run_backend.repo.all())
        task_ids = {r.task_id for r in all_records}
        assert r1.task_id in task_ids
        assert r2.task_id in task_ids


class TestTargetsUsedRoundTrip:
    def test_targets_used_persists_and_round_trips(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        snapshot = [
            {
                "name": "Gender",
                "sort_order": 0,
                "values": [
                    {
                        "value": "Man",
                        "min": 5,
                        "max": 7,
                        "min_flex": 0,
                        "max_flex": -1,
                        "percentage_target": 50.0,
                    },
                    {
                        "value": "Woman",
                        "min": 5,
                        "max": 7,
                        "min_flex": 0,
                        "max_flex": -1,
                        "percentage_target": 50.0,
                    },
                ],
            },
        ]
        record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.PENDING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            targets_used=snapshot,
        )
        selection_run_backend.repo.add(record)
        selection_run_backend.commit()

        retrieved = selection_run_backend.repo.get_by_task_id(record.task_id)
        assert retrieved is not None
        assert retrieved.targets_used == snapshot

    def test_targets_used_default_empty(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        record = _make_record(selection_run_backend, assembly.id)

        retrieved = selection_run_backend.repo.get_by_task_id(record.task_id)
        assert retrieved is not None
        assert retrieved.targets_used == []


class TestGetByTaskId:
    def test_finds_by_task_id(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        record = _make_record(selection_run_backend, assembly.id)

        retrieved = selection_run_backend.repo.get_by_task_id(record.task_id)
        assert retrieved is not None
        assert retrieved.task_id == record.task_id

    def test_returns_none_for_nonexistent(self, selection_run_backend: ContractBackend):
        assert selection_run_backend.repo.get_by_task_id(uuid.uuid4()) is None


class TestGetByAssemblyId:
    def test_returns_records_for_assembly(self, selection_run_backend: ContractBackend):
        a1 = selection_run_backend.make_assembly()
        a2 = selection_run_backend.make_assembly()
        _make_record(selection_run_backend, a1.id)
        _make_record(selection_run_backend, a1.id)
        _make_record(selection_run_backend, a2.id)

        records = list(selection_run_backend.repo.get_by_assembly_id(a1.id))
        assert len(records) == 2
        assert all(r.assembly_id == a1.id for r in records)

    def test_returns_empty_for_no_records(self, selection_run_backend: ContractBackend):
        assert list(selection_run_backend.repo.get_by_assembly_id(uuid.uuid4())) == []


class TestGetLatestForAssembly:
    def test_returns_most_recent(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        _make_record(selection_run_backend, assembly.id, created_at=datetime.now(UTC) - timedelta(hours=2))
        newer = _make_record(selection_run_backend, assembly.id, created_at=datetime.now(UTC))

        latest = selection_run_backend.repo.get_latest_for_assembly(assembly.id)
        assert latest is not None
        assert latest.task_id == newer.task_id

    def test_returns_none_for_no_records(self, selection_run_backend: ContractBackend):
        assert selection_run_backend.repo.get_latest_for_assembly(uuid.uuid4()) is None


class TestGetLatestForAssemblyByTaskType:
    def test_filter_returns_newest_matching(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        now = datetime.now(UTC)
        select_old = _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.SELECT_GSHEET,
            created_at=now - timedelta(hours=3),
        )
        select_new = _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.SELECT_GSHEET,
            created_at=now - timedelta(hours=2),
        )
        # newer cleanup should not be returned by SELECT_GSHEET filter
        _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.DELETE_OLD_TABS,
            created_at=now - timedelta(hours=1),
        )
        _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.LOAD_GSHEET,
            created_at=now,
        )

        latest = selection_run_backend.repo.get_latest_for_assembly(
            assembly.id, task_type=SelectionTaskType.SELECT_GSHEET
        )
        assert latest is not None
        assert latest.task_id == select_new.task_id
        assert latest.task_id != select_old.task_id

    def test_no_task_type_returns_newest_overall(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        now = datetime.now(UTC)
        _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.SELECT_GSHEET,
            created_at=now - timedelta(hours=2),
        )
        newest = _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.DELETE_OLD_TABS,
            created_at=now,
        )

        latest = selection_run_backend.repo.get_latest_for_assembly(assembly.id)
        assert latest is not None
        assert latest.task_id == newest.task_id

    def test_filter_returns_none_when_no_match(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )
        latest = selection_run_backend.repo.get_latest_for_assembly(
            assembly.id, task_type=SelectionTaskType.SELECT_GSHEET
        )
        assert latest is None


class TestGetRecentForAssembly:
    def test_returns_newest_first_up_to_limit(self, selection_run_backend: ContractBackend):
        """Records come back ordered newest-first, capped at the limit."""
        assembly = selection_run_backend.make_assembly()
        now = datetime.now(UTC)
        made = [
            _make_record(
                selection_run_backend,
                assembly.id,
                task_type=SelectionTaskType.SELECT_GSHEET,
                created_at=now - timedelta(minutes=10 * (5 - i)),
            )
            for i in range(5)
        ]

        recent = selection_run_backend.repo.get_recent_for_assembly(
            assembly.id, task_type=SelectionTaskType.SELECT_GSHEET, limit=3
        )
        assert [r.task_id for r in recent] == [made[4].task_id, made[3].task_id, made[2].task_id]

    def test_filters_by_task_type(self, selection_run_backend: ContractBackend):
        """Only records of the requested task type are returned."""
        assembly = selection_run_backend.make_assembly()
        now = datetime.now(UTC)
        select_record = _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.SELECT_GSHEET,
            created_at=now - timedelta(hours=2),
        )
        _make_record(
            selection_run_backend,
            assembly.id,
            task_type=SelectionTaskType.DELETE_OLD_TABS,
            created_at=now,
        )

        recent = selection_run_backend.repo.get_recent_for_assembly(
            assembly.id, task_type=SelectionTaskType.SELECT_GSHEET, limit=3
        )
        assert [r.task_id for r in recent] == [select_record.task_id]

    def test_scopes_to_assembly(self, selection_run_backend: ContractBackend):
        """Records from other assemblies are excluded."""
        a1 = selection_run_backend.make_assembly()
        a2 = selection_run_backend.make_assembly()
        mine = _make_record(selection_run_backend, a1.id, task_type=SelectionTaskType.SELECT_GSHEET)
        _make_record(selection_run_backend, a2.id, task_type=SelectionTaskType.SELECT_GSHEET)

        recent = selection_run_backend.repo.get_recent_for_assembly(
            a1.id, task_type=SelectionTaskType.SELECT_GSHEET, limit=3
        )
        assert [r.task_id for r in recent] == [mine.task_id]

    def test_returns_empty_when_none(self, selection_run_backend: ContractBackend):
        """No matching records yields an empty list."""
        recent = selection_run_backend.repo.get_recent_for_assembly(
            uuid.uuid4(), task_type=SelectionTaskType.SELECT_GSHEET, limit=3
        )
        assert recent == []


class TestPruneByStatus:
    def test_keeps_newest_successful_up_to_limit(self, selection_run_backend: ContractBackend):
        """Only the newest ``keep_successful`` completed records survive."""
        assembly = selection_run_backend.make_assembly()
        now = datetime.now(UTC)
        completed = [
            _make_record(
                selection_run_backend,
                assembly.id,
                status=SelectionRunStatus.COMPLETED,
                created_at=now - timedelta(minutes=10 * (5 - i)),
            )
            for i in range(5)
        ]

        deleted = selection_run_backend.repo.prune_by_status(assembly.id, keep_successful=2, keep_failed=40)
        selection_run_backend.commit()

        assert deleted == 3
        remaining = {r.task_id for r in selection_run_backend.repo.get_by_assembly_id(assembly.id)}
        assert remaining == {completed[3].task_id, completed[4].task_id}

    def test_keeps_successful_and_failed_in_separate_buckets(self, selection_run_backend: ContractBackend):
        """Failed records are retained independently of the successful limit."""
        assembly = selection_run_backend.make_assembly()
        now = datetime.now(UTC)
        # Five completed, but only keep_successful=1
        completed = [
            _make_record(
                selection_run_backend,
                assembly.id,
                status=SelectionRunStatus.COMPLETED,
                created_at=now - timedelta(minutes=100 - i),
            )
            for i in range(5)
        ]
        # Three failed, keep_failed=2
        failed = [
            _make_record(
                selection_run_backend,
                assembly.id,
                status=SelectionRunStatus.FAILED,
                created_at=now - timedelta(minutes=50 - i),
            )
            for i in range(3)
        ]

        deleted = selection_run_backend.repo.prune_by_status(assembly.id, keep_successful=1, keep_failed=2)
        selection_run_backend.commit()

        remaining = {r.task_id for r in selection_run_backend.repo.get_by_assembly_id(assembly.id)}
        # newest 1 completed + newest 2 failed
        assert remaining == {completed[4].task_id, failed[2].task_id, failed[1].task_id}
        assert deleted == 5

    def test_cancelled_counts_as_failed_bucket(self, selection_run_backend: ContractBackend):
        """Cancelled runs share the non-successful bucket with failed runs."""
        assembly = selection_run_backend.make_assembly()
        cancelled = _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.CANCELLED)

        selection_run_backend.repo.prune_by_status(assembly.id, keep_successful=0, keep_failed=5)
        selection_run_backend.commit()

        remaining = {r.task_id for r in selection_run_backend.repo.get_by_assembly_id(assembly.id)}
        assert remaining == {cancelled.task_id}

    def test_never_prunes_in_flight(self, selection_run_backend: ContractBackend):
        """Pending and running records are always kept, even at zero limits."""
        assembly = selection_run_backend.make_assembly()
        pending = _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.PENDING)
        running = _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.RUNNING)
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.COMPLETED)

        selection_run_backend.repo.prune_by_status(assembly.id, keep_successful=0, keep_failed=0)
        selection_run_backend.commit()

        remaining = {r.task_id for r in selection_run_backend.repo.get_by_assembly_id(assembly.id)}
        assert remaining == {pending.task_id, running.task_id}

    def test_does_not_touch_other_assemblies(self, selection_run_backend: ContractBackend):
        """Pruning one assembly leaves another assembly's records intact."""
        a = selection_run_backend.make_assembly()
        b = selection_run_backend.make_assembly()
        for _ in range(5):
            _make_record(selection_run_backend, a.id, status=SelectionRunStatus.COMPLETED)
        b_records = [_make_record(selection_run_backend, b.id, status=SelectionRunStatus.COMPLETED) for _ in range(3)]

        selection_run_backend.repo.prune_by_status(a.id, keep_successful=1, keep_failed=0)
        selection_run_backend.commit()

        remaining_b = {r.task_id for r in selection_run_backend.repo.get_by_assembly_id(b.id)}
        assert remaining_b == {r.task_id for r in b_records}


class TestGetRunningTasks:
    def test_returns_running_tasks(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        running = _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.RUNNING)
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.COMPLETED)

        tasks = list(selection_run_backend.repo.get_running_tasks())
        assert len(tasks) == 1
        assert tasks[0].task_id == running.task_id

    def test_returns_empty_when_none_running(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.COMPLETED)

        assert list(selection_run_backend.repo.get_running_tasks()) == []


class TestGetAllUnfinished:
    def test_returns_pending_and_running(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        pending = _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.PENDING)
        running = _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.RUNNING)
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.COMPLETED)
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.FAILED)

        unfinished = selection_run_backend.repo.get_all_unfinished()
        task_ids = {r.task_id for r in unfinished}
        assert len(unfinished) == 2
        assert pending.task_id in task_ids
        assert running.task_id in task_ids

    def test_returns_empty_when_all_finished(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.COMPLETED)

        assert selection_run_backend.repo.get_all_unfinished() == []


class TestGetUnfinishedForAssembly:
    def _seed(self, backend: ContractBackend) -> tuple[uuid.UUID, uuid.UUID]:
        """Two assemblies, each with a mix of unfinished and finished records. Returns (a, b)."""
        a = backend.make_assembly().id
        b = backend.make_assembly().id
        now = datetime.now(UTC)
        for assembly_id, status, task_type, minutes_ago in [
            (a, SelectionRunStatus.RUNNING, SelectionTaskType.SELECT_FROM_DB, 30),
            (a, SelectionRunStatus.PENDING, SelectionTaskType.LIST_OLD_TABS, 10),
            (a, SelectionRunStatus.PENDING, SelectionTaskType.DELETE_OLD_TABS, 20),
            (a, SelectionRunStatus.COMPLETED, SelectionTaskType.SELECT_GSHEET, 5),
            (a, SelectionRunStatus.FAILED, SelectionTaskType.SELECT_FROM_DB, 4),
            (a, SelectionRunStatus.CANCELLED, SelectionTaskType.SELECT_FROM_DB, 3),
            (b, SelectionRunStatus.RUNNING, SelectionTaskType.SELECT_GSHEET, 1),
        ]:
            _make_record(backend, assembly_id, status, task_type, created_at=now - timedelta(minutes=minutes_ago))
        return a, b

    def test_returns_only_unfinished_records_of_the_assembly_oldest_first(self, selection_run_backend: ContractBackend):
        """Finished records and other assemblies' records are left out; the oldest unfinished comes first."""
        a, _b = self._seed(selection_run_backend)

        found = selection_run_backend.repo.get_unfinished_for_assembly(a)

        assert [r.task_type for r in found] == [
            SelectionTaskType.SELECT_FROM_DB,
            SelectionTaskType.DELETE_OLD_TABS,
            SelectionTaskType.LIST_OLD_TABS,
        ]
        assert all(r.assembly_id == a for r in found)

    def test_task_type_filter_leaves_out_other_task_types(self, selection_run_backend: ContractBackend):
        """Filtering to the writing task types hides the pending read-only tab listing."""
        a, _b = self._seed(selection_run_backend)

        found = selection_run_backend.repo.get_unfinished_for_assembly(a, WRITING_TASK_TYPES)

        assert [r.task_type for r in found] == [SelectionTaskType.SELECT_FROM_DB, SelectionTaskType.DELETE_OLD_TABS]

    def test_empty_when_nothing_unfinished(self, selection_run_backend: ContractBackend):
        """An assembly whose runs have all finished has nothing unfinished."""
        assembly = selection_run_backend.make_assembly()
        _make_record(selection_run_backend, assembly.id, status=SelectionRunStatus.COMPLETED)

        assert selection_run_backend.repo.get_unfinished_for_assembly(assembly.id) == []


class TestGetByAssemblyIdPaginatedSince:
    def test_since_keeps_records_from_that_moment_on(self, selection_run_backend: ContractBackend):
        """Records created before ``since`` are neither returned nor counted."""
        assembly = selection_run_backend.make_assembly()
        base = datetime(2026, 1, 1, tzinfo=UTC)
        _make_record(selection_run_backend, assembly.id, created_at=base - timedelta(hours=1))
        at_since = _make_record(selection_run_backend, assembly.id, created_at=base)
        later = _make_record(selection_run_backend, assembly.id, created_at=base + timedelta(hours=1))

        rows, total = selection_run_backend.repo.get_by_assembly_id_paginated(assembly.id, since=base)

        assert total == 2
        assert [record.task_id for record, _user in rows] == [later.task_id, at_since.task_id]

    def test_without_since_returns_everything(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        base = datetime(2026, 1, 1, tzinfo=UTC)
        _make_record(selection_run_backend, assembly.id, created_at=base - timedelta(hours=1))
        _make_record(selection_run_backend, assembly.id, created_at=base)

        _rows, total = selection_run_backend.repo.get_by_assembly_id_paginated(assembly.id)

        assert total == 2


class TestGetHistorySummaries:
    def test_returns_every_run_oldest_first(self, selection_run_backend: ContractBackend):
        """Each summary carries the fields the history naming needs, in creation order."""
        assembly = selection_run_backend.make_assembly()
        base = datetime(2026, 1, 1, tzinfo=UTC)
        newer = _make_record(
            selection_run_backend,
            assembly.id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
            created_at=base + timedelta(hours=1),
        )
        older = _make_record(
            selection_run_backend,
            assembly.id,
            status=SelectionRunStatus.FAILED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            created_at=base,
        )

        summaries = selection_run_backend.repo.get_history_summaries(assembly.id)

        assert [s.task_id for s in summaries] == [older.task_id, newer.task_id]
        assert summaries[0].task_type == SelectionTaskType.SELECT_FROM_DB
        assert summaries[0].status == SelectionRunStatus.FAILED
        assert summaries[0].created_at == base
        assert summaries[1].task_type == SelectionTaskType.SELECT_REPLACEMENT_FROM_DB
        assert summaries[1].status == SelectionRunStatus.COMPLETED

    def test_scopes_to_assembly(self, selection_run_backend: ContractBackend):
        a1 = selection_run_backend.make_assembly()
        a2 = selection_run_backend.make_assembly()
        mine = _make_record(selection_run_backend, a1.id)
        _make_record(selection_run_backend, a2.id)

        summaries = selection_run_backend.repo.get_history_summaries(a1.id)

        assert [s.task_id for s in summaries] == [mine.task_id]

    def test_returns_empty_when_none(self, selection_run_backend: ContractBackend):
        assert selection_run_backend.repo.get_history_summaries(uuid.uuid4()) == []


class TestAppendLog:
    def test_adds_the_messages_after_those_already_there(self, selection_run_backend: ContractBackend):
        record = _make_record(selection_run_backend, selection_run_backend.make_assembly().id)
        selection_run_backend.repo.append_log(record.task_id, "first")
        selection_run_backend.commit()

        selection_run_backend.repo.append_log(record.task_id, "second", "third")
        selection_run_backend.commit()

        assert selection_run_backend.repo.get_by_task_id(record.task_id).log_messages == ["first", "second", "third"]

    def test_a_record_already_read_shows_the_new_messages(self, selection_run_backend: ContractBackend):
        record = _make_record(selection_run_backend, selection_run_backend.make_assembly().id)
        held = selection_run_backend.repo.get_by_task_id(record.task_id)

        selection_run_backend.repo.append_log(record.task_id, "added")

        assert held.log_messages == ["added"]

    def test_leaves_the_status_alone(self, selection_run_backend: ContractBackend):
        record = _make_record(
            selection_run_backend, selection_run_backend.make_assembly().id, status=SelectionRunStatus.FAILED
        )

        selection_run_backend.repo.append_log(record.task_id, "late line")
        selection_run_backend.commit()

        assert selection_run_backend.repo.get_by_task_id(record.task_id).status == SelectionRunStatus.FAILED

    def test_an_unknown_task_is_ignored(self, selection_run_backend: ContractBackend):
        selection_run_backend.repo.append_log(uuid.uuid4(), "nobody hears this")
        selection_run_backend.commit()


class TestSetProgress:
    def test_sets_the_progress_of_a_running_record(self, selection_run_backend: ContractBackend):
        record = _make_record(
            selection_run_backend, selection_run_backend.make_assembly().id, status=SelectionRunStatus.RUNNING
        )

        selection_run_backend.repo.set_progress(record.task_id, {"phase": "solve", "current": 3})
        selection_run_backend.commit()

        assert selection_run_backend.repo.get_by_task_id(record.task_id).progress == {"phase": "solve", "current": 3}

    def test_a_record_already_read_shows_the_progress(self, selection_run_backend: ContractBackend):
        record = _make_record(
            selection_run_backend, selection_run_backend.make_assembly().id, status=SelectionRunStatus.RUNNING
        )
        held = selection_run_backend.repo.get_by_task_id(record.task_id)

        selection_run_backend.repo.set_progress(record.task_id, {"phase": "solve"})

        assert held.progress == {"phase": "solve"}

    def test_does_nothing_unless_the_record_is_running(self, selection_run_backend: ContractBackend):
        assembly = selection_run_backend.make_assembly()
        records = [
            _make_record(selection_run_backend, assembly.id, status=status)
            for status in (SelectionRunStatus.PENDING, SelectionRunStatus.COMPLETED, SelectionRunStatus.CANCELLED)
        ]

        for record in records:
            selection_run_backend.repo.set_progress(record.task_id, {"phase": "solve"})
        selection_run_backend.commit()

        assert [selection_run_backend.repo.get_by_task_id(r.task_id).progress for r in records] == [None, None, None]


class TestGetForUpdate:
    def test_finds_the_record(self, selection_run_backend: ContractBackend):
        record = _make_record(selection_run_backend, selection_run_backend.make_assembly().id)

        found = selection_run_backend.repo.get_for_update(record.task_id)

        assert found is not None
        assert found.task_id == record.task_id

    def test_returns_none_for_an_unknown_task(self, selection_run_backend: ContractBackend):
        assert selection_run_backend.repo.get_for_update(uuid.uuid4()) is None
