"""ABOUTME: Checks that each service records the activity it should, and nothing when nothing changed
ABOUTME: Drives the real services over a FakeUnitOfWork and reads the events it collected"""

import uuid

import pytest
from sortition_algorithms.utils import RunReport

from opendlp.adapters.database import start_mappers
from opendlp.adapters.tabular_export import CsvExportTarget
from opendlp.domain import activity_events as activity
from opendlp.domain.activity_events import CreatedFrom, ExportDestination, ExportedData, RunFailureReason
from opendlp.domain.activity_log import Actor
from opendlp.domain.assembly import Assembly, SelectionRunRecord
from opendlp.domain.assembly_export_gsheet import AssemblyExportGSheet
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import (
    AssemblyRole,
    DataSource,
    GlobalRole,
    GSheetExportKind,
    RespondentSourceType,
    RespondentStatus,
    SelectionRunStatus,
    SelectionTaskType,
    TargetsSource,
)
from opendlp.service_layer.activity_log_service import record_entry
from opendlp.service_layer.assembly_clone_service import CloneOptions, clone_assembly
from opendlp.service_layer.assembly_service import (
    archive_assembly,
    create_assembly,
    delete_respondents_for_assembly,
    set_data_sources,
    unarchive_assembly,
    update_assembly,
)
from opendlp.service_layer.dashboard_stats import export_dashboard_report
from opendlp.service_layer.invited_address_service import invited_addresses_table
from opendlp.service_layer.project_creation_service import ProjectDetails, create_project_with_targets_csv
from opendlp.service_layer.respondent_auto_export import record_auto_export_failure, run_auto_export
from opendlp.service_layer.respondent_export_service import (
    disable_auto_export,
    export_respondents,
    export_respondents_to_gsheet,
)
from opendlp.service_layer.respondent_service import (
    add_respondent_comment,
    create_respondent,
    delete_respondent,
    import_respondents_from_csv,
    reset_selection_status,
    transition_respondent_status,
    update_respondent,
)
from opendlp.service_layer.run_activity import record_run_started
from opendlp.service_layer.selection_run import RunFailure, claim_assembly_for_writing, complete_run, fail_run
from opendlp.service_layer.sortition import cancel_task, check_and_update_task_health, export_selection_csv
from opendlp.service_layer.target_csv_import import import_targets_from_csv
from opendlp.service_layer.target_export_service import export_targets
from opendlp.service_layer.target_service import (
    TargetCategoryEdit,
    TargetValueEdit,
    add_target_value,
    create_target_category,
    delete_targets_for_assembly,
    relink_target_value_to_percentage,
    save_all_targets,
)
from opendlp.service_layer.user_service import grant_user_assembly_role, revoke_user_assembly_role
from tests.fakes import FakeGSheetExportTarget, FakeUnitOfWork
from tests.fakes.activity import recorded

TARGETS_CSV = "feature,value,min,max\nGender,Woman,1,2\nGender,Man,1,2\nAge,Young,0,3\nAge,Old,0,3\n"


@pytest.fixture(autouse=True)
def mappers():
    """The target services mark a changed JSON column as dirty, which only a mapped object allows."""
    start_mappers()


def _user(uow, email="admin@example.com", global_role=GlobalRole.ADMIN):
    user = User(email=email, global_role=global_role, password_hash="hash")  # pragma: allowlist secret
    uow.users.add(user)
    return user


@pytest.fixture
def admin(uow):
    return _user(uow)


@pytest.fixture
def assembly(uow):
    assembly = Assembly(title="Climate", number_to_select=10)
    uow.assemblies.add(assembly)
    return assembly


@pytest.fixture
def gender(uow, assembly):
    category = TargetCategory(assembly_id=assembly.id, name="Gender")
    category.add_value(TargetValue(value="Woman", min=5, max=5, percentage_target=50))
    category.add_value(TargetValue(value="Man", min=5, max=5, percentage_target=50))
    uow.target_categories.add(category)
    return category


class TestProject:
    def test_created(self, uow, admin):
        created = create_assembly(uow, "Climate", admin.id)
        assert recorded(uow) == [activity.ProjectCreated(created.id, how=CreatedFrom.BLANK)]

    def test_created_from_a_csv(self, uow, admin):
        created, _result = create_project_with_targets_csv(uow, admin.id, ProjectDetails(title="Climate"), TARGETS_CSV)
        assert recorded(uow) == [
            activity.ProjectCreated(created.id, how=CreatedFrom.TARGETS_CSV),
            activity.TargetsImported(created.id, replaced_existing=True, category_count=2, value_count=4),
        ]

    def test_cloned(self, uow, admin, assembly, gender):
        result = clone_assembly(uow, admin.id, assembly.id, CloneOptions())
        (event,) = recorded(uow)
        assert isinstance(event, activity.ProjectCloned)
        assert (event.assembly_id, event.source_assembly_id) == (result.assembly.id, assembly.id)
        assert event.source_title == "Climate"
        assert event.copied["targets"] == 1

    def test_details_changed(self, uow, admin, assembly):
        update_assembly(uow, assembly.id, admin.id, title="Transport", reply_to_email="jo@example.com")
        assert recorded(uow) == [
            activity.ProjectDetailsChanged(
                assembly.id, changes={"title": ["Climate", "Transport"], "reply_to_email": None}
            )
        ]

    def test_saving_the_same_details_records_nothing(self, uow, admin, assembly):
        update_assembly(uow, assembly.id, admin.id, title="Climate", number_to_select=10)
        assert recorded(uow) == []

    def test_changing_the_panel_size_moves_targets(self, uow, admin, assembly, gender):
        update_assembly(uow, assembly.id, admin.id, number_to_select=20)
        assert recorded(uow) == [
            activity.ProjectDetailsChanged(assembly.id, changes={"number_to_select": [10, 20]}),
            activity.TargetsRecalculated(assembly.id, category_count=1),
        ]

    def test_data_sources_changed(self, uow, admin, assembly):
        set_data_sources(uow, admin.id, assembly.id, DataSource.OPENDLP, TargetsSource.CSV)
        set_data_sources(uow, admin.id, assembly.id, DataSource.OPENDLP)
        assert recorded(uow) == [
            activity.DataSourcesChanged(
                assembly.id, changes={"data_source": ["", "opendlp"], "targets_source": ["", "csv"]}
            )
        ]

    def test_archived_and_unarchived(self, uow, admin, assembly):
        page = RegistrationPage(assembly_id=assembly.id, url_slug="climate", status=RegistrationPageStatus.PUBLISHED)
        uow.registration_pages.add(page)
        archive_assembly(uow, assembly.id, admin.id, force=True)
        archive_assembly(uow, assembly.id, admin.id)
        unarchive_assembly(uow, assembly.id, admin.id)
        unarchive_assembly(uow, assembly.id, admin.id)
        assert recorded(uow, activity.ProjectArchived) == [
            activity.ProjectArchived(assembly.id, pages_closed=(page.id,))
        ]
        assert recorded(uow, activity.ProjectUnarchived) == [activity.ProjectUnarchived(assembly.id)]


class TestTeam:
    def test_added_changed_and_removed(self, uow, admin, assembly):
        kit = _user(uow, "kit@example.com", GlobalRole.USER)
        grant_user_assembly_role(uow, kit.id, assembly.id, AssemblyRole.READ_ONLY, admin)
        grant_user_assembly_role(uow, kit.id, assembly.id, AssemblyRole.READ_ONLY, admin)
        grant_user_assembly_role(uow, kit.id, assembly.id, AssemblyRole.ASSEMBLY_MANAGER, admin)
        revoke_user_assembly_role(uow, kit.id, assembly.id, admin)
        assert recorded(uow) == [
            activity.TeamMemberAdded(assembly.id, kit.id, role=AssemblyRole.READ_ONLY),
            activity.TeamMemberRoleChanged(
                assembly.id, kit.id, old_role=AssemblyRole.READ_ONLY, role=AssemblyRole.ASSEMBLY_MANAGER
            ),
            activity.TeamMemberRemoved(assembly.id, kit.id, role=AssemblyRole.ASSEMBLY_MANAGER),
        ]


class TestTargets:
    def test_a_target_and_a_value_added(self, uow, admin, assembly):
        category = create_target_category(uow, admin.id, assembly.id, "Gender")
        add_target_value(uow, admin.id, assembly.id, category.id, "Woman", 1, 2)
        assert recorded(uow) == [
            activity.TargetsSaved(assembly.id, changes={"added": ["Gender"]}),
            activity.TargetsSaved(assembly.id, changes={"changed": {"Gender": {"values": {"added": ["Woman"]}}}}),
        ]

    def test_a_value_linked_to_its_percentage_again(self, uow, admin, assembly, gender):
        woman = gender.values[0]
        woman.set_manual_min_max(1, 2)
        relink_target_value_to_percentage(uow, admin.id, assembly.id, gender.id, woman.value_id)
        (event,) = recorded(uow)
        assert event.changes["changed"]["Gender"]["values"]["changed"]["Woman"]["min"] == [1, woman.min]

    def test_a_save_of_the_whole_form_is_one_entry(self, uow, admin, assembly, gender):
        save_all_targets(
            uow,
            admin.id,
            assembly.id,
            [
                TargetCategoryEdit(category_id=gender.id, name="Sex"),
                TargetCategoryEdit(category_id=None, name="Age", values=[TargetValueEdit(value="Old", min=1, max=2)]),
            ],
        )
        assert recorded(uow) == [
            activity.TargetsSaved(
                assembly.id, changes={"added": ["Age"], "changed": {"Sex": {"name": ["Gender", "Sex"]}}}
            )
        ]

    def test_a_save_that_changes_nothing_records_nothing(self, uow, admin, assembly, gender):
        save_all_targets(uow, admin.id, assembly.id, [TargetCategoryEdit(category_id=gender.id, name="Gender")])
        assert recorded(uow) == []

    def test_imported(self, uow, admin, assembly):
        import_targets_from_csv(uow, admin.id, assembly.id, TARGETS_CSV)
        assert recorded(uow) == [
            activity.TargetsImported(assembly.id, replaced_existing=False, category_count=2, value_count=4)
        ]

    def test_deleted(self, uow, admin, assembly, gender):
        delete_targets_for_assembly(uow, admin.id, assembly.id)
        delete_targets_for_assembly(uow, admin.id, assembly.id)
        assert recorded(uow) == [activity.TargetsDeleted(assembly.id, category_count=1)]


@pytest.fixture
def respondent(uow, assembly):
    respondent = Respondent(
        assembly_id=assembly.id, external_id="R1", selection_status=RespondentStatus.SELECTED, attributes={"Age": "Old"}
    )
    uow.respondents.add(respondent)
    return respondent


class TestRespondents:
    def test_one_created(self, uow, admin, assembly):
        created = create_respondent(uow, admin.id, assembly.id, "R9", {})
        assert recorded(uow) == [activity.RespondentCreated(assembly.id, created.id)]

    def test_edited_says_which_answers_and_not_what_they_are(self, uow, admin, assembly, respondent):
        update_respondent(
            uow,
            admin.id,
            assembly.id,
            respondent.id,
            "rang",
            email="jo@example.com",
            consent=respondent.consent,
            attributes={"Age": "Young"},
        )
        assert recorded(uow) == [activity.RespondentEdited(assembly.id, respondent.id, fields=("Age", "email"))]

    def test_status_changed(self, uow, admin, assembly, respondent):
        transition_respondent_status(
            uow, admin.id, assembly.id, respondent.id, RespondentStatus.CONFIRMED, "Jo said yes"
        )
        assert recorded(uow) == [
            activity.RespondentStatusChanged(
                assembly.id, respondent.id, old_status=RespondentStatus.SELECTED, status=RespondentStatus.CONFIRMED
            )
        ]

    def test_commented_on(self, uow, admin, assembly, respondent):
        add_respondent_comment(uow, admin.id, assembly.id, respondent.id, "Jo rang")
        assert recorded(uow) == [activity.RespondentCommentAdded(assembly.id, respondent.id)]

    def test_one_erased(self, uow, admin, assembly, respondent):
        delete_respondent(uow, admin.id, assembly.id, respondent.id, "Jo asked")
        assert recorded(uow) == [activity.RespondentDeleted(assembly.id, respondent.id)]

    def test_imported(self, uow, admin, assembly, respondent):
        import_respondents_from_csv(uow, admin.id, assembly.id, "id,Age\nR1,Old\nR2,Old\nR3,Old\n")
        assert recorded(uow, activity.RespondentsImported) == [
            activity.RespondentsImported(
                assembly.id, added=2, skipped=1, replaced_existing=False, source=RespondentSourceType.CSV_IMPORT
            )
        ]

    def test_reset(self, uow, admin, assembly, respondent):
        reset_selection_status(uow, admin.id, assembly.id)
        (run,) = uow.selection_run_records.all()
        assert recorded(uow) == [activity.RespondentsReset(assembly.id, run_id=run.task_id, count=1)]

    def test_all_deleted(self, uow, admin, assembly, respondent):
        delete_respondents_for_assembly(uow, admin.id, assembly.id)
        delete_respondents_for_assembly(uow, admin.id, assembly.id)
        assert recorded(uow) == [activity.AllRespondentsDeleted(assembly.id, count=1)]


class TestSelectionRuns:
    @pytest.fixture
    def run(self, uow, admin, assembly):
        def make(task_type=SelectionTaskType.SELECT_GSHEET, status=SelectionRunStatus.RUNNING, **kwargs):
            record = SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=uuid.uuid4(),
                celery_task_id="celery-id",
                status=status,
                task_type=task_type,
                user_id=admin.id,
                **kwargs,
            )
            uow.selection_run_records.add(record)
            return record

        return make

    def test_started(self, uow, run):
        record = run(comment="Second try", settings_used={"address_check": {"applied": False}})
        record_run_started(uow, record)
        assert recorded(uow) == [
            activity.SelectionStarted(
                record.assembly_id, record.task_id, record.task_type, has_comment=True, address_check_left_out=True
            )
        ]

    def test_completed_is_put_down_to_whoever_started_it(self, uow, admin, run):
        record = run()
        complete_run(uow, record.task_id, RunReport(), selected_ids=[["a", "b"], ["c", "d"]])
        assert recorded(uow) == [
            activity.SelectionCompleted(record.assembly_id, record.task_id, record.task_type, selected_count=2)
        ]
        assert uow.actor == Actor.user(admin.id)

    def test_failed(self, uow, run):
        record = run()
        fail_run(uow, record.task_id, RunFailure("Bad", "Bad"), RunReport())
        fail_run(uow, record.task_id, RunFailure("Bad", "Bad"), RunReport())
        assert recorded(uow) == [
            activity.SelectionFailed(
                record.assembly_id, record.task_id, record.task_type, reason=RunFailureReason.ERROR
            )
        ]

    def test_blocked_by_another(self, uow, run):
        run()
        record = run(status=SelectionRunStatus.PENDING)
        claim_assembly_for_writing(uow, record.task_id, RunReport())
        (event,) = recorded(uow)
        assert (event.run_id, event.reason) == (record.task_id, RunFailureReason.BLOCKED)

    def test_cancelled(self, uow, admin, run, task_runner):
        record = run()
        cancel_task(uow, admin.id, record.assembly_id, record.task_id, task_runner=task_runner)
        assert recorded(uow) == [activity.SelectionCancelled(record.assembly_id, record.task_id, record.task_type)]

    def test_found_dead_is_not_put_down_to_whoever_was_looking(self, admin, assembly, task_runner):
        actors = []
        uow = FakeUnitOfWork(event_handlers={activity.SelectionFailed: [lambda event, uow: actors.append(uow.actor)]})
        uow.act_as(Actor.user(admin.id))
        with uow:
            record = SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=uuid.uuid4(),
                celery_task_id="celery-id",
                status=SelectionRunStatus.RUNNING,
                task_type=SelectionTaskType.SELECT_FROM_DB,
                user_id=admin.id,
            )
            uow.selection_run_records.add(record)
            task_runner.fail("celery-id")
            check_and_update_task_health(uow, record.task_id, task_runner=task_runner)
            assert [event.reason for event in recorded(uow)] == [RunFailureReason.STOPPED]
        assert actors == [Actor.system()]
        assert uow.actor == Actor.user(admin.id)

    def test_old_tabs_deleted(self, uow, run):
        record = run(SelectionTaskType.DELETE_OLD_TABS)
        record_run_started(uow, record)
        complete_run(uow, record.task_id, RunReport(), deleted_tab_count=3)
        assert recorded(uow) == [activity.OldTabsDeleted(record.assembly_id, record.task_id, count=3)]

    @pytest.mark.parametrize("task_type", [SelectionTaskType.LOAD_GSHEET, SelectionTaskType.LIST_OLD_TABS])
    def test_a_run_that_only_reads_is_not_logged(self, uow, run, task_type):
        record = run(task_type)
        record_run_started(uow, record)
        complete_run(uow, record.task_id, RunReport())
        assert recorded(uow) == []

    def test_the_monitors_runs_are_not_logged(self, uow, run, monkeypatch):
        record = run()
        monkeypatch.setenv("MONITOR_ASSEMBLY_ID", str(record.assembly_id))
        record_run_started(uow, record)
        complete_run(uow, record.task_id, RunReport(), selected_ids=[["a"]])
        assert recorded(uow) == []


SHEET_ID = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms"
SHEET_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit"


class TestExports:
    @pytest.fixture
    def sheet(self):
        target = FakeGSheetExportTarget()
        target.result_url = SHEET_URL
        return target

    def test_respondents_downloaded(self, uow, admin, assembly, respondent):
        export_respondents(
            uow, admin.id, assembly.id, status_filter=[RespondentStatus.SELECTED], target=CsvExportTarget()
        )
        assert recorded(uow) == [
            activity.DataExported(
                assembly.id,
                what=ExportedData.RESPONDENTS,
                destination=ExportDestination.CSV,
                count=1,
                statuses=(RespondentStatus.SELECTED,),
            )
        ]

    def test_respondents_sent_to_a_sheet_with_auto_export_on_and_then_off(
        self, uow, admin, assembly, respondent, sheet
    ):
        for _ in range(2):
            export_respondents_to_gsheet(
                uow,
                admin.id,
                assembly.id,
                status_filter=None,
                spreadsheet_url=SHEET_URL,
                worksheet_name="",
                target=sheet,
                auto_export=True,
            )
        disable_auto_export(uow, admin.id, assembly.id)
        disable_auto_export(uow, admin.id, assembly.id)

        exported = activity.DataExported(
            assembly.id,
            what=ExportedData.RESPONDENTS,
            destination=ExportDestination.GSHEET,
            count=1,
            spreadsheet_id=SHEET_ID,
        )
        assert recorded(uow) == [
            exported,
            activity.AutoExportTurnedOn(assembly.id, kind=GSheetExportKind.RESPONDENTS, spreadsheet_id=SHEET_ID),
            exported,
            activity.AutoExportTurnedOff(assembly.id, kind=GSheetExportKind.RESPONDENTS),
        ]

    def test_targets_and_dashboard(self, uow, admin, assembly, sheet):
        export_targets(uow, admin.id, assembly.id, target=CsvExportTarget())
        export_dashboard_report(uow, admin.id, assembly.id, target=sheet)
        assert [(event.what, event.destination) for event in recorded(uow)] == [
            (ExportedData.TARGETS, ExportDestination.CSV),
            (ExportedData.DASHBOARD, ExportDestination.GSHEET),
        ]

    def test_invited_addresses(self, uow, admin, assembly):
        invited_addresses_table(uow, admin.id, assembly.id)
        assert recorded(uow) == [
            activity.DataExported(
                assembly.id, what=ExportedData.INVITED_ADDRESSES, destination=ExportDestination.CSV, count=0
            )
        ]

    @pytest.mark.parametrize(("what", "count"), [(ExportedData.SELECTED, 1), (ExportedData.REMAINING, 2)])
    def test_the_people_a_selection_picked_and_left(self, uow, assembly, respondent, what, count):
        record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.SELECT_FROM_DB,
            selected_ids=[["R1"]],
            remaining_ids=["R2", "R3"],
        )
        uow.selection_run_records.add(record)
        export_selection_csv(uow, assembly.id, record.task_id, what)
        assert recorded(uow) == [
            activity.DataExported(
                assembly.id, what=what, destination=ExportDestination.CSV, count=count, run_id=record.task_id
            )
        ]

    def test_the_automatic_export_failing_and_working_again(self, admin, assembly, sheet):
        uow = FakeUnitOfWork(event_handlers={activity.ActivityEvent: [record_entry]})
        uow.act_as(Actor.system())
        with uow:
            uow.assemblies.add(assembly)
            uow.assembly_export_gsheets.add(
                AssemblyExportGSheet(
                    assembly_id=assembly.id,
                    export_kind=GSheetExportKind.RESPONDENTS,
                    url=SHEET_URL,
                    auto_export=True,
                )
            )
            run_auto_export(uow, assembly.id, lambda url: sheet)
            for _ in range(2):
                record_auto_export_failure(uow, assembly.id)
            for _ in range(2):
                run_auto_export(uow, assembly.id, lambda url: sheet)
            record_auto_export_failure(uow, assembly.id)
            assert [type(event) for event in recorded(uow)] == [
                activity.AutoExportFailed,
                activity.AutoExportRecovered,
                activity.AutoExportFailed,
            ]
