"""ABOUTME: Integration tests for BlockingTaskRunner, the fake that runs each task in this process as it is sent
ABOUTME: Covers how a task's success and failure come back through status(), against the real database"""

import uuid
from pathlib import Path

from sortition_algorithms import CSVFileDataSource, GSheetDataSource
from sortition_algorithms.settings import Settings

from opendlp import config
from opendlp.adapters.sortition_algorithms import CSVGSheetDataSource
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.value_objects import SelectionRunStatus, SelectionTaskType
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.fakes import BlockingTaskRunner, uow_factory_over


def _settings() -> Settings:
    return Settings(
        id_column="external_id",
        check_same_address=False,
        columns_to_keep=[],
        solver_backend=config.get_solver_backend(),
    )


def _pending_record(session_factory, task_type=SelectionTaskType.SELECT_FROM_DB) -> tuple[uuid.UUID, uuid.UUID]:
    assembly_id, task_id = uuid.uuid4(), uuid.uuid4()
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        uow.assemblies.add(Assembly(assembly_id=assembly_id, title="Blocking runner", number_to_select=2))
        uow.selection_run_records.add(
            SelectionRunRecord(
                assembly_id=assembly_id,
                task_id=task_id,
                celery_task_id=str(task_id),
                task_type=task_type,
                status=SelectionRunStatus.PENDING,
            )
        )
        uow.commit()
    return assembly_id, task_id


def _csv_spreadsheet(csv_files) -> CSVGSheetDataSource:
    """A spreadsheet-shaped data source over the CSV fixtures that can be pickled, as a task's arguments must be."""
    spreadsheet = GSheetDataSource(
        feature_tab_name="Features",
        people_tab_name="People",
        auth_json_path=Path("unused.json"),
    )
    csv_data_source = CSVFileDataSource(
        features_file=csv_files["features"],
        people_file=csv_files["people"],
        selected_file=csv_files["selected"],
        remaining_file=csv_files["remaining"],
        already_selected_file=csv_files["already_selected"],
    )
    return CSVGSheetDataSource(csv_data_source=csv_data_source, gsheet_data_source=spreadsheet)


class TestBlockingTaskRunner:
    def test_the_task_runs_when_dispatched_and_reports_its_outcome(self, postgres_session_factory):
        """A selection over an assembly with no targets fails inside the task; status() says it finished."""
        runner = BlockingTaskRunner(uow_factory_over(postgres_session_factory))
        assembly_id, task_id = _pending_record(postgres_session_factory)

        dispatch = runner.run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=_settings(),
            test_selection=False,
        )
        assert runner.status(str(task_id)).state == "PENDING"
        dispatch()

        status = runner.status(str(task_id))
        assert status.successful
        success, panels, _report = status.value
        assert (success, panels) == (False, [])
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            assert uow.selection_run_records.get_by_task_id(task_id).status == SelectionRunStatus.FAILED

    def test_an_exception_in_the_task_becomes_a_failure_status(self, postgres_session_factory):
        """As on a worker, the exception does not reach the code that sent the task."""
        runner = BlockingTaskRunner(uow_factory_over(postgres_session_factory))
        missing_task_id = uuid.uuid4()

        runner.run_db_select(
            task_id=missing_task_id,
            assembly_id=uuid.uuid4(),
            number_people_wanted=2,
            settings=_settings(),
            test_selection=False,
        )()

        status = runner.status(str(missing_task_id))
        assert status.state == "FAILURE"
        assert str(missing_task_id) in status.error

    def test_task_kwargs_reach_the_task_and_the_countdown_is_ignored(self, postgres_session_factory, test_redis_client):
        """The auto-export runs at once, with the Redis client the test gave it."""
        test_redis_client.flushdb()
        runner = BlockingTaskRunner(
            uow_factory_over(postgres_session_factory),
            task_kwargs={"auto_export_respondents": {"redis_client": test_redis_client}},
        )
        assembly_id, _task_id = _pending_record(postgres_session_factory)

        runner.auto_export_respondents(assembly_id=assembly_id, countdown=30)()

        (result,) = runner.results.values()
        # No export is configured for the assembly, so the task does nothing and says so.
        assert result.successful()
        assert result.result is False

    def test_a_google_sheets_task_runs_without_the_result_backend(self, postgres_session_factory, csv_files):
        """The Google Sheets load reports its progress to the run record only, so it needs no Redis."""
        runner = BlockingTaskRunner(uow_factory_over(postgres_session_factory))
        _assembly_id, task_id = _pending_record(postgres_session_factory, SelectionTaskType.LOAD_GSHEET)

        runner.load_gsheet(
            task_id=task_id,
            data_source=_csv_spreadsheet(csv_files),
            settings=Settings(
                id_column="nationbuilder_id",
                check_same_address=False,
                columns_to_keep=[],
                solver_backend=config.get_solver_backend(),
            ),
        )()

        status = runner.status(str(task_id))
        assert status.successful, status.error
        success, features, people, _already_selected, _report = status.value
        assert success
        assert len(features) > 0
        assert people.count > 0
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            assert uow.selection_run_records.get_by_task_id(task_id).status == SelectionRunStatus.COMPLETED
