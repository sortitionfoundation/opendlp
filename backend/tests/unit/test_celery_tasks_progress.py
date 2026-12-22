"""ABOUTME: Unit tests for progress reporter wiring in the Celery tasks and the selection_run steps they call.
ABOUTME: Asserts each task builds a DatabaseProgressReporter, every step is given it, and the gsheet steps report."""

import uuid
from unittest.mock import MagicMock, patch

import pytest
from sortition_algorithms import settings
from sortition_algorithms.utils import RunReport

from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.value_objects import SelectionRunStatus, SelectionTaskType
from opendlp.entrypoints.celery import tasks
from opendlp.service_layer import selection_run
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.fakes import RecordingRunLog, uow_factory_over

pytestmark = pytest.mark.requires_db


class RecordingReporter:
    def __init__(self) -> None:
        self.events: list[tuple[str, tuple, dict]] = []

    def start_phase(self, name: str, total: int | None = None, *, message: str | None = None) -> None:
        self.events.append(("start_phase", (name,), {"total": total, "message": message}))

    def update(self, current: int, *, message: str | None = None) -> None:
        self.events.append(("update", (current,), {"message": message}))

    def end_phase(self) -> None:
        self.events.append(("end_phase", (), {}))


def _empty_settings() -> settings.Settings:
    return settings.Settings(
        id_column="id",
        check_same_address=False,
        columns_to_keep=["id"],
    )


class TestLoadGsheetEmitsReadPhase:
    def test_load_gsheet_emits_read_gsheet_phase(self):
        reporter = RecordingReporter()

        select_data = MagicMock(name="SelectionData")
        select_data.data_source = MagicMock(spec=tasks.adapters.GSheetDataSource)
        select_data.data_source.feature_tab_name = "Features"
        select_data.data_source.people_tab_name = "People"
        select_data.data_source.already_selected_tab_name = ""

        features = MagicMock(name="features")
        features.__len__.return_value = 0
        features.values.return_value = []
        people_loaded = MagicMock(name="people")
        people_loaded.count = 0
        already_selected = MagicMock(name="already_selected")
        already_selected.count = 0

        select_data.load_features.return_value = (features, RunReport())
        select_data.load_people.return_value = (people_loaded, RunReport())
        select_data.load_already_selected.return_value = (already_selected, RunReport())

        with (
            patch.object(selection_run, "minimum_selection", return_value=0),
            patch.object(selection_run, "maximum_selection", return_value=0),
        ):
            loaded = selection_run.load_gsheet_selection_data(
                select_data,
                _empty_settings(),
                RunReport(),
                run_log=RecordingRunLog(),
                progress=reporter,
                service_account_email="selection@example.iam.gserviceaccount.com",
            )

        assert isinstance(loaded, selection_run.LoadedData)
        read_phase_events = [e for e in reporter.events if e[0] == "start_phase" and e[1][0] == "read_gsheet"]
        assert read_phase_events, f"expected a read_gsheet start_phase, got: {reporter.events}"
        assert read_phase_events[0][2]["total"] is None


class TestWriteGsheetSelectionEmitsWritePhase:
    def test_write_selected_emits_write_gsheet_phase(self):
        reporter = RecordingReporter()

        select_data = MagicMock(name="SelectionData")
        select_data.output_selected_remaining.return_value = ([], RunReport())
        loaded = selection_run.LoadedData(
            features=MagicMock(name="features"), people=MagicMock(name="people"), already_selected=None
        )

        with patch.object(selection_run, "selected_remaining_tables", return_value=([["header"]], [["header"]], None)):
            written = selection_run.write_gsheet_selection(
                select_data,
                loaded,
                [frozenset({"id1"})],
                _empty_settings(),
                RunReport(),
                run_log=RecordingRunLog(),
                progress=reporter,
            )

        assert written == "Successfully written 0 selected and 0 remaining to spreadsheet."
        write_phase_events = [e for e in reporter.events if e[0] == "start_phase" and e[1][0] == "write_gsheet"]
        assert write_phase_events, f"expected a write_gsheet start_phase, got: {reporter.events}"
        assert write_phase_events[0][2]["total"] is None


class TestCeleryTasksInstantiateReporter:
    """Verify each Celery task builds a DatabaseProgressReporter and threads it through."""

    def _seed(self, session_factory, task_type):
        task_id = uuid.uuid4()
        assembly_id = uuid.uuid4()
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            uow.assemblies.add(Assembly(assembly_id=assembly_id, title="Test Assembly"))
            uow.selection_run_records.add(
                SelectionRunRecord(
                    assembly_id=assembly_id,
                    task_id=task_id,
                    task_type=task_type,
                    status=SelectionRunStatus.PENDING,
                )
            )
            uow.commit()
        return task_id, assembly_id

    def test_run_gsheet_select_instantiates_reporter_and_forwards_it(self, postgres_session_factory):
        task_id, _assembly_id = self._seed(postgres_session_factory, SelectionTaskType.SELECT_GSHEET)
        data_source = MagicMock(name="data_source")

        with (
            patch.object(tasks, "DatabaseProgressReporter") as mock_reporter_cls,
            patch.object(selection_run, "load_gsheet_selection_data") as mock_load,
            patch.object(selection_run, "run_selection") as mock_select,
            patch.object(selection_run, "write_gsheet_selection") as mock_write,
        ):
            mock_reporter_cls.return_value = MagicMock(name="reporter_instance")
            mock_load.return_value = selection_run.LoadedData(
                features=MagicMock(), people=MagicMock(), already_selected=MagicMock()
            )
            mock_select.return_value = [frozenset({"id1"})]
            mock_write.return_value = "Written"

            tasks.run_gsheet_select(
                task_id=task_id,
                data_source=data_source,
                number_people_wanted=1,
                settings=_empty_settings(),
                uow_factory=uow_factory_over(postgres_session_factory),
            )

        mock_reporter_cls.assert_called_once()
        reporter_instance = mock_reporter_cls.return_value
        assert mock_load.call_args.kwargs["progress"] is reporter_instance
        assert mock_select.call_args.kwargs["progress"] is reporter_instance
        assert mock_write.call_args.kwargs["progress"] is reporter_instance

    def test_run_db_select_instantiates_reporter_and_forwards_it(self, postgres_session_factory):
        task_id, assembly_id = self._seed(postgres_session_factory, SelectionTaskType.SELECT_FROM_DB)

        with (
            patch.object(tasks, "DatabaseProgressReporter") as mock_reporter_cls,
            patch.object(selection_run, "load_db_selection_data") as mock_load,
            patch.object(selection_run, "run_selection") as mock_select,
            patch.object(selection_run, "record_db_selection") as mock_record,
        ):
            mock_reporter_cls.return_value = MagicMock(name="reporter_instance")
            mock_load.return_value = selection_run.LoadedData(
                features=MagicMock(), people=MagicMock(), already_selected=None
            )
            mock_select.return_value = [frozenset({"id1"})]
            mock_record.return_value = True

            tasks.run_db_select(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=1,
                settings=_empty_settings(),
                uow_factory=uow_factory_over(postgres_session_factory),
            )

        mock_reporter_cls.assert_called_once()
        reporter_instance = mock_reporter_cls.return_value
        assert mock_select.call_args.kwargs["progress"] is reporter_instance

    def test_load_gsheet_instantiates_reporter_and_forwards_it(self, postgres_session_factory):
        task_id, _assembly_id = self._seed(postgres_session_factory, SelectionTaskType.LOAD_GSHEET)
        data_source = MagicMock(name="data_source")

        with (
            patch.object(tasks, "DatabaseProgressReporter") as mock_reporter_cls,
            patch.object(selection_run, "load_gsheet_selection_data") as mock_load,
        ):
            mock_reporter_cls.return_value = MagicMock(name="reporter_instance")
            mock_load.return_value = selection_run.LoadedData(
                features=MagicMock(), people=MagicMock(), already_selected=MagicMock()
            )

            tasks.load_gsheet(
                task_id=task_id,
                data_source=data_source,
                settings=_empty_settings(),
                uow_factory=uow_factory_over(postgres_session_factory),
            )

        mock_reporter_cls.assert_called_once()
        reporter_instance = mock_reporter_cls.return_value
        assert mock_load.call_args.kwargs["progress"] is reporter_instance
