"""ABOUTME: Unit tests for project types - live, template, and demo or training - over a FakeUnitOfWork
ABOUTME: The type change rules, who may change it, and what a template refuses and a demo asks to confirm"""

import uuid

import pytest

from opendlp.domain.assembly import Assembly, ProjectTypeChangeNotAllowed
from opendlp.domain.registration_page import RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, ProjectType
from opendlp.service_layer import registration_page_service
from opendlp.service_layer.assembly_service import change_project_type, create_assembly
from opendlp.service_layer.exceptions import (
    CannotChangeProjectType,
    DemoPublishNeedsConfirmation,
    InsufficientPermissions,
    ProjectIsTemplate,
)
from opendlp.service_layer.registration_submission_service import submit_registration
from opendlp.service_layer.respondent_service import create_respondent, import_respondents_from_csv
from opendlp.service_layer.sortition import start_db_select_task
from tests.fakes import FakeUnitOfWork

READY_HTML = "<form>{{ csrf_form_element }} {{ form_action }}</form>"


def _user(uow: FakeUnitOfWork, role: GlobalRole) -> User:
    user = User(email=f"{role.value}-{uuid.uuid4()}@example.com", global_role=role, password_hash="hash")
    uow.users.add(user)
    return user


def _project(uow: FakeUnitOfWork, project_type: ProjectType, manager: User | None = None) -> Assembly:
    assembly = Assembly(title=f"Project {uuid.uuid4()}", number_to_select=10, project_type=project_type)
    uow.assemblies.add(assembly)
    if manager is not None:
        manager.assembly_roles.append(
            UserAssemblyRole(user_id=manager.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)
        )
    return assembly


def _ready_test_page(uow: FakeUnitOfWork, admin: User, assembly: Assembly, slug: str = "a-page") -> uuid.UUID:
    registration_page_service.create_registration_page(uow, admin.id, assembly.id, name="Registration page")
    [page] = uow.registration_pages.list_by_assembly_id(assembly.id)
    registration_page_service.set_auto_generate_form(uow, admin.id, page.id, False)
    registration_page_service.update_registration_page_html(uow, admin.id, page.id, READY_HTML)
    registration_page_service.update_registration_page(uow, admin.id, page.id, url_slug=slug)
    return page.id


class TestChangeTypeRules:
    """Assembly.change_type: what may become what."""

    @pytest.mark.parametrize(
        ("old", "new", "has_respondents"),
        [
            (ProjectType.LIVE, ProjectType.TEMPLATE, False),
            (ProjectType.DUMMY, ProjectType.LIVE, True),
            (ProjectType.TEMPLATE, ProjectType.LIVE, False),
            (ProjectType.TEMPLATE, ProjectType.DUMMY, False),
            (ProjectType.DUMMY, ProjectType.TEMPLATE, False),
        ],
    )
    def test_allowed(self, old, new, has_respondents):
        assembly = Assembly(title="A project", project_type=old)

        assembly.change_type(new, has_respondents, has_published_pages=False)

        assert assembly.project_type is new

    def test_a_live_project_never_becomes_a_demo(self):
        assembly = Assembly(title="A project")

        with pytest.raises(ProjectTypeChangeNotAllowed, match="real people"):
            assembly.change_type(ProjectType.DUMMY, has_respondents=False, has_published_pages=False)

        assert assembly.project_type is ProjectType.LIVE

    def test_unless_it_is_stated_to_hold_no_real_data(self):
        """The command line's way to mark the demo projects made before there were types."""
        assembly = Assembly(title="A project")

        assembly.change_type(
            ProjectType.DUMMY, has_respondents=True, has_published_pages=True, confirmed_no_real_data=True
        )

        assert assembly.project_type is ProjectType.DUMMY

    @pytest.mark.parametrize("old", [ProjectType.LIVE, ProjectType.DUMMY])
    def test_a_project_with_respondents_never_becomes_a_template(self, old):
        assembly = Assembly(title="A project", project_type=old)

        with pytest.raises(ProjectTypeChangeNotAllowed, match="Templates never hold respondents"):
            assembly.change_type(ProjectType.TEMPLATE, has_respondents=True, has_published_pages=False)

    @pytest.mark.parametrize("old", [ProjectType.LIVE, ProjectType.DUMMY])
    def test_a_project_with_a_published_page_never_becomes_a_template(self, old):
        """A template withholds publishing, and unpublishing with it, so the page could only be closed."""
        assembly = Assembly(title="A project", project_type=old)

        with pytest.raises(ProjectTypeChangeNotAllowed, match="Close or unpublish"):
            assembly.change_type(ProjectType.TEMPLATE, has_respondents=False, has_published_pages=True)

        assert assembly.project_type is old

    def test_only_a_template_takes_no_respondents(self):
        assert [t for t in ProjectType if not Assembly(title="A", project_type=t).takes_respondents()] == [
            ProjectType.TEMPLATE
        ]

    def test_a_detached_copy_keeps_the_type(self):
        assert Assembly(title="A", project_type=ProjectType.DUMMY).create_detached_copy().project_type is (
            ProjectType.DUMMY
        )


class TestChangeProjectTypeService:
    def test_an_admin_changes_it(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.LIVE)

        changed = change_project_type(uow, assembly.id, admin.id, ProjectType.TEMPLATE)

        assert changed.project_type is ProjectType.TEMPLATE

    def test_a_project_manager_may_not(self, uow):
        organiser = _user(uow, GlobalRole.ORGANISER)
        assembly = _project(uow, ProjectType.DUMMY, manager=organiser)

        with pytest.raises(InsufficientPermissions):
            change_project_type(uow, assembly.id, organiser.id, ProjectType.LIVE)

        assert assembly.project_type is ProjectType.DUMMY

    def test_the_rules_come_back_as_a_curated_refusal(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.LIVE)
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="r1"))

        with pytest.raises(CannotChangeProjectType) as exc_info:
            change_project_type(uow, assembly.id, admin.id, ProjectType.TEMPLATE)

        assert "Templates never hold respondents" in exc_info.value.user_msg()

    def test_a_published_page_stops_it_becoming_a_template(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.LIVE)
        page_id = _ready_test_page(uow, admin, assembly)
        registration_page_service.publish_registration_page(uow, admin.id, page_id)

        with pytest.raises(CannotChangeProjectType) as exc_info:
            change_project_type(uow, assembly.id, admin.id, ProjectType.TEMPLATE)

        assert "Close or unpublish this project's registration pages" in exc_info.value.user_msg()

    def test_a_closed_page_does_not(self, uow):
        """Re-opening is withheld from a template, so a closed page stays closed."""
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.LIVE)
        page_id = _ready_test_page(uow, admin, assembly)
        registration_page_service.publish_registration_page(uow, admin.id, page_id)
        registration_page_service.close_registration_page(uow, admin.id, page_id)

        assert (
            change_project_type(uow, assembly.id, admin.id, ProjectType.TEMPLATE).project_type is ProjectType.TEMPLATE
        )
        with pytest.raises(ProjectIsTemplate):
            registration_page_service.reopen_registration_page(uow, admin.id, page_id)


class TestCreatingAProject:
    def test_live_by_default(self, uow):
        organiser = _user(uow, GlobalRole.ORGANISER)

        assert create_assembly(uow, title="New", created_by_user_id=organiser.id).project_type is ProjectType.LIVE

    @pytest.mark.parametrize("project_type", list(ProjectType))
    def test_anyone_who_may_create_a_project_picks_any_type(self, uow, project_type):
        organiser = _user(uow, GlobalRole.ORGANISER)

        created = create_assembly(uow, title="New", created_by_user_id=organiser.id, project_type=project_type)

        assert created.project_type is project_type


class TestATemplateTakesNoRespondents:
    """Every way respondents arrive is a permission a template withholds, refused with one message."""

    def test_adding_one(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.TEMPLATE)

        with pytest.raises(ProjectIsTemplate):
            create_respondent(uow, admin.id, assembly.id, external_id="r1", attributes={})

    def test_importing_them(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.TEMPLATE)

        with pytest.raises(ProjectIsTemplate):
            import_respondents_from_csv(uow, admin.id, assembly.id, "id,name\nr1,Ann\n")

        assert uow.respondents.count_by_assembly_id(assembly.id) == 0

    def test_running_a_selection(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.TEMPLATE)

        with pytest.raises(ProjectIsTemplate):
            start_db_select_task(uow, admin.id, assembly.id, task_runner=object())  # type: ignore[arg-type]

    def test_it_is_a_refused_permission_so_every_route_that_asks_one_shows_it(self):
        assert issubclass(ProjectIsTemplate, InsufficientPermissions)
        assert "This project is a template" in ProjectIsTemplate().user_msg()

    def test_publishing_a_page(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.TEMPLATE)
        page_id = _ready_test_page(uow, admin, assembly)

        with pytest.raises(ProjectIsTemplate):
            registration_page_service.publish_registration_page(uow, admin.id, page_id, confirmed_demo=True)

        assert uow.registration_pages.get(page_id).status is RegistrationPageStatus.TEST

    def test_publishing_all_pages(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.TEMPLATE)
        _ready_test_page(uow, admin, assembly)

        with pytest.raises(ProjectIsTemplate):
            registration_page_service.publish_all_registration_pages(uow, admin.id, assembly.id)

    def test_a_test_submission_on_its_test_page_saves_nothing(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.TEMPLATE)
        _ready_test_page(uow, admin, assembly, slug="template-page")

        result = submit_registration(uow, url_slug="template-page", form_data={})

        assert result.respondent is None
        assert result.form_errors == [
            (
                "This registration page belongs to a project template, which never takes registrations, "
                "not even test ones. Nothing was saved."
            )
        ]
        assert uow.respondents.count_by_assembly_id(assembly.id) == 0


class TestADemoPublishesOnceConfirmed:
    def test_unconfirmed_is_refused(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.DUMMY)
        page_id = _ready_test_page(uow, admin, assembly)

        with pytest.raises(DemoPublishNeedsConfirmation):
            registration_page_service.publish_registration_page(uow, admin.id, page_id)

        assert uow.registration_pages.get(page_id).status is RegistrationPageStatus.TEST

    def test_confirmed_goes_live(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.DUMMY)
        page_id = _ready_test_page(uow, admin, assembly)

        page = registration_page_service.publish_registration_page(uow, admin.id, page_id, confirmed_demo=True)

        assert page.status is RegistrationPageStatus.PUBLISHED

    def test_reopening_asks_too(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.DUMMY)
        page_id = _ready_test_page(uow, admin, assembly)
        registration_page_service.publish_registration_page(uow, admin.id, page_id, confirmed_demo=True)
        registration_page_service.close_registration_page(uow, admin.id, page_id)

        with pytest.raises(DemoPublishNeedsConfirmation):
            registration_page_service.reopen_registration_page(uow, admin.id, page_id)

    def test_a_live_project_needs_no_confirmation(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _project(uow, ProjectType.LIVE)
        page_id = _ready_test_page(uow, admin, assembly)

        page = registration_page_service.publish_registration_page(uow, admin.id, page_id)

        assert page.status is RegistrationPageStatus.PUBLISHED
