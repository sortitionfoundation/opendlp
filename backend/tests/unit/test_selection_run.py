"""ABOUTME: Unit tests for the selection_run service: claiming a run, the algorithm step and recording an outcome
ABOUTME: Uses FakeUnitOfWork and RecordingRunLog, so needs no database or worker"""

import uuid
from unittest.mock import MagicMock, patch

import pytest
from sortition_algorithms import RunReport
from sortition_algorithms.errors import SelectionError
from sortition_algorithms.settings import Settings

from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import RespondentStatus, SelectionRunStatus, SelectionTaskType
from opendlp.service_layer import selection_run
from opendlp.service_layer.selection_run import LoadedData, RunFailure
from tests.fakes import FakeUnitOfWork, RecordingRunLog


class RecordingReporter:
    def __init__(self) -> None:
        self.events: list[str] = []

    def start_phase(self, name: str, total: int | None = None, *, message: str | None = None) -> None:
        self.events.append(name)

    def update(self, current: int, *, message: str | None = None) -> None:
        pass

    def end_phase(self) -> None:
        pass


def _record(
    uow: FakeUnitOfWork,
    status: SelectionRunStatus = SelectionRunStatus.PENDING,
    task_type: SelectionTaskType = SelectionTaskType.SELECT_FROM_DB,
    assembly_id: uuid.UUID | None = None,
) -> SelectionRunRecord:
    record = SelectionRunRecord(
        assembly_id=assembly_id or uuid.uuid4(),
        task_id=uuid.uuid4(),
        task_type=task_type,
        status=status,
        user_id=uuid.uuid4(),
    )
    uow.selection_run_records.add(record)
    return record


def _loaded() -> LoadedData:
    features = MagicMock(name="FeatureCollection")
    features.__len__.return_value = 2
    people = MagicMock(name="People")
    people.count = 10
    return LoadedData(features=features, people=people, already_selected=None)


def _settings() -> Settings:
    return Settings(id_column="id", check_same_address=False, columns_to_keep=["id"])


def _run(stratification_result=None, side_effect=None, test_selection=False):
    run_log, reporter, report = RecordingRunLog(), RecordingReporter(), RunReport()
    with patch.object(selection_run, "run_stratification") as run_stratification:
        run_stratification.return_value = stratification_result
        run_stratification.side_effect = side_effect
        outcome = selection_run.run_selection(
            _loaded(),
            _settings(),
            report,
            number_people_wanted=2,
            test_selection=test_selection,
            run_log=run_log,
            progress=reporter,
        )
    return outcome, run_log, report, run_stratification, reporter


class TestRunSelection:
    def test_returns_the_panels_and_passes_the_reporter_to_the_algorithm(self):
        outcome, run_log, _report, run_stratification, reporter = _run((True, [frozenset({"a", "b"})], RunReport()))

        assert outcome == [frozenset({"a", "b"})]
        assert run_stratification.call_args.kwargs["progress_reporter"] is reporter
        assert run_log.messages[-1] == "Selection completed successfully. Selected 1 panel(s)."

    def test_a_test_selection_says_so_in_the_log(self):
        _outcome, run_log, *_ = _run((True, [frozenset({"a"})], RunReport()), test_selection=True)

        assert all("TEST only" in message for message in run_log.messages)

    def test_no_panel_found_is_a_failure_with_the_translated_error(self):
        algorithm_report = RunReport()
        algorithm_report.add_error(SelectionError("No panel meets the targets"))

        outcome, _run_log, report, *_ = _run((False, [], algorithm_report))

        assert isinstance(outcome, RunFailure)
        assert outcome.log_message == "Selection algorithm failed to find suitable panels"
        assert outcome.error_message
        assert report.last_error() is algorithm_report.last_error()

    def test_an_exception_in_the_algorithm_is_a_failure(self):
        outcome, _run_log, report, *_ = _run(side_effect=RuntimeError("solver crashed"))

        assert outcome == RunFailure(
            log_message="Selection task failed: solver crashed", error_message="Selection task failed: solver crashed"
        )
        assert "solver crashed" in report.as_text()


class TestClaimAssemblyForWriting:
    def test_a_pending_run_becomes_running(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow)

            assert selection_run.claim_assembly_for_writing(uow, record.task_id, RunReport()) is True

        assert record.status == SelectionRunStatus.RUNNING

    @pytest.mark.parametrize("status", [SelectionRunStatus.CANCELLED, SelectionRunStatus.FAILED])
    def test_a_run_that_has_left_pending_is_refused_and_left_alone(self, status):
        report = RunReport()
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=status)

            assert selection_run.claim_assembly_for_writing(uow, record.task_id, report) is False

        assert record.status == status
        assert "cancelled or failed before it started" in report.as_text()

    def test_a_run_blocked_by_another_writing_run_fails(self):
        with FakeUnitOfWork() as uow:
            holder = _record(uow, status=SelectionRunStatus.RUNNING)
            record = _record(uow, assembly_id=holder.assembly_id)

            assert selection_run.claim_assembly_for_writing(uow, record.task_id, RunReport()) is False

        assert record.status == SelectionRunStatus.FAILED
        assert record.log_messages == [record.error_message]
        assert "Another task was already writing" in record.error_message


class TestStartUnclaimedRun:
    def test_a_pending_run_becomes_running(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, task_type=SelectionTaskType.LOAD_GSHEET)

            assert selection_run.start_unclaimed_run(uow, record.task_id, RunReport()) is True

        assert record.status == SelectionRunStatus.RUNNING

    def test_a_cancelled_run_is_refused(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.CANCELLED, task_type=SelectionTaskType.LOAD_GSHEET)

            assert selection_run.start_unclaimed_run(uow, record.task_id, RunReport()) is False

        assert record.status == SelectionRunStatus.CANCELLED


class TestRecordDbSelection:
    def _pool(self, uow: FakeUnitOfWork, assembly_id: uuid.UUID) -> dict[str, None]:
        for external_id in ("r1", "r2", "r3"):
            uow.respondents.add(
                Respondent(assembly_id=assembly_id, external_id=external_id, selection_status=RespondentStatus.POOL)
            )
        return {"r1": None, "r2": None, "r3": None}

    def test_marks_the_people_and_completes_the_run(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.RUNNING)
            pool = self._pool(uow, record.assembly_id)

            saved = selection_run.record_db_selection(
                uow,
                record.task_id,
                record.assembly_id,
                pool,
                [frozenset({"r1", "r3"})],
                RunReport(),  # type: ignore[arg-type]
            )

            statuses = {
                r.external_id: r.selection_status for r in uow.respondents.get_by_assembly_id(record.assembly_id)
            }

        assert saved is True
        assert statuses == {
            "r1": RespondentStatus.SELECTED,
            "r2": RespondentStatus.POOL,
            "r3": RespondentStatus.SELECTED,
        }
        assert record.status == SelectionRunStatus.COMPLETED
        assert record.remaining_ids == ["r2"]
        assert sorted(record.selected_ids[0]) == ["r1", "r3"]
        assert record.log_messages[-1] == "Successfully selected 2 people. 1 remain in pool."
        assert [type(event).__name__ for event in uow.events] == ["RespondentsChanged", "SelectionCompleted"]

    def test_a_finished_run_marks_nobody(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.FAILED)
            pool = self._pool(uow, record.assembly_id)

            saved = selection_run.record_db_selection(
                uow,
                record.task_id,
                record.assembly_id,
                pool,
                [frozenset({"r1"})],
                RunReport(),  # type: ignore[arg-type]
            )

            statuses = {r.selection_status for r in uow.respondents.get_by_assembly_id(record.assembly_id)}

        assert saved is False
        assert statuses == {RespondentStatus.POOL}
        assert record.status == SelectionRunStatus.FAILED
        assert record.selected_ids is None


class TestFailRun:
    def test_a_running_run_fails_with_the_message(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.RUNNING)

            selection_run.fail_run(uow, record.task_id, RunFailure("Bad targets", "<p>Bad targets</p>"), RunReport())

        assert record.status == SelectionRunStatus.FAILED
        assert record.error_message == "<p>Bad targets</p>"
        assert record.log_messages == ["Bad targets"]
        assert record.completed_at is not None

    def test_a_cancelled_run_keeps_its_status_and_gains_the_log_line(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.CANCELLED)

            selection_run.fail_run(uow, record.task_id, RunFailure("Bad targets", "<p>Bad targets</p>"), RunReport())

        assert record.status == SelectionRunStatus.CANCELLED
        assert record.error_message == ""
        assert record.log_messages == ["Bad targets"]


class TestCompleteRun:
    def test_a_running_run_completes_with_its_report_and_log_line(self):
        report = RunReport()
        report.add_line("All loaded")
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.RUNNING)
            record.progress = {"phase": "solve"}

            completed = selection_run.complete_run(uow, record.task_id, report, log_message="Done")

        assert completed is True
        assert record.status == SelectionRunStatus.COMPLETED
        assert record.progress is None
        assert record.log_messages == ["Done"]
        assert "All loaded" in record.run_report.as_text()

    def test_a_failed_run_is_left_failed(self):
        with FakeUnitOfWork() as uow:
            record = _record(uow, status=SelectionRunStatus.FAILED)

            completed = selection_run.complete_run(uow, record.task_id, RunReport(), log_message="Done")

        assert completed is False
        assert record.status == SelectionRunStatus.FAILED
        assert record.log_messages == ["Done"]


class TestManageGsheetOldTabs:
    def _manage(self, data_source, dry_run=True):
        run_log = RecordingRunLog()
        outcome = selection_run.manage_gsheet_old_tabs(
            data_source,
            RunReport(),
            dry_run=dry_run,
            run_log=run_log,
            service_account_email="selection@example.iam.gserviceaccount.com",
        )
        return outcome, run_log

    def test_a_listing_returns_the_tabs_without_asking_to_write(self):
        data_source = MagicMock(name="data_source")
        data_source.delete_old_output_tabs.return_value = ["Selected 1", "Remaining 1"]

        outcome, run_log = self._manage(data_source)

        assert outcome == (["Selected 1", "Remaining 1"], "Found 2 old output tab(s) that can be deleted")
        data_source.require_writable.assert_not_called()
        assert run_log.messages == ["Starting task to listing old output tabs"]

    def test_a_delete_first_checks_the_spreadsheet_can_be_written(self):
        data_source = MagicMock(name="data_source")
        data_source.delete_old_output_tabs.return_value = []

        outcome, _run_log = self._manage(data_source, dry_run=False)

        assert outcome == ([], "No old output tabs found")
        data_source.require_writable.assert_called_once()

    def test_a_permission_error_says_who_to_share_with(self):
        data_source = MagicMock(name="data_source")
        data_source.delete_old_output_tabs.side_effect = PermissionError()

        outcome, _run_log = self._manage(data_source)

        assert isinstance(outcome, RunFailure)
        assert "selection@example.iam.gserviceaccount.com" in outcome.error_message
