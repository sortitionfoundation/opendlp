# ABOUTME: Component tests for cloning a project from its page, over a FakeUnitOfWork
# ABOUTME: The Clone project action's visibility, the form's defaults and rules, a clone, and each refusal on the form

import re
import uuid

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly import Assembly
from opendlp.domain.respondent_field_schema import RespondentFieldDefinition
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, ProjectType, RespondentStatus
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeStore, FakeUnitOfWork

HTMX = {"HX-Request": "true"}


def _url(assembly: Assembly) -> str:
    return f"/backoffice/project/{assembly.id}/clone"


def _set_type(fake_store: FakeStore, assembly: Assembly, project_type: ProjectType) -> None:
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.assemblies.get(assembly.id).project_type = project_type
        uow.commit()


def _others(fake_store: FakeStore, assembly: Assembly) -> list[Assembly]:
    with FakeUnitOfWork(store=fake_store) as uow:
        return [a.create_detached_copy() for a in uow.assemblies.all() if a.id != assembly.id]


def _checked(html: str, name: str) -> bool:
    [box] = re.findall(rf'<input[^>]*name="{name}"[^>]*>', html)
    return re.search(r"\schecked\b", box) is not None


def _chosen_type(html: str) -> str:
    radios = re.findall(r'<input[^>]*name="project_type"[^>]*>', html)
    [chosen] = [r for r in radios if re.search(r"\schecked\b", r)]
    return re.search(r'value="([^"]+)"', chosen).group(1)


def _post(client: FlaskClient, assembly: Assembly, **fields: str) -> object:
    data = {"shown": "1", "title": "", "project_type": "LIVE", "targets": "1", "questions": "1", "registration": "1"}
    data.update(fields)
    return client.post(_url(assembly), data={k: v for k, v in data.items() if v != ""})


@pytest.fixture
def populated(fake_store: FakeStore, existing_assembly: Assembly) -> Assembly:
    """The existing project, with a target, a question and two respondents."""
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.target_categories.add(
            TargetCategory(
                assembly_id=existing_assembly.id, name="Gender", values=[TargetValue(value="Female", min=1, max=2)]
            )
        )
        uow.respondent_field_definitions.bulk_add([
            RespondentFieldDefinition(
                assembly_id=existing_assembly.id, field_key="gender", label="Gender", sort_order=1
            )
        ])
        for external_id in ("a", "b"):
            uow.respondents.add(
                Respondent(
                    assembly_id=existing_assembly.id,
                    external_id=external_id,
                    selection_status=RespondentStatus.SELECTED,
                )
            )
        uow.commit()
    return existing_assembly


class TestTheAction:
    def test_an_admin_sees_it(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        html = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}").get_data(as_text=True)

        assert f'href="{_url(existing_assembly)}"' in html

    def test_an_organiser_on_the_team_sees_it(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, organiser_user: User, existing_assembly: Assembly
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, organiser_user.id, existing_assembly.id, AssemblyRole.READ_ONLY)

        html = logged_in_organiser.get(f"/backoffice/project/{existing_assembly.id}").get_data(as_text=True)

        assert f'href="{_url(existing_assembly)}"' in html

    def test_someone_who_cannot_create_a_project_does_not(
        self, logged_in_user: FlaskClient, fake_store: FakeStore, regular_user: User, existing_assembly: Assembly
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, regular_user.id, existing_assembly.id, AssemblyRole.ASSEMBLY_MANAGER)

        html = logged_in_user.get(f"/backoffice/project/{existing_assembly.id}").get_data(as_text=True)

        assert 'id="clone-project"' not in html
        assert logged_in_user.get(_url(existing_assembly)).status_code == 403

    def test_a_google_sheets_project_shows_it_disabled_with_the_reason(
        self, logged_in_admin: FlaskClient, assembly_with_gsheet: tuple
    ) -> None:
        assembly, _gsheet = assembly_with_gsheet

        html = logged_in_admin.get(f"/backoffice/project/{assembly.id}").get_data(as_text=True)

        [action] = re.findall(r'<button[^>]*id="clone-project"[^>]*>', html)
        assert "disabled" in action
        assert 'aria-describedby="clone-project-reason"' in action
        assert "A project that uses a Google Sheet cannot be cloned" in html

    def test_a_google_sheets_project_cannot_be_opened_for_cloning(
        self, logged_in_admin: FlaskClient, assembly_with_gsheet: tuple
    ) -> None:
        assembly, _gsheet = assembly_with_gsheet

        response = logged_in_admin.get(_url(assembly), follow_redirects=True)

        assert "A project that uses a Google Sheet cannot be cloned" in response.get_data(as_text=True)

    def test_an_organiser_who_cannot_see_the_project_is_refused(
        self, logged_in_organiser: FlaskClient, existing_assembly: Assembly
    ) -> None:
        assert logged_in_organiser.get(_url(existing_assembly)).status_code == 403


class TestTheFormsDefaults:
    @pytest.mark.parametrize(
        ("source_type", "chosen"),
        [(ProjectType.LIVE, "LIVE"), (ProjectType.TEMPLATE, "LIVE"), (ProjectType.DUMMY, "DUMMY")],
    )
    def test_the_type(
        self,
        logged_in_admin: FlaskClient,
        fake_store: FakeStore,
        existing_assembly: Assembly,
        source_type: ProjectType,
        chosen: str,
    ) -> None:
        _set_type(fake_store, existing_assembly, source_type)

        html = logged_in_admin.get(_url(existing_assembly)).get_data(as_text=True)

        assert _chosen_type(html) == chosen

    def test_a_demo_is_not_offered_as_a_template(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.DUMMY)

        html = logged_in_admin.get(_url(existing_assembly)).get_data(as_text=True)

        assert 'value="TEMPLATE"' not in html

    def test_the_title_and_parts(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        html = logged_in_admin.get(_url(existing_assembly)).get_data(as_text=True)

        assert 'value="Existing Assembly (copy)"' in html
        assert _checked(html, "targets")
        assert _checked(html, "questions")
        assert _checked(html, "registration")
        assert not _checked(html, "team")

    def test_the_title_skips_a_taken_copy_title(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, admin_user: User, existing_assembly: Assembly
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            create_assembly(uow, title="Existing Assembly (copy)", created_by_user_id=admin_user.id)
            uow.commit()

        html = logged_in_admin.get(_url(existing_assembly)).get_data(as_text=True)

        assert 'value="Existing Assembly (copy 2)"' in html

    def test_respondents_are_not_offered_from_a_live_project(
        self, logged_in_admin: FlaskClient, populated: Assembly
    ) -> None:
        html = logged_in_admin.get(_url(populated)).get_data(as_text=True)

        assert 'name="respondents"' not in html

    def test_respondents_are_offered_from_a_demo_with_their_count(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        _set_type(fake_store, populated, ProjectType.DUMMY)

        html = logged_in_admin.get(_url(populated)).get_data(as_text=True)

        assert not _checked(html, "respondents")
        assert "2 respondents will be copied" in html
        assert 'name="confirm_no_personal_data"' not in html


class TestTheFormsRules:
    """The form redrawn over htmx as a field changes."""

    def _redraw(self, client: FlaskClient, assembly: Assembly, changed: str, **fields: str) -> str:
        query = {"shown": "1", "title": "T", "project_type": "LIVE", **fields}
        headers = {**HTMX, "HX-Trigger-Name": changed}
        response = client.get(_url(assembly), query_string=query, headers=headers)
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "<html" not in html
        return html

    def test_unticking_the_questions_unticks_the_registration_pages(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        html = self._redraw(logged_in_admin, existing_assembly, "questions", targets="1", registration="1")

        assert not _checked(html, "questions")
        assert not _checked(html, "registration")

    def test_ticking_the_registration_pages_ticks_the_questions(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        html = self._redraw(logged_in_admin, existing_assembly, "registration", registration="1")

        assert _checked(html, "questions")
        assert _checked(html, "registration")

    def test_choosing_a_demo_offers_respondents_from_a_demo_only(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        assert 'name="respondents"' not in self._redraw(
            logged_in_admin, populated, "project_type", project_type="DUMMY"
        )

        _set_type(fake_store, populated, ProjectType.DUMMY)
        html = self._redraw(logged_in_admin, populated, "project_type", project_type="DUMMY")
        assert 'name="respondents"' in html

        html = self._redraw(logged_in_admin, populated, "project_type", project_type="LIVE", respondents="1")
        assert 'name="respondents"' not in html
        assert "Respondents are copied only into a demo or training project" in html

    def test_ticking_respondents_asks_for_the_confirmation(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        _set_type(fake_store, populated, ProjectType.DUMMY)

        html = self._redraw(logged_in_admin, populated, "respondents", project_type="DUMMY", respondents="1")

        assert _checked(html, "questions")
        assert 'name="confirm_no_personal_data"' in html
        assert 'name="preserve_respondent_status"' in html


class TestCloning:
    def test_a_clone_goes_to_the_copy_naming_what_was_copied(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        response = _post(logged_in_admin, populated, title="Climate 2027")

        [copy] = _others(fake_store, populated)
        assert response.status_code == 302
        assert response.headers["Location"].endswith(f"/backoffice/project/{copy.id}")
        assert copy.title == "Climate 2027"
        assert copy.project_type is ProjectType.LIVE
        page = logged_in_admin.get(response.headers["Location"]).get_data(as_text=True)
        assert "Project cloned. Copied: 1 target, 1 registration question." in page

    def test_a_blank_title_takes_the_copy_title(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _post(logged_in_admin, existing_assembly)

        [copy] = _others(fake_store, existing_assembly)
        assert copy.title == "Existing Assembly (copy)"

    def test_the_chosen_type(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _post(logged_in_admin, existing_assembly, project_type="TEMPLATE")

        [copy] = _others(fake_store, existing_assembly)
        assert copy.project_type is ProjectType.TEMPLATE

    def test_a_demo_with_its_respondents(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        _set_type(fake_store, populated, ProjectType.DUMMY)

        response = _post(
            logged_in_admin, populated, project_type="DUMMY", respondents="1", confirm_no_personal_data="1"
        )

        [copy] = _others(fake_store, populated)
        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(copy.id) == 2

    def test_the_team(
        self,
        logged_in_admin: FlaskClient,
        fake_store: FakeStore,
        organiser_user: User,
        existing_assembly: Assembly,
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            assign_assembly_role(uow, organiser_user.id, existing_assembly.id, AssemblyRole.CONFIRMATION_CALLER)

        _post(logged_in_admin, existing_assembly, team="1")

        [copy] = _others(fake_store, existing_assembly)
        with FakeUnitOfWork(store=fake_store) as uow:
            roles = {r.user_id: r.role for r in uow.user_assembly_roles.get_roles_for_assembly(copy.id)}
        assert roles[organiser_user.id] is AssemblyRole.CONFIRMATION_CALLER


class TestRefusals:
    def test_a_taken_title_is_shown_against_the_title(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        response = _post(logged_in_admin, existing_assembly, title="existing assembly")

        assert response.status_code == 422
        html = response.get_data(as_text=True)
        assert "You already have a project called existing assembly" in html
        assert 'id="clone-title-error"' in html
        assert _others(fake_store, existing_assembly) == []

    def test_parts_that_do_not_fit_together(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        response = _post(logged_in_admin, existing_assembly, questions="")

        assert response.status_code == 422
        html = response.get_data(as_text=True)
        assert 'id="clone-error"' in html
        assert "The registration form needs its questions" in html
        assert _others(fake_store, existing_assembly) == []

    def test_a_demo_as_a_template(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.DUMMY)

        response = _post(logged_in_admin, existing_assembly, project_type="TEMPLATE")

        # The form never offers it, so whatever is posted falls back to the default.
        assert response.status_code == 302
        [copy] = _others(fake_store, existing_assembly)
        assert copy.project_type is ProjectType.DUMMY

    def test_respondents_without_the_confirmation(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        _set_type(fake_store, populated, ProjectType.DUMMY)

        response = _post(logged_in_admin, populated, project_type="DUMMY", respondents="1")

        assert response.status_code == 422
        html = response.get_data(as_text=True)
        assert "Confirm that the respondents contain no real personal data" in html
        assert _others(fake_store, populated) == []

    def test_respondents_posted_from_a_live_project_are_left_out(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        """The form never offers them, so they are dropped rather than refused."""
        _post(logged_in_admin, populated, respondents="1", confirm_no_personal_data="1")

        [copy] = _others(fake_store, populated)
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(copy.id) == 0

    def test_unknown_project(self, logged_in_admin: FlaskClient) -> None:
        assert logged_in_admin.get(f"/backoffice/project/{uuid.uuid4()}/clone").status_code == 404
