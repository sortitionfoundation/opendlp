"""ABOUTME: Integration tests for database-based Celery selection tasks
ABOUTME: Tests _internal_load_db, _internal_write_db_results, and generate_selection_csvs with a real database"""

import csv
import uuid
from io import StringIO
from unittest.mock import patch

import pytest
from sortition_algorithms.settings import Settings

from opendlp import config
from opendlp.adapters.tabular_export import CsvExportTarget
from opendlp.bootstrap import bootstrap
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
from opendlp.entrypoints.celery.tasks import (
    _internal_load_db,
    _internal_run_select,
    _internal_write_db_results,
    run_select_from_db,
)
from opendlp.service_layer import respondent_auto_export
from opendlp.service_layer.respondent_export_service import write_respondent_export
from opendlp.service_layer.sortition import (
    SelectionRunResult,
    check_db_selection_data,
    generate_selection_csvs,
    get_selection_run_status,
    start_db_select_task,
)
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.fakes import FakeRedis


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


class TestInternalLoadDb:
    def test_loads_features_and_people(self, postgres_session_factory, assembly_with_data, test_settings):
        """Test that _internal_load_db loads features and 4 eligible people (ineligible excluded)."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        success, features, loaded_people, _already_selected, _ = _internal_load_db(
            task_id=task_id,
            assembly_id=assembly_id,
            settings=test_settings,
            final_task=True,
            session_factory=postgres_session_factory,
        )

        assert success is True
        assert features is not None
        assert loaded_people is not None
        assert "Gender" in features
        assert loaded_people.count == 4

        # Verify ineligible respondent was excluded
        assert "NB005" not in set(loaded_people)

        # Verify run record was updated to COMPLETED (final_task=True)
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert record.status == SelectionRunStatus.COMPLETED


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

        with patch.object(run_select_from_db, "update_state"):
            success, _selected_panels, _ = run_select_from_db(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=2,
                settings=test_settings,
                test_selection=False,
                session_factory=postgres_session_factory,
            )

        assert success is False
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert record.status == SelectionRunStatus.FAILED
            assert "Maximum for feature Age (1) is less than number to select (2)" in record.error_message
            assert "Inconsistent numbers" not in record.error_message


class TestInternalWriteDbResults:
    def test_updates_respondent_statuses_and_stores_remaining_ids(
        self, postgres_session_factory, assembly_with_data, test_settings
    ):
        """Test that write results marks 2 respondents SELECTED and stores 2 remaining_ids."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        # Load data
        success, features, loaded_people, _already_selected, _ = _internal_load_db(
            task_id=task_id,
            assembly_id=assembly_id,
            settings=test_settings,
            final_task=False,
            session_factory=postgres_session_factory,
        )
        assert success and features is not None and loaded_people is not None

        # Run selection
        success, selected_panels, _ = _internal_run_select(
            task_id=task_id,
            features=features,
            people=loaded_people,
            settings=test_settings,
            number_people_wanted=2,
            test_selection=False,
            final_task=False,
            session_factory=postgres_session_factory,
        )
        assert success

        # Write results
        _internal_write_db_results(
            task_id=task_id,
            assembly_id=assembly_id,
            full_people=loaded_people,
            selected_panels=selected_panels,
            session_factory=postgres_session_factory,
        )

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

        with patch.object(respondent_auto_export, "_get_redis", return_value=FakeRedis()):
            _internal_write_db_results(
                task_id=task_id,
                assembly_id=assembly_id,
                full_people={"NB001": None, "NB002": None, "NB003": None, "NB004": None},  # type: ignore[arg-type]
                selected_panels=[frozenset({"NB001", "NB003"})],
                session_factory=postgres_session_factory,
            )

        assert [task.kwargs for task in task_runner.submitted_named("auto_export_respondents")] == [
            {"assembly_id": assembly_id}
        ]


class TestGenerateSelectionCsvs:
    def test_generates_csvs_with_correct_structure(self, postgres_session_factory, assembly_with_data, test_settings):
        """Test that generate_selection_csvs produces valid CSVs after a selection run."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        # Run full pipeline
        success, features, loaded_people, _already_selected, _ = _internal_load_db(
            task_id=task_id,
            assembly_id=assembly_id,
            settings=test_settings,
            final_task=False,
            session_factory=postgres_session_factory,
        )
        assert success and features is not None and loaded_people is not None

        success, selected_panels, _ = _internal_run_select(
            task_id=task_id,
            features=features,
            people=loaded_people,
            settings=test_settings,
            number_people_wanted=2,
            test_selection=False,
            final_task=False,
            session_factory=postgres_session_factory,
        )
        assert success

        _internal_write_db_results(
            task_id=task_id,
            assembly_id=assembly_id,
            full_people=loaded_people,
            selected_panels=selected_panels,
            session_factory=postgres_session_factory,
        )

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
        with patch.object(run_select_from_db, "update_state"):
            success, _selected_panels, _ = run_select_from_db(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=2,
                settings=test_settings,
                test_selection=False,
                session_factory=postgres_session_factory,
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

        success, features, loaded_people, _already_selected, _ = _internal_load_db(
            task_id=task_id,
            assembly_id=assembly_id,
            settings=test_settings,
            final_task=False,
            session_factory=postgres_session_factory,
        )
        assert success and features is not None and loaded_people is not None

        success, selected_panels, _ = _internal_run_select(
            task_id=task_id,
            features=features,
            people=loaded_people,
            settings=test_settings,
            number_people_wanted=2,
            test_selection=False,
            final_task=False,
            session_factory=postgres_session_factory,
        )
        assert success

        _internal_write_db_results(
            task_id=task_id,
            assembly_id=assembly_id,
            full_people=loaded_people,
            selected_panels=selected_panels,
            session_factory=postgres_session_factory,
        )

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

        with patch.object(run_select_from_db, "update_state"):
            success, _selected_panels, _ = run_select_from_db(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=2,
                settings=test_settings,
                test_selection=False,
                session_factory=postgres_session_factory,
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


class TestRunSelectFromDb:
    def test_run_select_from_db_end_to_end(self, postgres_session_factory, assembly_with_data, test_settings):
        """Test that run_select_from_db orchestrates load, select, and write correctly."""
        assembly_id = assembly_with_data
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        with patch.object(run_select_from_db, "update_state"):
            success, selected_panels, _ = run_select_from_db(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=2,
                settings=test_settings,
                test_selection=False,
                session_factory=postgres_session_factory,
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
    """run_select_from_db with a targets snapshot fills the places withdrawn people left."""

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

        with patch.object(run_select_from_db, "update_state"):
            success, panels, _ = run_select_from_db(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=1,
                settings=settings,
                test_selection=False,
                session_factory=postgres_session_factory,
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
        with patch.object(run_select_from_db, "update_state"):
            success, panels, report = run_select_from_db(
                task_id=task_id,
                assembly_id=assembly_id,
                number_people_wanted=2,
                settings=settings,
                test_selection=False,
                session_factory=postgres_session_factory,
                targets_snapshot=snapshot,
            )

        assert success is True, report.as_text()
        assert set(panels[0]) == {"M3", "F4"}

    def test_load_with_a_snapshot_returns_the_people_holding_a_place(
        self, postgres_session_factory, assembly_after_withdrawal, test_settings
    ):
        assembly_id = assembly_after_withdrawal
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        success, _features, _pool, already_selected, _ = _internal_load_db(
            task_id=task_id,
            assembly_id=assembly_id,
            settings=test_settings,
            final_task=False,
            session_factory=postgres_session_factory,
            targets_snapshot=self._replacement_snapshot(),
        )

        assert success is True
        assert already_selected is not None
        assert set(already_selected) == {"M1", "F1", "M2"}
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert any("3 people already hold a place" in msg for msg in record.log_messages)

    def test_load_without_a_snapshot_passes_nobody_as_already_selected(
        self, postgres_session_factory, assembly_after_withdrawal, test_settings
    ):
        """An initial or test selection does not feed held people to the algorithm."""
        assembly_id = assembly_after_withdrawal
        task_id = _make_run_record(assembly_id, postgres_session_factory)

        success, _features, pool, already_selected, _ = _internal_load_db(
            task_id=task_id,
            assembly_id=assembly_id,
            settings=test_settings,
            final_task=False,
            session_factory=postgres_session_factory,
        )

        assert success is True
        assert already_selected is None
        assert pool is not None
        assert set(pool) == {"M3", "M4", "F3", "F4"}
        with bootstrap(session_factory=postgres_session_factory) as uow:
            record = uow.selection_run_records.get_by_task_id(task_id)
            assert record is not None
            assert not any("already hold a place" in msg for msg in record.log_messages)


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
            task_id = start_db_select_task(uow, admin_id, assembly_with_data, task_runner=blocking_task_runner)

        assert [task.name for task in blocking_task_runner.submitted] == ["run_select_from_db"]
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
        assert sorted(selected) == sorted(panel)
