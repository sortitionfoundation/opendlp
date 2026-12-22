"""ABOUTME: Integration tests for database selections: the selection_run steps, run_db_select and the CSV downloads
ABOUTME: Loads, selects and records against a real database, as the Celery task does"""

import csv
import uuid
from io import StringIO
from unittest.mock import patch

import pytest
from sortition_algorithms import RunReport
from sortition_algorithms.progress import NullProgressReporter
from sortition_algorithms.settings import Settings

from opendlp import config
from opendlp.adapters.sql_repository import SqlAlchemySelectionRunRecordRepository
from opendlp.adapters.tabular_export import CsvExportTarget
from opendlp.bootstrap import bootstrap
from opendlp.domain.activity_log import Actor
from opendlp.domain.address_check import AddressCheckCalc
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.assembly_export_gsheet import AssemblyExportGSheet
from opendlp.domain.respondents import Respondent
from opendlp.domain.selection_settings import SelectionSettings
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import (
    GlobalRole,
    GSheetExportKind,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.entrypoints.celery.tasks import run_db_select
from opendlp.service_layer import respondent_auto_export, selection_run
from opendlp.service_layer.respondent_export_service import write_respondent_export
from opendlp.service_layer.sortition import (
    SelectionRunResult,
    check_db_selection_data,
    generate_selection_csvs,
    get_selection_run_status,
    start_db_select_task,
)
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.fakes import FakeRedis, RecordingRunLog, uow_factory_over


@pytest.fixture
def test_settings():
    return Settings(
        id_column="external_id",
        check_same_address=False,
        columns_to_keep=[],
        solver_backend=config.get_solver_backend(),
    )


@pytest.fixture
def assembly_with_data(postgres_session_factory):
    """Create assembly with Gender category and respondents.

    Returns assembly_id. Data:
    - Gender: Male(min=1, max=1) and Female(min=1, max=1)
    - 4 eligible respondents: NB001/NB002 (Male), NB003/NB004 (Female)
    - 1 ineligible respondent: NB005 (Male, eligible=False)
    """
    assembly_id = uuid.uuid4()

    with bootstrap(session_factory=postgres_session_factory) as uow:
        assembly = Assembly(assembly_id=assembly_id, title="DB Selection Test", number_to_select=2)
        uow.assemblies.add(assembly)

        cat = TargetCategory(assembly_id=assembly_id, name="Gender")
        cat.add_value(TargetValue(value="Male", min=1, max=1))
        cat.add_value(TargetValue(value="Female", min=1, max=1))
        uow.target_categories.add(cat)

        for ext_id, gender in [("NB001", "Male"), ("NB002", "Male"), ("NB003", "Female"), ("NB004", "Female")]:
            uow.respondents.add(
                Respondent(
                    assembly_id=assembly_id,
                    external_id=ext_id,
                    attributes={"Gender": gender},
                    eligible=True,
                    can_attend=True,
                    selection_status=RespondentStatus.POOL,
                )
            )

        # Ineligible respondent — should be excluded from selection
        uow.respondents.add(
            Respondent(
                assembly_id=assembly_id,
                external_id="NB005",
                attributes={"Gender": "Male"},
                eligible=False,
                can_attend=True,
                selection_status=RespondentStatus.POOL,
            )
        )

        uow.commit()

    return assembly_id


def _make_run_record(assembly_id: uuid.UUID, postgres_session_factory) -> uuid.UUID:
    """Create a SelectionRunRecord in the DB and return its task_id."""
    task_id = uuid.uuid4()
    with bootstrap(session_factory=postgres_session_factory) as uow:
        user = User(
            email=f"selection-runner-{uuid.uuid4().hex[:6]}@example.com",
            global_role=GlobalRole.ADMIN,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(user)
        uow.commit()
        user_id = user.id
    with bootstrap(session_factory=postgres_session_factory) as uow:
        record = SelectionRunRecord(
            assembly_id=assembly_id,
            task_id=task_id,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            status=SelectionRunStatus.PENDING,
            log_messages=["Task submitted for database selection"],
            user_id=user_id,
        )
        uow.selection_run_records.add(record)
        uow.commit()
    return task_id


def _load(
    session_factory, assembly_id: uuid.UUID, settings: Settings, run_log: RecordingRunLog | None = None, **kwargs
) -> selection_run.LoadedData:
    kwargs.setdefault("address_check", False)
    with bootstrap(session_factory=session_factory) as uow:
        loaded = selection_run.load_db_selection_data(
            uow, assembly_id, settings, RunReport(), run_log=run_log or RecordingRunLog(), **kwargs
        )
    assert isinstance(loaded, selection_run.LoadedData), loaded
    return loaded


def _select_and_record(session_factory, assembly_id: uuid.UUID, task_id: uuid.UUID, settings: Settings) -> bool:
    """Load, select two and record the result, as run_db_select does after its claim."""
    loaded = _load(session_factory, assembly_id, settings)
    report = RunReport()
    panels = selection_run.run_selection(
        loaded,
        settings,
        report,
        number_people_wanted=2,
        test_selection=False,
        run_log=RecordingRunLog(),
        progress=NullProgressReporter(),
    )
    assert not isinstance(panels, selection_run.RunFailure), panels
    with bootstrap(session_factory=session_factory) as uow:
        return selection_run.record_db_selection(uow, task_id, assembly_id, loaded.people, panels, report)


class TestLoadDbSelectionData:
    def test_loads_features_and_people(self, postgres_session_factory, assembly_with_data, test_settings):
        """The targets and the 4 eligible people load; the ineligible one is left out."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)
        run_log = RecordingRunLog()

        loaded = _load(postgres_session_factory, assembly_id, test_settings, run_log)

        assert "Gender" in loaded.features
        assert loaded.people.count == 4
        assert "NB005" not in set(loaded.people)
        assert run_log.messages[-1] == "Database load completed successfully."
        # Loading only reads: the run's record is the task's to write
        with bootstrap(session_factory=postgres_session_factory) as uow:
            assert uow.selection_run_records.get_by_task_id(task_id).status == SelectionRunStatus.PENDING


class TestTargetsCheckedAgainstNumberToSelect:
    """A selection checks the targets against its number to select as they load."""

    def test_conflicting_targets_are_reported_against_number_to_select(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        assembly_id = assembly_with_data
        # Gender's minimums add up to 2 and Age's maximums to 1, so they conflict
        with bootstrap(session_factory=postgres_session_factory) as uow:
            cat = TargetCategory(assembly_id=assembly_id, name="Age")
            cat.add_value(TargetValue(value="Young", min=0, max=0))
            cat.add_value(TargetValue(value="Old", min=0, max=1))
            uow.target_categories.add(cat)
            uow.commit()
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        success, _selected_panels, _ = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=test_settings,
            test_selection=False,
            uow_factory=uow_factory_over(postgres_session_factory),
        )

        assert success is False
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert record.status == SelectionRunStatus.FAILED
            assert "Maximum for feature Age (1) is less than number to select (2)" in record.error_message
            assert "Inconsistent numbers" not in record.error_message


class TestRecordDbSelection:
    def test_updates_respondent_statuses_and_stores_remaining_ids(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """Recording the result marks 2 respondents SELECTED and stores 2 remaining_ids."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        assert _select_and_record(postgres_session_factory, assembly_id, task_id, test_settings) is True

        # Verify respondent statuses
        with bootstrap(session_factory=postgres_session_factory) as uow:
            all_respondents = uow.respondents.get_by_assembly_id(assembly_id)
            selected = [r for r in all_respondents if r.selection_status == RespondentStatus.SELECTED]
            pool = [r for r in all_respondents if r.selection_status == RespondentStatus.POOL]
            assert len(selected) == 2
            assert len(pool) == 3  # 2 remaining eligible + 1 ineligible

        # Verify run record has remaining_ids
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert record.status == SelectionRunStatus.COMPLETED
            assert record.remaining_ids is not None
            assert len(record.remaining_ids) == 2

    def test_writing_results_requests_an_auto_export(self, postgres_session_factory, assembly_with_data, task_runner):
        """Marking respondents selected is a change the auto-export must pick up."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)
        with bootstrap(session_factory=postgres_session_factory) as uow:
            uow.assembly_export_gsheets.add(
                AssemblyExportGSheet(
                    assembly_id=assembly_id,
                    export_kind=GSheetExportKind.RESPONDENTS,
                    url="https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit",
                    auto_export=True,
                )
            )
            uow.commit()

        with (
            patch.object(respondent_auto_export, "_get_redis", return_value=FakeRedis()),
            bootstrap(session_factory=postgres_session_factory) as uow,
        ):
            selection_run.record_db_selection(
                uow,
                task_id,
                assembly_id,
                {"NB001": None, "NB002": None, "NB003": None, "NB004": None},  # type: ignore[arg-type]
                [frozenset({"NB001", "NB003"})],
                RunReport(),
            )

        assert [task.kwargs for task in task_runner.submitted_named("auto_export_respondents")] == [
            {"assembly_id": assembly_id}
        ]

    def test_a_run_stopped_while_the_algorithm_ran_marks_nobody(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """A cancel or timeout that lands first wins: the people are not selected for a run shown as stopped."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)
        with bootstrap(session_factory=postgres_session_factory) as uow:
            uow.selection_run_records.get_for_update(task_id).status = SelectionRunStatus.CANCELLED
            uow.commit()

        assert _select_and_record(postgres_session_factory, assembly_id, task_id, test_settings) is False

        with bootstrap(session_factory=postgres_session_factory) as uow:
            statuses = {r.selection_status for r in uow.respondents.get_by_assembly_id(assembly_id)}
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert statuses == {RespondentStatus.POOL}
            assert record.status == SelectionRunStatus.CANCELLED
            assert record.selected_ids is None
            assert "its result was not saved" in record.log_messages[-1]

    def test_the_respondents_and_the_record_commit_together(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """If completing the record fails, the respondents are not left marked as selected."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        with (
            patch.object(SqlAlchemySelectionRunRecordRepository, "append_log", side_effect=RuntimeError("lost")),
            pytest.raises(RuntimeError),
        ):
            _select_and_record(postgres_session_factory, assembly_id, task_id, test_settings)

        with bootstrap(session_factory=postgres_session_factory) as uow:
            statuses = {r.selection_status for r in uow.respondents.get_by_assembly_id(assembly_id)}
            assert statuses == {RespondentStatus.POOL}
            assert uow.selection_run_records.get_by_task_id(task_id).status == SelectionRunStatus.PENDING


class TestGenerateSelectionCsvs:
    def test_generates_csvs_with_correct_structure(self, postgres_session_factory, assembly_with_data, test_settings):
        """Test that generate_selection_csvs produces valid CSVs after a selection run."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        assert _select_and_record(postgres_session_factory, assembly_id, task_id, test_settings) is True

        # Now generate CSVs
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            selected_csv, remaining_csv = generate_selection_csvs(uow, assembly_id, task_id)

        # Check selected CSV structure
        selected_lines = [line for line in selected_csv.strip().split("\n") if line]
        assert len(selected_lines) == 3  # header + 2 selected people
        assert "external_id" in selected_lines[0]
        assert "Gender" in selected_lines[0]

        # Check remaining CSV structure
        remaining_lines = [line for line in remaining_csv.strip().split("\n") if line]
        assert len(remaining_lines) == 3  # header + 2 remaining people
        assert "external_id" in remaining_lines[0]
        assert "Gender" in remaining_lines[0]

        # Verify all 4 eligible respondents appear across both CSVs
        all_ids = set()
        for line in selected_lines[1:] + remaining_lines[1:]:
            all_ids.add(line.split(",")[0])
        assert all_ids == {"NB001", "NB002", "NB003", "NB004"}

    def test_csvs_carry_the_columns_of_the_respondents_export(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """Whatever the selection settings hold, a download has the columns the export has."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)
        success, _selected_panels, _ = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=test_settings,
            test_selection=False,
            uow_factory=uow_factory_over(postgres_session_factory),
        )
        assert success is True

        export = CsvExportTarget()
        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            selected_csv, remaining_csv = generate_selection_csvs(uow, assembly_id, task_id)
            write_respondent_export(uow, assembly_id, status_filter=None, target=export)

        export_header = export.getvalue().split("\n")[0]
        assert "selection_status" in export_header
        assert selected_csv.split("\n")[0].strip() == export_header
        assert remaining_csv.split("\n")[0].strip() == export_header
        selected_rows = list(csv.DictReader(StringIO(selected_csv.lstrip("\ufeff"))))
        assert {row["selection_status"] for row in selected_rows} == {RespondentStatus.SELECTED.value}

    def test_includes_deleted_respondents_with_blanked_values(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """A respondent selected then deleted still appears in the historical CSV
        with their external_id and their status, and nothing else about them."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        assert _select_and_record(postgres_session_factory, assembly_id, task_id, test_settings) is True

        # Delete one of the selected respondents after the fact
        with bootstrap(session_factory=postgres_session_factory) as uow:
            all_resp = uow.respondents.get_by_assembly_id(assembly_id)
            selected = [r for r in all_resp if r.selection_status == RespondentStatus.SELECTED]
            victim = selected[0]
            victim_ext_id = victim.external_id
            victim.delete_personal_data(author_id=uuid.uuid4(), comment="gdpr")
            uow.commit()

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            selected_csv, _remaining_csv = generate_selection_csvs(uow, assembly_id, task_id)

        selected_lines = [line for line in selected_csv.strip().split("\n") if line]
        # Row count unchanged: header + 2 selected
        assert len(selected_lines) == 3
        # The deleted respondent's external_id is still present
        selected_ids = {line.split(",")[0] for line in selected_lines[1:]}
        assert victim_ext_id in selected_ids
        # The row for the deleted respondent says so, and holds none of their answers
        rows = list(csv.DictReader(StringIO(selected_csv.lstrip("\ufeff"))))
        deleted_row = next(row for row in rows if row["external_id"] == victim_ext_id)
        assert deleted_row["selection_status"] == RespondentStatus.DELETED.value
        assert deleted_row["Gender"] == ""


class TestStoredIdColumnIgnored:
    """SelectionSettings.id_column may hold a Google Sheet column name.

    It is shared between the gsheet and CSV data sources, a team default or a
    removed gsheet config can leave a sheet column name behind, and the CSV
    settings form has no field to correct it. The database data source keys
    people by DB_ID_COLUMN whatever the uploaded CSV called its id column, so
    nothing on this path may read the stored value.
    """

    def test_check_db_selection_data_succeeds(self, postgres_session_factory, assembly_with_data):
        assembly_id = assembly_with_data

        with bootstrap(session_factory=postgres_session_factory) as uow:
            user = User(
                email=f"id-col-{uuid.uuid4().hex[:6]}@example.com",
                global_role=GlobalRole.ADMIN,
                password_hash="hash",  # pragma: allowlist secret
            )
            uow.users.add(user)
            assembly = uow.assemblies.get(assembly_id)
            assembly.selection_settings = SelectionSettings(
                assembly_id=assembly_id,
                id_column="nationbuilder_id",
                check_same_address=False,
            )
            uow.commit()
            user_id = user.id

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            result = check_db_selection_data(uow=uow, user_id=user_id, assembly_id=assembly_id)

        assert result.errors == []
        assert result.success is True
        assert result.num_people == 4

    def test_generate_selection_csvs_ignores_recorded_id_column(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """Records written before the id column was pinned still download."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        success, _selected_panels, _ = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=test_settings,
            test_selection=False,
            uow_factory=uow_factory_over(postgres_session_factory),
        )
        assert success is True

        # Simulate a run recorded before the fix, when the stored gsheet column
        # name was snapshotted into the record.
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            record.settings_used = {**record.settings_used, "id_column": "nationbuilder_id"}
            uow.commit()

        with SqlAlchemyUnitOfWork(postgres_session_factory) as uow:
            selected_csv, remaining_csv = generate_selection_csvs(uow, assembly_id, task_id)

        for content in (selected_csv, remaining_csv):
            lines = [line for line in content.strip().split("\n") if line]
            assert len(lines) == 3  # header + 2 people
            assert "external_id" in lines[0]
            assert "nationbuilder_id" not in lines[0]


class TestRunDbSelect:
    def test_run_db_select_end_to_end(self, postgres_session_factory, assembly_with_data, test_settings):
        """Test that run_db_select orchestrates load, select, and write correctly."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        success, selected_panels, _ = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=test_settings,
            test_selection=False,
            uow_factory=uow_factory_over(postgres_session_factory),
        )

        assert success is True
        assert len(selected_panels) == 1
        assert len(selected_panels[0]) == 2

        # Verify respondent statuses updated
        with bootstrap(session_factory=postgres_session_factory) as uow:
            all_resp = uow.respondents.get_by_assembly_id(assembly_id)
            selected = [r for r in all_resp if r.selection_status == RespondentStatus.SELECTED]
            assert len(selected) == 2

        # Verify remaining_ids stored on run record
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert record.status == SelectionRunStatus.COMPLETED
            assert record.remaining_ids is not None
            assert len(record.remaining_ids) == 2


class TestRunReplacementFromDb:
    """run_db_select with a targets snapshot fills the places withdrawn people left."""

    @pytest.fixture
    def assembly_after_withdrawal(self, postgres_session_factory):
        """Gender Male [2,2] / Female [2,2], number_to_select 4.

        M1, F1 are SELECTED; M2 is CONFIRMED; F2 WITHDRAWN; the pool holds
        M3, M4 (M4 shares M1's address), F3, F4 (F4 shares F2's address).
        """
        assembly_id = uuid.uuid4()
        with bootstrap(session_factory=postgres_session_factory) as uow:
            uow.assemblies.add(Assembly(assembly_id=assembly_id, title="Replacement Test", number_to_select=4))
            cat = TargetCategory(assembly_id=assembly_id, name="Gender")
            cat.add_value(TargetValue(value="Male", min=2, max=2))
            cat.add_value(TargetValue(value="Female", min=2, max=2))
            uow.target_categories.add(cat)
            rows = [
                ("M1", "Male", RespondentStatus.SELECTED, "1 High St"),
                ("F1", "Female", RespondentStatus.SELECTED, "2 High St"),
                ("M2", "Male", RespondentStatus.CONFIRMED, "3 High St"),
                ("F2", "Female", RespondentStatus.WITHDRAWN, "4 High St"),
                ("M3", "Male", RespondentStatus.POOL, "5 High St"),
                ("M4", "Male", RespondentStatus.POOL, "1 High St"),
                ("F3", "Female", RespondentStatus.POOL, "6 High St"),
                ("F4", "Female", RespondentStatus.POOL, "4 High St"),
            ]
            for ext_id, gender, status, address in rows:
                uow.respondents.add(
                    Respondent(
                        assembly_id=assembly_id,
                        external_id=ext_id,
                        attributes={"Gender": gender, "address": address},
                        selection_status=status,
                    )
                )
            uow.commit()
        return assembly_id

    def _replacement_snapshot(self):
        return [
            {
                "name": "Gender",
                "values": [
                    {"value": "Male", "min": 0, "max": 0},
                    {"value": "Female", "min": 1, "max": 1},
                ],
            }
        ]

    def test_fills_withdrawn_place_and_leaves_panel_alone(self, postgres_session_factory, assembly_after_withdrawal):
        assembly_id = assembly_after_withdrawal
        task_id = _make_run_record(assembly_id, postgres_session_factory)
        settings = Settings(
            id_column="external_id",
            check_same_address=False,
            columns_to_keep=[],
            solver_backend=config.get_solver_backend(),
        )

        success, panels, _ = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=1,
            settings=settings,
            test_selection=False,
            uow_factory=uow_factory_over(postgres_session_factory),
            targets_snapshot=self._replacement_snapshot(),
        )

        assert success is True
        assert len(panels[0]) == 1
        (new_id,) = panels[0]
        assert new_id in {"F3", "F4"}

        with bootstrap(session_factory=postgres_session_factory) as uow:
            by_id = {r.external_id: r for r in uow.respondents.get_by_assembly_id(assembly_id)}
            assert by_id["M1"].selection_status == RespondentStatus.SELECTED
            assert by_id["M2"].selection_status == RespondentStatus.CONFIRMED
            assert by_id["F2"].selection_status == RespondentStatus.WITHDRAWN
            assert by_id[new_id].selection_status == RespondentStatus.SELECTED
            assert by_id[new_id].selection_run_id == task_id
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert record.status == SelectionRunStatus.COMPLETED
            assert set(record.remaining_ids or []) == {"M3", "M4", "F3", "F4"} - {new_id}

    def test_household_rule_skips_selected_household_but_not_withdrawn_one(
        self, postgres_session_factory, assembly_after_withdrawal
    ):
        """M4 shares M1's (selected) address; F4 shares F2's (withdrawn) address.

        With F3 made ineligible, F4 is the only Female left, so the run can only
        succeed if a withdrawn person's household is eligible again - and it must
        never pick M4, whose housemate still holds a place.
        """
        assembly_id = assembly_after_withdrawal
        with bootstrap(session_factory=postgres_session_factory) as uow:
            f3 = next(r for r in uow.respondents.get_by_assembly_id(assembly_id) if r.external_id == "F3")
            f3.eligible = False
            uow.commit()
        settings = Settings(
            id_column="external_id",
            check_same_address=True,
            check_same_address_columns=["address"],
            columns_to_keep=[],
            solver_backend=config.get_solver_backend(),
        )
        snapshot = [
            {
                "name": "Gender",
                "values": [
                    {"value": "Male", "min": 1, "max": 1},
                    {"value": "Female", "min": 1, "max": 1},
                ],
            }
        ]
        task_id = _make_run_record(assembly_id, postgres_session_factory)
        success, panels, report = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=settings,
            test_selection=False,
            uow_factory=uow_factory_over(postgres_session_factory),
            targets_snapshot=snapshot,
        )

        assert success is True, report.as_text()
        assert set(panels[0]) == {"M3", "F4"}

    def test_load_with_a_snapshot_returns_the_people_holding_a_place(
        self, postgres_session_factory, assembly_after_withdrawal, test_settings
    ):
        assembly_id = assembly_after_withdrawal
        run_log = RecordingRunLog()

        loaded = _load(
            postgres_session_factory,
            assembly_id,
            test_settings,
            run_log,
            targets_snapshot=self._replacement_snapshot(),
        )

        assert loaded.already_selected is not None
        assert set(loaded.already_selected) == {"M1", "F1", "M2"}
        assert "3 people already hold a place." in run_log.messages

    def test_load_without_a_snapshot_passes_nobody_as_already_selected(
        self, postgres_session_factory, assembly_after_withdrawal, test_settings
    ):
        """An initial or test selection does not feed held people to the algorithm."""
        assembly_id = assembly_after_withdrawal
        run_log = RecordingRunLog()

        loaded = _load(postgres_session_factory, assembly_id, test_settings, run_log)

        assert loaded.already_selected is None
        assert set(loaded.people) == {"M3", "M4", "F3", "F4"}
        assert not any("already hold a place" in msg for msg in run_log.messages)


class TestStartedSelectionRunsThroughTheTaskRunner:
    """Service to task to result, in one process, with the BlockingTaskRunner standing in for the worker."""

    def test_a_started_selection_runs_and_its_result_is_read_back(
        self, postgres_session_factory, assembly_with_data, blocking_task_runner
    ):
        with bootstrap(session_factory=postgres_session_factory) as uow:
            admin = User(email="runner@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
            uow.users.add(admin)
            uow.commit()
            admin_id = admin.id

        with bootstrap(session_factory=postgres_session_factory) as uow:
            uow.act_as(Actor.user(admin_id))
            task_id = start_db_select_task(uow, admin_id, assembly_with_data, task_runner=blocking_task_runner)

        assert [task.name for task in blocking_task_runner.submitted] == ["run_db_select"]
        with bootstrap(session_factory=postgres_session_factory) as uow:
            result = get_selection_run_status(uow, task_id, task_runner=blocking_task_runner)
            assert isinstance(result, SelectionRunResult)
            assert result.success is True, result.run_report
            assert result.run_record is not None
            assert result.run_record.status == SelectionRunStatus.COMPLETED
            (panel,) = result.selected_ids
            assert len(panel) == 2
            selected = [
                r.external_id
                for r in uow.respondents.get_by_assembly_id(assembly_with_data)
                if r.selection_status == RespondentStatus.SELECTED
            ]
            activity = [
                (entry.activity_type, entry.subject_id, entry.actor_user_id)
                for entry in uow.activity_log.list_for_assembly(assembly_with_data, include_personal_data=False)
            ]
        assert sorted(selected) == sorted(panel)
        # The worker's part is put down to whoever started the run
        assert activity == [("selection.completed", task_id, admin_id), ("selection.started", task_id, admin_id)]


class TestTheAddressCheckGate:
    """A selection whose run record says the address check applies picks only from addresses that are OK."""

    @staticmethod
    def _mark_ok(session_factory, assembly_id: uuid.UUID, *external_ids: str) -> None:
        with bootstrap(session_factory=session_factory) as uow:
            for external_id in external_ids:
                respondent = uow.respondents.get_by_external_id(assembly_id, external_id)
                respondent.address_check_calc = AddressCheckCalc.OK
            uow.commit()

    @staticmethod
    def _record_address_check(session_factory, task_id: uuid.UUID, applied: bool) -> None:
        with bootstrap(session_factory=session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            record.settings_used = {"address_check": {"applied": applied, "ok": 2, "waiting": 2, "bad": 0}}
            uow.commit()

    def _run(self, session_factory, assembly_id, test_settings, *, applied: bool):
        task_id = _make_run_record(assembly_id, session_factory)
        self._record_address_check(session_factory, task_id, applied)
        success, panels, _report = run_db_select(
            task_id=task_id,
            assembly_id=assembly_id,
            number_people_wanted=2,
            settings=test_settings,
            test_selection=False,
            uow_factory=uow_factory_over(session_factory),
        )
        return task_id, success, panels

    def test_the_pool_is_only_the_ok_addresses(self, postgres_session_factory, assembly_with_data, test_settings):
        self._mark_ok(postgres_session_factory, assembly_with_data, "NB001", "NB003")

        gated = _load(postgres_session_factory, assembly_with_data, test_settings, address_check=True)
        ungated = _load(postgres_session_factory, assembly_with_data, test_settings, address_check=False)

        assert (gated.people.count, ungated.people.count) == (2, 4)

    def test_a_run_that_applies_the_check_selects_only_ok_addresses(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        self._mark_ok(postgres_session_factory, assembly_with_data, "NB001", "NB003")

        _task_id, success, panels = self._run(postgres_session_factory, assembly_with_data, test_settings, applied=True)

        assert success is True
        assert set(panels[0]) == {"NB001", "NB003"}

    def test_a_run_that_leaves_the_check_out_selects_from_everyone(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """Nobody here has an OK address, so a selection can only succeed if the check was left out."""
        _task_id, success, panels = self._run(
            postgres_session_factory, assembly_with_data, test_settings, applied=False
        )

        assert success is True
        assert len(panels[0]) == 2

    def test_a_run_with_nobody_ok_fails_and_says_why(self, postgres_session_factory, assembly_with_data, test_settings):
        task_id, success, _panels = self._run(postgres_session_factory, assembly_with_data, test_settings, applied=True)

        assert success is False
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record.status == SelectionRunStatus.FAILED
            assert "only respondents whose address check is OK are eligible" in record.error_message
