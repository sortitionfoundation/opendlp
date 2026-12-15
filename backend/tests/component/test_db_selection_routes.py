# ABOUTME: Component tests for the backoffice DB selection blueprint over a FakeUnitOfWork
# ABOUTME: Drives the real DB selection routes + services (auth, render, validation, modal fragments, downloads, reset, history)

import re
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from opendlp.adapters import database
from opendlp.domain.assembly import SelectionRunRecord
from opendlp.domain.value_objects import AssemblyRole, RespondentStatus, SelectionRunStatus, SelectionTaskType
from opendlp.service_layer import respondent_service, target_csv_import
from opendlp.service_layer.assembly_service import create_assembly, update_csv_config, update_selection_settings
from opendlp.service_layer.exceptions import InvalidSelection, NotFoundError
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeUnitOfWork


@pytest.fixture(autouse=True)
def _mapped_domain_objects():
    """Settings/CSV-config writes call SQLAlchemy flag_modified, which needs mapped classes."""
    database.start_mappers()


@pytest.fixture
def assembly_with_csv_config(fake_store, admin_user):
    """Assembly configured for CSV selection with settings confirmed and data uploaded."""
    with FakeUnitOfWork(store=fake_store) as uow:
        assembly = create_assembly(
            uow=uow,
            title="CSV Selection Assembly",
            created_by_user_id=admin_user.id,
            question="What should we select?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
            number_to_select=10,
        )
        assembly_id = assembly.id

    with FakeUnitOfWork(store=fake_store) as uow:
        update_selection_settings(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly_id,
            check_same_address=False,
        )

    with FakeUnitOfWork(store=fake_store) as uow:
        update_csv_config(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly_id,
            settings_confirmed=True,
        )

    targets_csv = "feature,value,min,max\nGender,Male,4,6\nGender,Female,4,6\nAge,18-30,3,5\nAge,31-50,3,5\nAge,51+,2,4"
    with FakeUnitOfWork(store=fake_store) as uow:
        target_csv_import.import_targets_from_csv(uow, admin_user.id, assembly_id, targets_csv)

    respondents_csv = """external_id,Gender,Age
1,Male,18-30
2,Female,31-50
3,Male,51+
4,Female,18-30
5,Male,31-50
6,Female,51+
7,Male,18-30
8,Female,31-50
9,Male,51+
10,Female,18-30
"""
    with FakeUnitOfWork(store=fake_store) as uow:
        respondent_service.import_respondents_from_csv(uow, admin_user.id, assembly_id, respondents_csv)

    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.assemblies.get(assembly_id).create_detached_copy()


@pytest.fixture
def assembly_with_csv_config_unconfirmed(fake_store, admin_user):
    """Assembly with CSV config and data but settings NOT confirmed."""
    with FakeUnitOfWork(store=fake_store) as uow:
        assembly = create_assembly(
            uow=uow,
            title="CSV Selection Assembly Unconfirmed",
            created_by_user_id=admin_user.id,
            question="What should we select?",
            first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
            number_to_select=10,
        )
        assembly_id = assembly.id

    with FakeUnitOfWork(store=fake_store) as uow:
        update_selection_settings(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly_id,
            check_same_address=False,
        )

    with FakeUnitOfWork(store=fake_store) as uow:
        update_csv_config(
            uow=uow,
            user_id=admin_user.id,
            assembly_id=assembly_id,
            settings_confirmed=False,
        )

    targets_csv = "feature,value,min,max\nGender,Male,4,6\nGender,Female,4,6"
    with FakeUnitOfWork(store=fake_store) as uow:
        target_csv_import.import_targets_from_csv(uow, admin_user.id, assembly_id, targets_csv)

    respondents_csv = "external_id,Gender\n1,Male\n2,Female"
    with FakeUnitOfWork(store=fake_store) as uow:
        respondent_service.import_respondents_from_csv(uow, admin_user.id, assembly_id, respondents_csv)

    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.assemblies.get(assembly_id).create_detached_copy()


def _set_address_check(fake_store, user_id, assembly_id, columns: list[str]) -> None:
    """Switch the check for respondents with the same address on, comparing ``columns``."""
    with FakeUnitOfWork(store=fake_store) as uow:
        update_selection_settings(
            uow=uow, user_id=user_id, assembly_id=assembly_id, check_same_address=True, check_same_address_cols=columns
        )


def _add_run_record(fake_store, **kwargs):
    """Seed a SelectionRunRecord into the shared store."""
    with FakeUnitOfWork(store=fake_store) as uow:
        record = SelectionRunRecord(**kwargs)
        uow.selection_run_records.add(record)
        uow.commit()
        return record


def _step(html: str, step_id: str) -> str:
    """The markup of one step on the selection page, from its row to the next step or the end of the list."""
    start = html.index(f'id="{step_id}"')
    end = html.find('class="selection-step"', start + 1)
    return html[start : end if end != -1 else html.index("</ol>", start)]


def _held_count(html: str) -> int:
    """The 'Selected or confirmed' number in the status panel."""
    panel = html[html.index("Selected or confirmed:") :]
    return int(
        panel[panel.index('<span class="text-heading-sm">') + len('<span class="text-heading-sm">') :].split("<")[0]
    )


def _set_statuses(fake_store, assembly_id, statuses: list[RespondentStatus]) -> None:
    """Give the first respondents the statuses listed, in order."""
    with FakeUnitOfWork(store=fake_store) as uow:
        respondents = sorted(uow.respondents.get_by_assembly_id(assembly_id), key=lambda r: r.external_id)
        for respondent, status in zip(respondents, statuses, strict=False):
            respondent.selection_status = status
        uow.commit()


class TestCsvSelectionRun:
    """Tests for pre-dispatch validation on the CSV selection run endpoint."""

    def test_settings_nobody_has_reviewed_run_on_the_defaults(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed, task_runner
    ):
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/run")

        assert response.status_code == 302
        assert "current_selection=" in response.location
        assert [task.name for task in task_runner.submitted] == ["run_db_select"]

    def test_an_address_check_with_no_columns_stops_the_run_and_says_what_to_fix(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed, admin_user, fake_store, task_runner
    ):
        assembly = assembly_with_csv_config_unconfirmed
        _set_address_check(fake_store, admin_user.id, assembly.id, [])

        response = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/run", follow_redirects=True)

        assert response.status_code == 200
        assert "but no address attributes are chosen" in response.data.decode()
        assert task_runner.submitted == []

    def test_address_columns_the_respondents_lack_stop_the_run_and_are_named(
        self, logged_in_admin, assembly_with_csv_config, admin_user, fake_store, task_runner
    ):
        assembly = assembly_with_csv_config
        _set_address_check(fake_store, admin_user.id, assembly.id, ["Gender", "Postcode"])

        response = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/run", follow_redirects=True)

        assert "uses attributes the respondents do not have: Postcode." in response.data.decode()
        assert task_runner.submitted == []

    def test_start_csv_selection_requires_auth(self, client, assembly_with_csv_config):
        """Run endpoint requires authentication."""
        assembly = assembly_with_csv_config
        response = client.post(f"/backoffice/project/{assembly.id}/selection/db/run")

        assert response.status_code == 302
        assert "login" in response.location


class TestCsvSelectionRunThatCannotBeSent:
    def test_the_organiser_is_told_and_the_run_is_failed_so_they_can_retry(
        self, logged_in_admin, assembly_with_csv_config, fake_store, task_runner
    ):
        """A broker failure fails the run straight away rather than leaving it pending for an hour."""
        assembly = assembly_with_csv_config
        task_runner.fail_dispatch = ConnectionError("broker down")

        response = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/run")

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{assembly.id}/selection")
        html = logged_in_admin.get(response.location).data.decode()
        assert "The task could not be started. Please try again." in html
        assert task_runner.submitted == []
        with FakeUnitOfWork(store=fake_store) as uow:
            (record,) = uow.selection_run_records.get_by_assembly_id(assembly.id)
            assert record.status == SelectionRunStatus.FAILED

        retry = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/run")

        assert "current_selection=" in retry.location
        assert [task.name for task in task_runner.submitted] == ["run_db_select"]


class TestCsvSelectionProgressModal:
    """Tests for the CSV selection progress modal endpoint."""

    def test_progress_modal_returns_html_for_running_task(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """Progress modal endpoint returns HTML for running tasks."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            log_messages=["Processing data..."],
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 200
        assert b"db-selection-progress-modal" in response.data
        assert b"hx-get" in response.data

    def test_progress_modal_no_htmx_when_completed(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """Completed tasks don't include HTMX polling (stops polling)."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            log_messages=["Done"],
            completed_at=datetime.now(UTC),
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 200
        assert b"hx-get" not in response.data

    def test_progress_modal_lists_the_selected_respondents(
        self, logged_in_admin, admin_user, assembly_with_csv_config, fake_store
    ):
        """A completed run shows the people it selected, deleted ones included, each with a view link."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            selected_ids=[["3", "1"]],
            remaining_ids=["2"],
            log_messages=["Successfully selected 2 people. 8 remain in pool."],
            completed_at=datetime.now(UTC),
        )
        with FakeUnitOfWork(store=fake_store) as uow:
            by_ext = {r.external_id: r for r in uow.respondents.get_by_assembly_id(assembly.id)}
            respondent_service.delete_respondent(uow, admin_user.id, assembly.id, by_ext["3"].id, "test")
            uow.commit()
            ids = {ext: by_ext[ext].id for ext in ("1", "2", "3")}

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 200
        html = response.data.decode()
        assert "Task completed successfully. Successfully selected 2 people. 8 remain in pool." in html
        selected = html[html.index("<span>Selected this round</span>") :]
        assert f"/respondents/{ids['3']}" in selected
        assert f"/respondents/{ids['1']}" in selected
        assert f"/respondents/{ids['2']}" not in selected
        assert selected.index(f"/respondents/{ids['1']}") < selected.index(f"/respondents/{ids['3']}")
        assert "Name deleted" in selected
        assert "Download selected" in selected

    def test_progress_modal_shows_the_targets_the_run_used(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """A run that recorded its targets lists them in a Targets section."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            selected_ids=[["1"]],
            remaining_ids=["2"],
            targets_used=[
                {
                    "name": "Gender",
                    "sort_order": 0,
                    "comment": "",
                    "source_url": "",
                    "values": [{"value": "Woman", "min": 11, "max": 13}, {"value": "Man", "min": 10, "max": 12}],
                }
            ],
            completed_at=datetime.now(UTC),
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 200
        html = response.data.decode()
        targets = html[
            html.index("<span>Targets used this round</span>") : html.index("<span>Selected this round</span>")
        ]
        assert "Gender" in targets
        assert "Woman" in targets
        assert "Man" in targets

    def test_progress_modal_returns_404_when_not_found(self, logged_in_admin, assembly_with_csv_config):
        """Progress modal returns 404 for non-existent task."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 404

    def test_progress_modal_returns_404_for_wrong_assembly(
        self, logged_in_admin, assembly_with_csv_config, existing_assembly, fake_store
    ):
        """Progress modal returns 404 when task belongs to a different assembly."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=existing_assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 404


class TestSelectionModalForSomeoneWhoMayNotSeeRespondents:
    """A finished run lists who it selected only to whoever may see respondents, and offers only the downloads allowed."""

    def _completed_run(self, fake_store, assembly_id):
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly_id,
            task_id=run_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            selected_ids=[["3", "1"]],
            remaining_ids=["2"],
            log_messages=["Successfully selected 2 people. 8 remain in pool."],
            completed_at=datetime.now(UTC),
        )
        return run_id

    def _member(self, fake_store, user, assembly_id, role):
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, user.id, assembly_id, role)

    def test_progress_modal_names_nobody_to_read_only_without_personal_data(
        self, logged_in_user, regular_user, assembly_with_csv_config, fake_store
    ):
        assembly = assembly_with_csv_config
        run_id = self._completed_run(fake_store, assembly.id)
        self._member(fake_store, regular_user, assembly.id, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

        response = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert response.status_code == 200
        html = response.data.decode()
        assert "Successfully selected 2 people." in html
        assert "Selected this round" not in html
        assert "/respondents/" not in html
        assert "Download selected" not in html
        assert "Download summary report" not in html

    def test_selection_page_names_nobody_to_read_only_without_personal_data(
        self, logged_in_user, regular_user, assembly_with_csv_config, fake_store
    ):
        assembly = assembly_with_csv_config
        run_id = self._completed_run(fake_store, assembly.id)
        self._member(fake_store, regular_user, assembly.id, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

        response = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection?current_selection={run_id}")

        assert response.status_code == 200
        html = response.data.decode()
        assert "Selected this round" not in html
        assert f"/backoffice/project/{assembly.id}/respondents/" not in html

    def test_selection_page_offers_no_selection_to_someone_who_cannot_run_one(
        self, logged_in_user, regular_user, assembly_with_csv_config, fake_store
    ):
        assembly = assembly_with_csv_config
        self._member(fake_store, regular_user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)

        response = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        html = response.data.decode()
        assert "Initial Selection" in html
        assert "Run Selection" not in html
        assert "Run Test Selection" not in html
        assert "Reset Selected People" not in html
        assert "replacement_modal=open" not in html

    def test_caller_sees_who_was_selected_but_is_offered_no_download(
        self, logged_in_user, regular_user, assembly_with_csv_config, fake_store
    ):
        assembly = assembly_with_csv_config
        run_id = self._completed_run(fake_store, assembly.id)
        self._member(fake_store, regular_user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)

        response = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        html = response.data.decode()
        assert "Selected this round" in html
        assert "Download selected" not in html
        assert "Download summary report" not in html


class TestCsvSelectionCancel:
    """Tests for authentication on the CSV selection cancel endpoint."""

    def test_cancel_csv_selection_requires_auth(self, client, assembly_with_csv_config):
        """Cancel endpoint requires authentication."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        response = client.post(f"/backoffice/project/{assembly.id}/selection/db/{run_id}/cancel")

        assert response.status_code == 302
        assert "login" in response.location


class TestCsvSelectionDownload:
    """Tests for the CSV selection download error branches and auth."""

    @patch("opendlp.entrypoints.blueprints.db_selection.generate_selection_csvs")
    def test_download_handles_not_found_error(self, mock_generate, logged_in_admin, assembly_with_csv_config):
        """NotFoundError redirects with error message."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        mock_generate.side_effect = NotFoundError("Run not found")

        response = logged_in_admin.get(
            f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/selected",
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"not found" in response.data.lower()

    @patch("opendlp.entrypoints.blueprints.db_selection.generate_selection_csvs")
    def test_download_handles_invalid_selection_error(self, mock_generate, logged_in_admin, assembly_with_csv_config):
        """InvalidSelection error redirects with error message."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        mock_generate.side_effect = InvalidSelection("Selection not completed")

        response = logged_in_admin.get(
            f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/selected",
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"Selection not completed" in response.data

    def test_download_requires_auth(self, client, assembly_with_csv_config):
        """Download endpoints require authentication."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()

        response = client.get(f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/selected")
        assert response.status_code == 302
        assert "login" in response.location

        response = client.get(f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/remaining")
        assert response.status_code == 302
        assert "login" in response.location


class TestSelectionReportDownload:
    """Tests for the selection summary report download error branches and auth."""

    def test_download_report_when_targets_empty_redirects(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """A completed run with no target snapshot redirects with an error."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            selected_ids=[["1"]],
            remaining_ids=["2"],
            targets_used=[],
            completed_at=datetime.now(UTC),
        )

        response = logged_in_admin.get(
            f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/report",
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"no target snapshot" in response.data.lower()

    def test_download_report_unknown_run_redirects(self, logged_in_admin, assembly_with_csv_config):
        """An unknown run redirects with a not-found error."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()

        response = logged_in_admin.get(
            f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/report",
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"not found" in response.data.lower()

    def test_download_report_requires_auth(self, client, assembly_with_csv_config):
        """Report download requires authentication."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()

        response = client.get(f"/backoffice/project/{assembly.id}/selection/db/{run_id}/download/report")
        assert response.status_code == 302
        assert "login" in response.location


class TestCsvSelectionPageIntegration:
    """Tests for CSV selection page integration with the main selection template."""

    def test_selection_page_shows_csv_ui_when_csv_configured(self, logged_in_admin, assembly_with_csv_config):
        """Selection page shows CSV selection UI when CSV is configured."""
        assembly = assembly_with_csv_config

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert b"Initial Selection" in response.data
        assert b"Run Test Selection" in response.data
        assert b"Run Selection" in response.data
        assert b"Check Spreadsheet" not in response.data
        # The database check runs implicitly; there is no button for it
        assert b"Check Data" not in response.data

    def test_selection_page_shows_view_running_button_when_db_task_running(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """When a SELECT_FROM_DB task is running, the Initial Selection card shows
        'View Running Selection' instead of the check/test/run buttons."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert b"View Running Selection" in response.data
        assert f"current_selection={run_id}".encode() in response.data
        assert f"/backoffice/project/{assembly.id}/selection/db/start".encode() not in response.data

    def test_selection_page_shows_csv_progress_modal_when_running(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """Selection page with current_selection shows the CSV progress modal."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            log_messages=["Running..."],
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection?current_selection={run_id}")

        assert response.status_code == 200
        assert b"db-selection-progress-modal" in response.data

    def test_selection_page_lists_the_selected_respondents_for_a_completed_run(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """Opening a completed run from the page, not the poll, still lists who it selected."""
        assembly = assembly_with_csv_config
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=run_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            selected_ids=[["3", "1"]],
            remaining_ids=["2"],
            log_messages=["Successfully selected 2 people. 8 remain in pool."],
            completed_at=datetime.now(UTC),
        )
        with FakeUnitOfWork(store=fake_store) as uow:
            ids = {r.external_id: r.id for r in uow.respondents.get_by_assembly_id(assembly.id)}

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection?current_selection={run_id}")

        assert response.status_code == 200
        html = response.data.decode()
        selected = html[html.index("<span>Selected this round</span>") :]
        assert f"/respondents/{ids['1']}" in selected
        assert f"/respondents/{ids['3']}" in selected
        assert f"/respondents/{ids['2']}" not in selected
        assert "None of the people this run selected" not in selected


class TestSelectionHistoryNaming:
    """The history table names runs by their place in the story and hides older eras by default."""

    def _seed_two_eras(self, fake_store, assembly_id):
        """An initial selection with one replacement round, a reset, then a fresh initial selection and round."""
        base = datetime.now(UTC) - timedelta(hours=10)
        plan = [
            (SelectionTaskType.SELECT_FROM_DB, SelectionRunStatus.COMPLETED),
            (SelectionTaskType.SELECT_REPLACEMENT_FROM_DB, SelectionRunStatus.COMPLETED),
            (SelectionTaskType.SELECT_REPLACEMENT_FROM_DB, SelectionRunStatus.FAILED),
            (SelectionTaskType.RESET_TO_POOL, SelectionRunStatus.COMPLETED),
            (SelectionTaskType.SELECT_FROM_DB, SelectionRunStatus.COMPLETED),
            (SelectionTaskType.SELECT_REPLACEMENT_FROM_DB, SelectionRunStatus.COMPLETED),
        ]
        records = []
        for hours, (task_type, status) in enumerate(plan):
            records.append(
                _add_run_record(
                    fake_store,
                    assembly_id=assembly_id,
                    task_id=uuid.uuid4(),
                    status=status,
                    task_type=task_type,
                    selected_ids=[["1"]] if status == SelectionRunStatus.COMPLETED else None,
                    created_at=base + timedelta(hours=hours),
                    completed_at=base + timedelta(hours=hours, minutes=5),
                )
            )
        return records

    def test_default_view_shows_only_the_current_era(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """Runs before the latest completed initial selection are hidden behind a link that counts them."""
        assembly = assembly_with_csv_config
        records = self._seed_two_eras(fake_store, assembly.id)

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        html = response.data.decode()
        history = html[html.index('id="selection-history"') :]
        assert "<th" in history and "Selection</th>" in history
        assert "Task Type" not in history
        assert "Initial selection" in history
        assert "Replacement selection (round 1)" in history
        assert "(previous)" not in history
        assert "Reset all to pool" not in history
        assert "4 older runs are hidden" in history
        assert "Show all runs" in history
        assert f"current_selection={records[5].task_id}" in history
        assert f"current_selection={records[0].task_id}" not in history

    def test_show_all_names_older_eras_as_previous(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """Asking for the whole history lists every run, suffixed by era, and the reset row has no View link."""
        assembly = assembly_with_csv_config
        records = self._seed_two_eras(fake_store, assembly.id)

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection?history=all")

        assert response.status_code == 200
        html = response.data.decode()
        history = html[html.index('id="selection-history"') :]
        assert "Initial selection (previous)" in history
        assert "Replacement selection (round 1, previous)" in history
        assert "Replacement selection (failed)" in history
        assert "Reset all to pool" in history
        assert "Showing every run." in history
        assert "Show only the current selection" in history
        assert f"current_selection={records[3].task_id}" not in history
        assert f"current_selection={records[0].task_id}" in history

    def test_no_toggle_when_nothing_is_hidden(self, logged_in_admin, assembly_with_csv_config, fake_store):
        assembly = assembly_with_csv_config
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            completed_at=datetime.now(UTC),
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert b"Show all runs" not in response.data
        assert b"Show only the current selection" not in response.data

    def test_modal_task_line_uses_the_history_name(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """The modal opened from a history row agrees with the row, on the page and in the polled fragment."""
        assembly = assembly_with_csv_config
        records = self._seed_two_eras(fake_store, assembly.id)
        run_id = records[1].task_id

        page = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection?current_selection={run_id}")
        fragment = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection/db/modal-progress/{run_id}")

        assert page.status_code == 200
        assert fragment.status_code == 200
        assert b"Replacement selection (round 1, previous)" in page.data
        assert b"Replacement selection (round 1, previous)" in fragment.data
        assert b"Select replacements from database" not in fragment.data


class TestCsvSelectionReset:
    """Tests for the CSV selection reset endpoint, asserting FakeStore state."""

    def test_reset_csv_selection_success(self, logged_in_admin, assembly_with_csv_config, fake_store, admin_user):
        """Resetting moves all selected respondents back to POOL status."""
        assembly = assembly_with_csv_config

        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = uow.respondents.get_by_assembly_id(assembly.id)
            for respondent in respondents:
                respondent.selection_status = RespondentStatus.SELECTED
            uow.commit()

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/selection/db/reset",
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"Reset 10 respondents" in response.data
        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = uow.respondents.get_by_assembly_id(assembly.id)
            assert len(respondents) == 10
            assert all(r.selection_status == RespondentStatus.POOL for r in respondents)

    def test_reset_csv_selection_appears_in_the_history(
        self, logged_in_admin, assembly_with_csv_config, fake_store, admin_user
    ):
        """Resetting writes a completed history row that the selection page lists."""
        assembly = assembly_with_csv_config

        logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/reset", follow_redirects=True)

        with FakeUnitOfWork(store=fake_store) as uow:
            records = list(uow.selection_run_records.get_by_assembly_id(assembly.id))
        assert len(records) == 1
        assert records[0].task_type == SelectionTaskType.RESET_TO_POOL
        assert records[0].user_id == admin_user.id

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")
        assert response.status_code == 200
        assert b"Reset all to pool" in response.data

    @patch("opendlp.entrypoints.blueprints.db_selection.reset_selection_status")
    def test_reset_csv_selection_handles_not_found(self, mock_reset, logged_in_admin, assembly_with_csv_config):
        """A NotFoundError from the reset service redirects with a not-found error."""
        assembly = assembly_with_csv_config
        mock_reset.side_effect = NotFoundError("Assembly not found")

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/selection/db/reset",
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"not found" in response.data.lower()

    def test_reset_csv_selection_requires_auth(self, client, assembly_with_csv_config):
        """Reset endpoint requires authentication."""
        assembly = assembly_with_csv_config
        response = client.post(f"/backoffice/project/{assembly.id}/selection/db/reset")

        assert response.status_code == 302
        assert "login" in response.location


class TestCsvSelectionSelectedCount:
    """Tests for CSV selection page showing selected count and reset button."""

    def test_selection_page_shows_selected_count_when_respondents_selected(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """Selection page shows selected count when respondents have been selected."""
        assembly = assembly_with_csv_config

        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = uow.respondents.get_by_assembly_id(assembly.id)
            for respondent in respondents[:5]:
                respondent.selection_status = RespondentStatus.SELECTED
            uow.commit()

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert _held_count(response.data.decode()) == 5
        assert b"Reset Selected People" in response.data
        assert b"Run Selection" not in response.data

    def test_selected_count_excludes_withdrawn_and_includes_confirmed(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """The selected count is those holding a place now, so withdrawals drop off and confirmations stay."""
        assembly = assembly_with_csv_config

        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = uow.respondents.get_by_assembly_id(assembly.id)
            for respondent in respondents[:3]:
                respondent.selection_status = RespondentStatus.SELECTED
            respondents[3].selection_status = RespondentStatus.CONFIRMED
            respondents[4].selection_status = RespondentStatus.WITHDRAWN
            uow.commit()

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert _held_count(response.data.decode()) == 4
        assert b"Reset Selected People" in response.data

    def test_selection_page_shows_normal_ui_when_no_selection(self, logged_in_admin, assembly_with_csv_config):
        """Selection page shows normal UI when no selection has been run."""
        assembly = assembly_with_csv_config

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert b"Reset Selected People" not in response.data
        assert b"Run Selection" in response.data
        assert b"Run Test Selection" in response.data


class TestSelectionSteps:
    """The two numbered steps show only the actions that apply to the held count."""

    def test_nobody_held_offers_a_run_and_no_replacements(self, logged_in_admin, assembly_with_csv_config):
        assembly = assembly_with_csv_config

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert "Run Selection" in initial
        assert "Run Test Selection" in initial
        assert "Reset Selected People" not in initial
        assert _held_count(html) == 0
        replacement = _step(html, "replacement-selection-step")
        assert "Select replacements" in replacement
        assert 'disabled aria-disabled="true"' in replacement
        assert "Run the initial selection first." in replacement
        assert 'aria-describedby="replacement-step-hint"' in replacement

    def test_partly_filled_offers_reset_and_replacements(self, logged_in_admin, assembly_with_csv_config, fake_store):
        assembly = assembly_with_csv_config
        _set_statuses(fake_store, assembly.id, [RespondentStatus.SELECTED] * 6 + [RespondentStatus.CONFIRMED] * 2)

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert "Reset Selected People" in initial
        assert "Run Selection" not in initial
        assert _held_count(html) == 8
        assert "var(--color-warning-background)" in initial
        replacement = _step(html, "replacement-selection-step")
        assert f'href="/backoffice/project/{assembly.id}/selection?replacement_modal=open"' in replacement
        assert "aria-disabled" not in replacement
        assert "replacement-step-hint" not in replacement

    def test_every_place_filled_offers_reset_only(self, logged_in_admin, assembly_with_csv_config, fake_store):
        assembly = assembly_with_csv_config
        _set_statuses(fake_store, assembly.id, [RespondentStatus.SELECTED] * 10)

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert "Reset Selected People" in initial
        assert "Run Selection" not in initial
        assert _held_count(html) == 10
        assert "var(--color-success-background)" in initial
        replacement = _step(html, "replacement-selection-step")
        assert 'disabled aria-disabled="true"' in replacement
        assert "Every place is filled." in replacement

    def test_more_held_than_places_offers_reset_only(self, logged_in_admin, assembly_with_csv_config, fake_store):
        """Lowering the number to select below the held count leaves nothing for a replacement to fill."""
        assembly = assembly_with_csv_config
        _set_statuses(fake_store, assembly.id, [RespondentStatus.SELECTED] * 6 + [RespondentStatus.CONFIRMED] * 4)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.assemblies.get(assembly.id).number_to_select = 8
            uow.commit()

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert "Reset Selected People" in initial
        assert "Run Selection" not in initial
        assert _held_count(html) == 10
        assert "var(--color-success-background)" in initial
        replacement = _step(html, "replacement-selection-step")
        assert 'disabled aria-disabled="true"' in replacement
        assert "Every place is filled." in replacement

    def test_withdrawn_people_do_not_block_a_fresh_selection(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """Someone who withdrew holds no place, so the run buttons come back and there is nothing to reset."""
        assembly = assembly_with_csv_config
        _set_statuses(fake_store, assembly.id, [RespondentStatus.WITHDRAWN, RespondentStatus.TEST_SUBMISSION])

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert "Run Selection" in initial
        assert "Reset Selected People" not in initial
        assert _held_count(html) == 0

    def test_running_selection_hides_reset_and_replacements(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        assembly = assembly_with_csv_config
        _set_statuses(fake_store, assembly.id, [RespondentStatus.SELECTED] * 4)
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert "View Running Selection" in initial
        assert "Reset Selected People" not in initial
        assert "Run Selection" not in initial
        replacement = _step(html, "replacement-selection-step")
        assert 'disabled aria-disabled="true"' in replacement
        assert "Wait for the running selection to finish" in replacement

    def test_settings_the_selection_cannot_use_disable_every_action(
        self, logged_in_admin, assembly_with_csv_config, admin_user, fake_store
    ):
        assembly = assembly_with_csv_config
        _set_address_check(fake_store, admin_user.id, assembly.id, [])

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        html = response.data.decode()
        initial = _step(html, "initial-selection-step")
        assert initial.count('disabled aria-disabled="true"') == 2
        replacement = _step(html, "replacement-selection-step")
        assert 'disabled aria-disabled="true"' in replacement


class TestSaveCsvSettings:
    """Tests for the save CSV settings endpoint."""

    def test_save_csv_settings_with_address_columns(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        """Saving settings with address columns specified succeeds."""
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/data/csv/settings",
            data={
                "check_same_address": "y",
                "check_same_address_cols_string": "Gender",
            },
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"Selection settings saved successfully" in response.data

    def test_save_csv_settings_without_check_address(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        """Saving settings with check_same_address disabled succeeds."""
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/data/csv/settings",
            data={
                "check_same_address_cols_string": "",
            },
            follow_redirects=True,
        )

        assert response.status_code == 200
        assert b"Selection settings saved successfully" in response.data

    def test_save_csv_settings_invalid_attribute_rerenders_edit_mode(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed, fake_store
    ):
        """Invalid attribute names re-render the page in edit mode with the error under the field."""
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/data/csv/settings",
            data={
                "check_same_address": "y",
                "check_same_address_cols_string": "blabla",
            },
        )

        assert response.status_code == 200
        assert b"Unrecognised attribute names: blabla" in response.data
        assert b"Save Settings" in response.data
        assert b'value="blabla"' in response.data
        assert b"check_same_address_cols_string:" not in response.data
        # Nothing was saved: settings unchanged and config still unconfirmed
        with FakeUnitOfWork(store=fake_store) as uow:
            stored = uow.assemblies.get(assembly.id)
            assert stored.csv.settings_confirmed is False
            assert stored.selection_settings.check_same_address is False
            assert stored.selection_settings.check_same_address_cols == []

    def test_save_csv_settings_missing_address_attrs_rerenders_edit_mode(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed
    ):
        """Empty address attributes with check_same_address on re-renders in edit mode with the error."""
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/data/csv/settings",
            data={
                "check_same_address": "y",
                "check_same_address_cols_string": "",
            },
        )

        assert response.status_code == 200
        assert b"You must specify address attributes" in response.data
        assert b"Save Settings" in response.data

    def test_save_csv_settings_empties_the_columns_to_keep(self, logged_in_admin, admin_user, fake_store):
        """Only the IDs of a selection are stored, so a save leaves no columns to keep - team defaults included."""
        with FakeUnitOfWork(store=fake_store) as uow:
            assembly_id = create_assembly(
                uow=uow,
                title="Columns To Keep Assembly",
                created_by_user_id=admin_user.id,
                question="What should we select?",
                first_assembly_date=(datetime.now(UTC).date() + timedelta(days=30)),
                number_to_select=10,
            ).id
        with FakeUnitOfWork(store=fake_store) as uow:
            update_selection_settings(
                uow=uow, user_id=admin_user.id, assembly_id=assembly_id, columns_to_keep=["first_name", "email"]
            )

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly_id}/data/csv/settings",
            data={"check_same_address_cols_string": "", "columns_to_keep_string": "first_name"},
        )

        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.assemblies.get(assembly_id).selection_settings.columns_to_keep == []

    def test_save_csv_settings_requires_auth(self, client, assembly_with_csv_config_unconfirmed):
        """Save settings endpoint requires authentication."""
        assembly = assembly_with_csv_config_unconfirmed
        response = client.post(f"/backoffice/project/{assembly.id}/data/csv/settings")

        assert response.status_code == 302
        assert "login" in response.location


HTMX = {"HX-Request": "true"}


def _settings_url(assembly_id) -> str:
    return f"/backoffice/project/{assembly_id}/data/csv/settings"


class TestSelectionSettingsDialog:
    """The selection settings are a dialog, opened from a cog or from the banner that says selection waits for them."""

    @staticmethod
    def _dialog(client, assembly_id, **params) -> str:
        response = client.get(_settings_url(assembly_id), query_string=params, headers=HTMX)
        assert response.status_code == 200
        return response.data.decode()

    def test_htmx_gets_the_dialog_alone(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        assembly = assembly_with_csv_config_unconfirmed

        html = self._dialog(logged_in_admin, assembly.id)

        assert "<html" not in html
        assert 'role="dialog"' in html
        assert "Selection settings" in html
        assert "These are the default settings. Selection uses them until you save your own." in html
        assert f'hx-post="{_settings_url(assembly.id)}"' in html
        assert 'hx-target="#project-dialog-host"' in html

    def test_without_htmx_the_address_is_the_selection_page_with_the_dialog_open(
        self, logged_in_admin, assembly_with_csv_config
    ):
        assembly = assembly_with_csv_config

        response = logged_in_admin.get(_settings_url(assembly.id))

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{assembly.id}/selection?settings=1")
        html = logged_in_admin.get(response.location).data.decode()
        assert 'id="selection-settings-dialog"' in html
        assert "Run Selection" in html

    def test_the_selection_page_does_not_carry_the_dialog_unasked(self, logged_in_admin, assembly_with_csv_config):
        html = logged_in_admin.get(f"/backoffice/project/{assembly_with_csv_config.id}/selection").data.decode()

        assert 'id="project-dialog-host"' in html
        assert 'id="selection-settings-dialog"' not in html
        assert 'name="check_same_address"' not in html

    def test_the_cog_opens_the_dialog_in_place(self, logged_in_admin, assembly_with_csv_config):
        assembly = assembly_with_csv_config

        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        cog = html.split('data-focus-id="selection-settings-cog"')[0].rsplit("<button", 1)[1]
        cog += html.split('data-focus-id="selection-settings-cog"')[1].split(">")[0]
        assert 'aria-label="Selection settings"' in cog
        assert 'aria-haspopup="dialog"' in cog
        assert f'hx-get="{_settings_url(assembly.id)}"' in cog
        assert 'hx-target="#project-dialog-host"' in cog

    def test_the_cog_names_itself_on_hover(self, logged_in_admin, assembly_with_csv_config):
        html = logged_in_admin.get(f"/backoffice/project/{assembly_with_csv_config.id}/selection").data.decode()

        cog = html.split('data-focus-id="selection-settings-cog"')[0].rsplit("<button", 1)[1]
        assert 'title="Selection settings"' in cog

    def test_unconfirmed_settings_start_with_the_address_check_off(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed
    ):
        """A project held in OpenDLP has no address columns yet, so the box must not be pre-ticked."""
        html = self._dialog(logged_in_admin, assembly_with_csv_config_unconfirmed.id)

        checkbox = re.search(r'<input[^>]*name="check_same_address"[^>]*>', html)
        assert checkbox, "No check_same_address checkbox in the selection settings"
        assert "checked" not in checkbox.group(0)

    def test_settings_do_not_ask_for_attributes_to_keep(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        """The downloads of a selection carry the columns of the respondents export, so there are none to choose."""
        html = self._dialog(logged_in_admin, assembly_with_csv_config_unconfirmed.id)

        assert "Attributes to Keep" not in html
        assert "columns_to_keep_string" not in html

    @staticmethod
    def _address_attributes_classes(html: str) -> list[str]:
        block = re.search(r'<div id="address-attributes"\s+class="([^"]*)"', html)
        assert block, "No address attributes block in the selection settings"
        return block.group(1).split()

    def test_address_attributes_show_only_while_the_address_check_is_ticked(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed
    ):
        """They are hidden, and CSS shows them when the box is ticked; the attribute list sits with them."""
        html = self._dialog(logged_in_admin, assembly_with_csv_config_unconfirmed.id)

        classes = self._address_attributes_classes(html)
        assert "hidden" in classes
        assert "group-has-[[data-address-check]:checked]:flex" in classes
        block_start = html.index('<div id="address-attributes"')
        assert html.index("Available respondent attributes") > block_start
        assert html.index('name="check_same_address_cols_string"') > block_start
        assert html.index('name="check_same_address"') < block_start

    def test_a_refused_save_answers_with_the_dialog_and_the_reason(self, logged_in_admin, assembly_with_csv_config):
        """Over htmx: 422, so the dialog is swapped back in holding what was typed."""
        response = logged_in_admin.post(
            _settings_url(assembly_with_csv_config.id),
            data={"check_same_address": "y", "check_same_address_cols_string": "blabla"},
            headers=HTMX,
        )

        assert response.status_code == 422
        html = response.data.decode()
        assert "<html" not in html
        assert "Unrecognised attribute names: blabla" in html
        assert 'value="blabla"' in html

    def test_address_attributes_holding_an_error_are_not_hidden(self, logged_in_admin, assembly_with_csv_config):
        """An unticked box must not hide the error that refused the save."""
        response = logged_in_admin.post(
            _settings_url(assembly_with_csv_config.id),
            data={"check_same_address_cols_string": "blabla"},
            headers=HTMX,
        )

        html = response.data.decode()
        assert "Unrecognised attribute names: blabla" in html
        assert "hidden" not in self._address_attributes_classes(html)

    def test_a_refused_save_without_htmx_is_the_selection_page_with_the_dialog_open(
        self, logged_in_admin, assembly_with_csv_config
    ):
        response = logged_in_admin.post(
            _settings_url(assembly_with_csv_config.id),
            data={"check_same_address": "y", "check_same_address_cols_string": "blabla"},
        )

        assert response.status_code == 200
        html = response.data.decode()
        assert 'id="selection-settings-dialog"' in html
        assert "Unrecognised attribute names: blabla" in html
        assert "Run Selection" in html

    def test_a_save_over_htmx_loads_the_selection_page(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            _settings_url(assembly.id), data={"check_same_address_cols_string": ""}, headers=HTMX
        )

        assert response.status_code == 200
        assert response.headers["HX-Redirect"].endswith(f"/backoffice/project/{assembly.id}/selection")

    def test_opened_from_project_details_a_save_goes_back_there(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed, fake_store
    ):
        assembly = assembly_with_csv_config_unconfirmed
        html = self._dialog(logged_in_admin, assembly.id, **{"from": "details"})
        assert 'name="from" value="details"' in html

        response = logged_in_admin.post(
            _settings_url(assembly.id),
            data={"check_same_address_cols_string": "", "from": "details"},
            headers=HTMX,
        )

        assert response.headers["HX-Refresh"] == "true"
        assert "HX-Redirect" not in response.headers
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.assemblies.get(assembly.id).csv.settings_confirmed is True

    def test_opened_from_project_details_a_save_without_htmx_goes_back_there(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed
    ):
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            _settings_url(assembly.id), data={"check_same_address_cols_string": "", "from": "details"}
        )

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{assembly.id}#selection-settings")

    def test_where_to_go_back_to_is_a_token_not_an_address(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        assembly = assembly_with_csv_config_unconfirmed
        html = self._dialog(logged_in_admin, assembly.id, **{"from": "https://example.com/"})
        assert 'name="from" value=""' in html

        response = logged_in_admin.post(
            _settings_url(assembly.id),
            data={"check_same_address_cols_string": "", "from": "https://example.com/"},
            headers=HTMX,
        )

        assert response.headers["HX-Redirect"].endswith(f"/backoffice/project/{assembly.id}/selection")

    def test_the_dialog_can_be_saved_before_there_are_respondents(self, logged_in_admin, existing_assembly, fake_store):
        """There are no columns to check the address attributes against, so none are checked."""
        html = self._dialog(logged_in_admin, existing_assembly.id)
        assert "Available respondent attributes" not in html

        response = logged_in_admin.post(
            _settings_url(existing_assembly.id), data={"check_same_address_cols_string": ""}, headers=HTMX
        )

        assert "HX-Redirect" in response.headers
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.assemblies.get(existing_assembly.id).csv.settings_confirmed is True

    def test_a_reader_gets_neither_the_cog_nor_the_dialog(
        self, logged_in_user, regular_user, assembly_with_csv_config_unconfirmed, fake_store
    ):
        assembly = assembly_with_csv_config_unconfirmed
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, regular_user.id, assembly.id, AssemblyRole.READ_ONLY)

        page = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection").data.decode()
        assert "selection-settings-cog" not in page
        assert "selection-settings-reminder-link" not in page
        assert "Selection uses the default settings" in page

        assert logged_in_user.get(_settings_url(assembly.id), headers=HTMX).status_code in (302, 403)
        asked = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection?settings=1").data.decode()
        assert 'id="selection-settings-dialog"' not in asked


class TestSelectionWaitingBanner:
    """One banner names what selection is waiting for; the steps stay, with their actions disabled."""

    @staticmethod
    def _banner(html: str) -> str:
        start = html.index('id="selection-waiting"')
        return html[start : html.index("</ul>", start)]

    def test_settings_nobody_has_reviewed_do_not_wait(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        assembly = assembly_with_csv_config_unconfirmed

        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        assert 'id="selection-waiting"' not in html
        assert 'disabled aria-disabled="true"' not in _step(html, "initial-selection-step")

    def test_an_address_check_with_no_columns_is_named_with_a_way_to_fix_it(
        self, logged_in_admin, assembly_with_csv_config, admin_user, fake_store
    ):
        assembly = assembly_with_csv_config
        _set_address_check(fake_store, admin_user.id, assembly.id, [])

        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        banner = self._banner(html)
        assert "Before you can run a selection:" in banner
        assert "but no address attributes are chosen" in banner
        assert "Change selection settings" in banner
        assert f'hx-get="{_settings_url(assembly.id)}"' in banner
        assert "Add targets." not in banner
        assert "Add respondents." not in banner
        assert _step(html, "initial-selection-step").count('disabled aria-disabled="true"') == 2
        assert 'disabled aria-disabled="true"' in _step(html, "replacement-selection-step")

    def test_address_columns_the_respondents_lack_are_named(
        self, logged_in_admin, assembly_with_csv_config, admin_user, fake_store
    ):
        assembly = assembly_with_csv_config
        _set_address_check(fake_store, admin_user.id, assembly.id, ["Street", "Gender"])

        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        assert "uses attributes the respondents do not have: Street." in self._banner(html)

    def test_address_columns_are_not_checked_before_there_are_respondents(
        self, logged_in_admin, existing_assembly, admin_user, fake_store
    ):
        """Selection waits for respondents anyway, and the columns arrive with them."""
        _set_address_check(fake_store, admin_user.id, existing_assembly.id, ["Street"])

        banner = self._banner(
            logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/selection").data.decode()
        )

        assert "Add respondents." in banner
        assert "Change selection settings" not in banner

    def test_a_project_with_nothing_is_told_everything_and_keeps_its_steps(self, logged_in_admin, existing_assembly):
        html = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/selection").data.decode()

        banner = self._banner(html)
        assert "Add targets." in banner
        assert f'href="/backoffice/project/{existing_assembly.id}/targets"' in banner
        assert "Add respondents." in banner
        assert f'href="/backoffice/project/{existing_assembly.id}/respondents"' in banner
        assert "Change selection settings" not in banner
        assert "Please set up your data on the Project Details tab" not in html
        initial = _step(html, "initial-selection-step")
        assert initial.count('disabled aria-disabled="true"') == 2
        assert 'disabled aria-disabled="true"' in _step(html, "replacement-selection-step")
        assert "Selection History" in html

    def test_confirmed_settings_without_respondents_still_wait(
        self, logged_in_admin, existing_assembly, admin_user, fake_store
    ):
        """Settings saved before anyone registered must not let a selection run on nobody."""
        with FakeUnitOfWork(store=fake_store) as uow:
            target_csv_import.import_targets_from_csv(
                uow, admin_user.id, existing_assembly.id, "feature,value,min,max\nGender,Male,1,2\nGender,Female,1,2"
            )
        with FakeUnitOfWork(store=fake_store) as uow:
            update_csv_config(uow=uow, user_id=admin_user.id, assembly_id=existing_assembly.id, settings_confirmed=True)

        html = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/selection").data.decode()

        banner = self._banner(html)
        assert "Add respondents." in banner
        assert "Add targets." not in banner
        assert "Change selection settings" not in banner
        assert _step(html, "initial-selection-step").count('disabled aria-disabled="true"') == 2

    def test_nothing_waiting_means_no_banner(self, logged_in_admin, assembly_with_csv_config):
        html = logged_in_admin.get(f"/backoffice/project/{assembly_with_csv_config.id}/selection").data.decode()

        assert 'id="selection-waiting"' not in html
        assert 'disabled aria-disabled="true"' not in _step(html, "initial-selection-step")

    def test_a_save_goes_back_to_the_selection_page(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        assembly = assembly_with_csv_config_unconfirmed

        response = logged_in_admin.post(
            f"/backoffice/project/{assembly.id}/data/csv/settings",
            data={"check_same_address_cols_string": ""},
        )

        assert response.status_code == 302
        assert response.location.endswith(f"/backoffice/project/{assembly.id}/selection")


class TestSelectionSettingsReminder:
    """Until someone saves the settings, a notice above the steps says what selection will use."""

    @staticmethod
    def _reminder(client, assembly_id) -> str:
        """The notice's markup: from its id to the steps below it."""
        html = client.get(f"/backoffice/project/{assembly_id}/selection").data.decode()
        start = html.index('id="selection-settings-reminder"')
        return html[start : html.index('id="selection-steps"', start)]

    def test_the_reminder_says_there_is_no_address_check_and_opens_the_dialog(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed
    ):
        assembly = assembly_with_csv_config_unconfirmed

        reminder = self._reminder(logged_in_admin, assembly.id)

        assert "Selection uses the default settings: no check for respondents with the same address." in reminder
        assert "Review settings" in reminder
        assert f'hx-get="{_settings_url(assembly.id)}"' in reminder
        assert 'hx-target="#project-dialog-host"' in reminder

    def test_the_reminder_names_the_columns_when_the_address_check_is_on(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed, admin_user, fake_store
    ):
        assembly = assembly_with_csv_config_unconfirmed
        _set_address_check(fake_store, admin_user.id, assembly.id, ["Gender"])

        reminder = self._reminder(logged_in_admin, assembly.id)

        assert (
            "Selection uses the default settings: a check for respondents with the same address, comparing Gender."
            in reminder
        )

    def test_no_reminder_once_the_settings_are_saved(self, logged_in_admin, assembly_with_csv_config_unconfirmed):
        assembly = assembly_with_csv_config_unconfirmed

        logged_in_admin.post(_settings_url(assembly.id), data={"check_same_address_cols_string": ""})
        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        assert 'id="selection-settings-reminder"' not in html

    def test_no_reminder_while_the_settings_stop_selection(
        self, logged_in_admin, assembly_with_csv_config_unconfirmed, admin_user, fake_store
    ):
        """The banner says what to fix; the reminder would only repeat it less usefully."""
        assembly = assembly_with_csv_config_unconfirmed
        _set_address_check(fake_store, admin_user.id, assembly.id, [])

        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        assert 'id="selection-settings-reminder"' not in html


class TestCsvSelectionHistory:
    """Tests for CSV selection history display."""

    def test_selection_page_shows_history_section(self, logged_in_admin, assembly_with_csv_config):
        """CSV selection page shows the Selection History section."""
        assembly = assembly_with_csv_config

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert b"Selection History" in response.data
        assert b"No selection runs yet" in response.data

    def test_selection_page_shows_history_with_runs(
        self, logged_in_admin, assembly_with_csv_config, fake_store, admin_user
    ):
        """CSV selection page shows selection runs in the history table."""
        assembly = assembly_with_csv_config
        _add_run_record(
            fake_store,
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            user_id=admin_user.id,
            completed_at=datetime.now(UTC),
        )

        response = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection")

        assert response.status_code == 200
        assert b"Selection History" in response.data
        assert b"Completed" in response.data
        assert b"View" in response.data

    def _completed_run(self, fake_store, assembly_id, user_id):
        task_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly_id,
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            user_id=user_id,
            completed_at=datetime.now(UTC),
            selected_ids=[["1"]],
        )
        return f"/backoffice/project/{assembly_id}/selection/db/{task_id}/download/selected"

    def test_a_reader_is_not_offered_the_selected_download(
        self, logged_in_user, regular_user, assembly_with_csv_config, fake_store, admin_user
    ):
        """The download asks EXPORT_RESPONDENTS, which a reader does not hold, so the icon would lead to a refusal."""
        assembly = assembly_with_csv_config
        download_url = self._completed_run(fake_store, assembly.id, admin_user.id)
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, regular_user.id, assembly.id, AssemblyRole.READ_ONLY)

        page = logged_in_user.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        assert "Completed" in page
        assert download_url not in page

    def test_a_manager_is_offered_the_selected_download(
        self, logged_in_admin, assembly_with_csv_config, fake_store, admin_user
    ):
        assembly = assembly_with_csv_config
        download_url = self._completed_run(fake_store, assembly.id, admin_user.id)

        page = logged_in_admin.get(f"/backoffice/project/{assembly.id}/selection").data.decode()

        assert download_url in page


class TestWritingRoutesLandInTheRunningTasksModal:
    """A run or reset submitted while a writing task is unfinished opens that task's modal instead."""

    FLASH = "Another task is already running on this project"

    def _running_selection(self, fake_store, assembly_id) -> uuid.UUID:
        run_id = uuid.uuid4()
        _add_run_record(
            fake_store,
            assembly_id=assembly_id,
            task_id=run_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            log_messages=["Processing data..."],
        )
        return run_id

    def test_run_selection_redirects_into_the_running_modal(
        self, logged_in_admin, assembly_with_csv_config, fake_store, task_runner
    ):
        """The POST starts nothing and sends the user to the running selection, cancel button and all."""
        assembly = assembly_with_csv_config
        run_id = self._running_selection(fake_store, assembly.id)

        response = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/run")

        assert task_runner.submitted == []
        assert response.status_code == 302
        assert response.location.endswith(f"/selection?current_selection={run_id}")

        page = logged_in_admin.get(response.location)
        html = page.data.decode()
        assert self.FLASH in html
        assert "Select from database" in html
        assert "Cancel Task" in html
        with FakeUnitOfWork(store=fake_store) as uow:
            assert [r.task_id for r in uow.selection_run_records.get_by_assembly_id(assembly.id)] == [run_id]

    def test_reset_redirects_into_the_running_modal_and_resets_nobody(
        self, logged_in_admin, assembly_with_csv_config, fake_store
    ):
        """Reset to pool is refused the same way, and every respondent keeps their status."""
        assembly = assembly_with_csv_config
        run_id = self._running_selection(fake_store, assembly.id)
        with FakeUnitOfWork(store=fake_store) as uow:
            for respondent in uow.respondents.get_by_assembly_id(assembly.id):
                respondent.selection_status = RespondentStatus.SELECTED
            uow.commit()

        response = logged_in_admin.post(f"/backoffice/project/{assembly.id}/selection/db/reset")

        assert response.status_code == 302
        assert response.location.endswith(f"/selection?current_selection={run_id}")
        page = logged_in_admin.get(response.location)
        assert self.FLASH in page.data.decode()
        with FakeUnitOfWork(store=fake_store) as uow:
            respondents = uow.respondents.get_by_assembly_id(assembly.id)
            assert all(r.selection_status == RespondentStatus.SELECTED for r in respondents)
            assert [r.task_id for r in uow.selection_run_records.get_by_assembly_id(assembly.id)] == [run_id]
