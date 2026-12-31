"""ABOUTME: What can and cannot be done to an archived project, asked of the services that do it
ABOUTME: Changes are refused with ProjectArchived; looking, exporting, editing and deleting respondents, closing pages and URLs stay"""

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from opendlp.domain import events
from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, RespondentStatus
from opendlp.service_layer import (
    assembly_service,
    registration_page_service,
    respondent_field_schema_service,
    respondent_service,
    sortition,
    target_csv_import,
    target_service,
)
from opendlp.service_layer.exceptions import InvalidSelection, ProjectArchived
from opendlp.service_layer.user_service import grant_user_assembly_role
from tests.fakes.activity import was_recorded


class _Project:
    """An archived project with a manager, a respondent and a page closed by archiving."""

    def __init__(self, uow: Any) -> None:
        self.uow = uow
        self.admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(self.admin)
        self.assembly = Assembly(title="Finished assembly")
        uow.assemblies.add(self.assembly)
        self.respondent = Respondent(assembly_id=self.assembly.id, external_id="R001", email="r@example.com")
        self.respondent.selection_status = RespondentStatus.SELECTED
        uow.respondents.add(self.respondent)
        self.page = RegistrationPage(
            assembly_id=self.assembly.id, name="English", url_slug="climate-2026", status=RegistrationPageStatus.TEST
        )
        uow.registration_pages.add(self.page)
        self.page.publish(None, author_id=self.admin.id)  # type: ignore[arg-type] - readiness is patched out
        assembly_service.archive_assembly(uow=uow, assembly_id=self.assembly.id, user_id=self.admin.id, force=True)


@pytest.fixture
def project(uow, monkeypatch) -> _Project:
    # The page is published in the setup only so archiving closes it; what it would show is not the point.
    monkeypatch.setattr(RegistrationPage, "readiness_problems", lambda self, source: [])
    return _Project(uow)


# Each refused change, by the area of the project it belongs to. A call is made
# as the admin, who may do everything on an active project.
REFUSED: dict[str, Callable[[_Project, Any], Any]] = {
    "run a selection": lambda p, runner: sortition.start_db_select_task(
        p.uow, p.admin.id, p.assembly.id, task_runner=runner
    ),
    "run a test selection": lambda p, runner: sortition.start_db_select_task(
        p.uow, p.admin.id, p.assembly.id, test_selection=True, task_runner=runner
    ),
    "reset the selection": lambda p, _r: respondent_service.reset_selection_status(p.uow, p.admin.id, p.assembly.id),
    "change the selection settings": lambda p, _r: assembly_service.update_selection_settings(
        p.uow, p.admin.id, p.assembly.id, check_same_address=False
    ),
    "import respondents": lambda p, _r: respondent_service.import_respondents_from_csv(
        p.uow, p.admin.id, p.assembly.id, "id,name\n1,A\n"
    ),
    "import targets": lambda p, _r: target_csv_import.import_targets_from_csv(
        p.uow, p.admin.id, p.assembly.id, "category,name,min,max\n"
    ),
    "change the data source": lambda p, _r: assembly_service.set_data_sources(p.uow, p.admin.id, p.assembly.id),
    "add a target category": lambda p, _r: target_service.create_target_category(
        p.uow, p.admin.id, p.assembly.id, "Region"
    ),
    "add a respondent": lambda p, _r: respondent_service.create_respondent(
        p.uow, p.admin.id, p.assembly.id, "R002", {}
    ),
    "change a respondent's status": lambda p, _r: respondent_service.transition_respondent_status(
        p.uow, p.admin.id, p.assembly.id, p.respondent.id, RespondentStatus.CONFIRMED, "called them"
    ),
    "comment on a respondent": lambda p, _r: respondent_service.add_respondent_comment(
        p.uow, p.admin.id, p.assembly.id, p.respondent.id, "a note"
    ),
    "add a registration question": lambda p, _r: respondent_field_schema_service.add_field(
        p.uow, p.admin.id, p.assembly.id, "postcode"
    ),
    "add a registration page": lambda p, _r: registration_page_service.create_registration_page(
        p.uow, p.admin.id, p.assembly.id, name="Welsh"
    ),
    "edit a registration page's form": lambda p, _r: registration_page_service.update_registration_page_html(
        p.uow, p.admin.id, p.page.id, "<form></form>"
    ),
    "rename a registration page": lambda p, _r: registration_page_service.rename_registration_page(
        p.uow, p.admin.id, p.page.id, name="Cymraeg"
    ),
    "reopen a registration page": lambda p, _r: registration_page_service.reopen_registration_page(
        p.uow, p.admin.id, p.page.id
    ),
    "publish every registration page": lambda p, _r: registration_page_service.publish_all_registration_pages(
        p.uow, p.admin.id, p.assembly.id
    ),
    "unpublish every registration page": lambda p, _r: registration_page_service.unpublish_all_registration_pages(
        p.uow, p.admin.id, p.assembly.id
    ),
    "edit the project details": lambda p, _r: assembly_service.update_assembly_reporting_changes(
        p.uow, p.assembly.id, p.admin.id, title="A new title"
    ),
}


class TestChangesAreRefused:
    @pytest.mark.parametrize("change", REFUSED.keys())
    def test_refused_saying_the_project_is_archived(self, project, task_runner, change):
        with pytest.raises(ProjectArchived):
            REFUSED[change](project, task_runner)

    def test_a_selection_is_not_queued(self, project, task_runner):
        with pytest.raises(ProjectArchived):
            sortition.start_db_select_task(project.uow, project.admin.id, project.assembly.id, task_runner=task_runner)

        assert task_runner.submitted == []


class TestWhatStaysAllowed:
    def test_deleting_a_respondent(self, project):
        respondent_service.delete_respondent(
            project.uow, project.admin.id, project.assembly.id, project.respondent.id, "asked to be forgotten"
        )

        assert project.uow.respondents.get(project.respondent.id).selection_status == RespondentStatus.DELETED

    def test_correcting_a_respondents_details(self, project):
        """Someone may ask for their details to be put right for as long as we hold them."""
        respondent_service.update_respondent(
            project.uow, project.admin.id, project.assembly.id, project.respondent.id, "typo", email="new@example.com"
        )

        assert project.uow.respondents.get(project.respondent.id).email == "new@example.com"
        assert was_recorded(project.uow, events.RespondentsChanged, project.assembly.id)

    def test_a_confirmation_caller_may_correct_them_too(self, project):
        caller = User(email="caller@example.com", global_role=GlobalRole.USER, password_hash="hash")
        caller.assembly_roles.append(
            UserAssemblyRole(user_id=caller.id, assembly_id=project.assembly.id, role=AssemblyRole.CONFIRMATION_CALLER)
        )
        project.uow.users.add(caller)

        respondent_service.update_respondent(
            project.uow, caller.id, project.assembly.id, project.respondent.id, "typo", email="new@example.com"
        )

        assert project.uow.respondents.get(project.respondent.id).email == "new@example.com"

    def test_changing_a_closed_pages_urls(self, project):
        """Its addresses were frozen once published; while archived they can be changed, to give one up
        or to move out of the way of a project that took one in the meantime."""
        page = registration_page_service.update_registration_page(
            project.uow, project.admin.id, project.page.id, url_slug="climate-2026-old", short_url_slug="old123"
        )

        assert page.status == RegistrationPageStatus.CLOSED
        assert (page.url_slug, page.short_url_slug) == ("climate-2026-old", "old123")
        assert "climate-2026" in project.uow.registration_pages.get(project.page.id).activity[-1].text

    def test_closing_pages(self, project):
        """Closing has a permission of its own, which an archived project does not withhold."""
        registration_page_service.close_all_registration_pages(project.uow, project.admin.id, project.assembly.id)

    def test_managing_the_team(self, project):
        newcomer = User(email="newcomer@example.com", global_role=GlobalRole.USER, password_hash="hash")
        project.uow.users.add(newcomer)

        grant_user_assembly_role(
            project.uow, newcomer.id, project.assembly.id, AssemblyRole.READ_ONLY, current_user=project.admin
        )

        assert any(role.assembly_id == project.assembly.id for role in newcomer.assembly_roles)

    def test_cancelling_a_task(self, project, task_runner):
        """Archiving waits only for writing tasks, so a reading one may still be running, and can be stopped.

        An unknown task is refused as unknown, which shows the permission check let the call through."""
        with pytest.raises(InvalidSelection, match="Task not found"):
            sortition.cancel_task(
                project.uow, project.admin.id, project.assembly.id, uuid.uuid4(), task_runner=task_runner
            )
