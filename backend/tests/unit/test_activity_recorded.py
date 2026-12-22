"""ABOUTME: Checks that each service records the activity it should, and nothing when nothing changed
ABOUTME: Drives the real services over a FakeUnitOfWork and reads the events it collected"""

import pytest

from opendlp.adapters.database import start_mappers
from opendlp.domain import activity_events as activity
from opendlp.domain.activity_events import CreatedFrom
from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, DataSource, GlobalRole, TargetsSource
from opendlp.service_layer.assembly_clone_service import CloneOptions, clone_assembly
from opendlp.service_layer.assembly_service import (
    archive_assembly,
    create_assembly,
    set_data_sources,
    unarchive_assembly,
    update_assembly,
)
from opendlp.service_layer.project_creation_service import ProjectDetails, create_project_with_targets_csv
from opendlp.service_layer.target_csv_import import import_targets_from_csv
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
