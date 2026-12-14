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
from opendlp.domain.value_objects import AssemblyRole, RespondentStatus
from opendlp.service_layer.assembly_service import create_assembly
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeStore, FakeUnitOfWork

HTMX = {"HX-Request": "true"}


def _url(assembly: Assembly) -> str:
    return f"/backoffice/project/{assembly.id}/clone"


def _others(fake_store: FakeStore, assembly: Assembly) -> list[Assembly]:
    with FakeUnitOfWork(store=fake_store) as uow:
        return [a.create_detached_copy() for a in uow.assemblies.all() if a.id != assembly.id]


def _checked(html: str, name: str) -> bool:
    [box] = re.findall(rf'<input[^>]*name="{name}"[^>]*>', html)
    return re.search(r"\schecked\b", box) is not None


def _post(client: FlaskClient, assembly: Assembly, **fields: str) -> object:
    data = {"shown": "1", "title": "", "targets": "1", "questions": "1", "registration": "1"}
    data.update(fields)
    return client.post(_url(assembly), data={k: v for k, v in data.items() if v != ""})


def _give_role(fake_store: FakeStore, user: User, assembly: Assembly, role: AssemblyRole) -> None:
    with FakeUnitOfWork(store=fake_store) as uow:
        assign_assembly_role(uow, user.id, assembly.id, role)


@pytest.fixture
def populated(fake_store: FakeStore, existing_assembly: Assembly) -> Assembly:
    """The existing project, with a target, a question and two respondents."""
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.target_categories.add(
            TargetCategory(
                assembly_id=existing_assembly.id, name="Region", values=[TargetValue(value="North", min=1, max=2)]
            )
        )
        uow.respondent_field_definitions.bulk_add([
            RespondentFieldDefinition(
                assembly_id=existing_assembly.id, field_key="region", label="Region", sort_order=1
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
        _give_role(fake_store, organiser_user, existing_assembly, AssemblyRole.READ_ONLY)

        html = logged_in_organiser.get(f"/backoffice/project/{existing_assembly.id}").get_data(as_text=True)

        assert f'href="{_url(existing_assembly)}"' in html

    def test_someone_who_cannot_create_a_project_does_not(
        self, logged_in_user: FlaskClient, fake_store: FakeStore, regular_user: User, existing_assembly: Assembly
    ) -> None:
        _give_role(fake_store, regular_user, existing_assembly, AssemblyRole.ASSEMBLY_MANAGER)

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

    def test_respondents_are_offered_unticked_with_their_count(
        self, logged_in_admin: FlaskClient, populated: Assembly
    ) -> None:
        html = logged_in_admin.get(_url(populated)).get_data(as_text=True)

        assert not _checked(html, "respondents")
        assert "2 respondents will be copied" in html
        assert 'name="confirm_no_personal_data"' not in html
        assert 'id="clone-respondents-warning"' not in html

    def test_respondents_are_not_offered_when_there_are_none(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        html = logged_in_admin.get(_url(existing_assembly)).get_data(as_text=True)

        assert 'name="respondents"' not in html

    def test_respondents_are_offered_to_a_team_member_who_may_see_them(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, organiser_user: User, populated: Assembly
    ) -> None:
        _give_role(fake_store, organiser_user, populated, AssemblyRole.READ_ONLY)

        html = logged_in_organiser.get(_url(populated)).get_data(as_text=True)

        assert 'name="respondents"' in html

    def test_respondents_are_not_offered_to_a_team_member_who_may_not_see_them(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, organiser_user: User, populated: Assembly
    ) -> None:
        _give_role(fake_store, organiser_user, populated, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

        html = logged_in_organiser.get(_url(populated)).get_data(as_text=True)

        assert 'name="respondents"' not in html


class TestTheFormsRules:
    """The form redrawn over htmx as a field changes."""

    def _redraw(self, client: FlaskClient, assembly: Assembly, changed: str, **fields: str) -> str:
        query = {"shown": "1", "title": "T", **fields}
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

    def test_ticking_respondents_warns_and_asks_for_the_confirmation(
        self, logged_in_admin: FlaskClient, populated: Assembly
    ) -> None:
        html = self._redraw(logged_in_admin, populated, "respondents", respondents="1")

        assert _checked(html, "questions")
        assert 'id="clone-respondents-warning"' in html
        assert "Only clone respondents that are made up, for training or a demo." in html
        assert 'name="confirm_no_personal_data"' in html
        assert 'name="preserve_respondent_status"' in html

    def test_unticking_the_questions_unticks_the_respondents(
        self, logged_in_admin: FlaskClient, populated: Assembly
    ) -> None:
        html = self._redraw(logged_in_admin, populated, "questions", respondents="1", confirm_no_personal_data="1")

        assert not _checked(html, "respondents")
        assert 'id="clone-respondents-warning"' not in html


class TestCloning:
    def test_a_clone_goes_to_the_copy_naming_what_was_copied(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        response = _post(logged_in_admin, populated, title="Climate 2027")

        [copy] = _others(fake_store, populated)
        assert response.status_code == 302
        assert response.headers["Location"].endswith(f"/backoffice/project/{copy.id}")
        assert copy.title == "Climate 2027"
        page = logged_in_admin.get(response.headers["Location"]).get_data(as_text=True)
        assert "Project cloned. Copied: 1 target, 1 registration question." in page

    def test_the_copy_keeps_the_question_dates_and_panel_size(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _post(logged_in_admin, existing_assembly)

        [copy] = _others(fake_store, existing_assembly)
        assert copy.question == existing_assembly.question
        assert copy.first_assembly_date == existing_assembly.first_assembly_date
        assert copy.number_to_select == existing_assembly.number_to_select

    def test_a_blank_title_takes_the_copy_title(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _post(logged_in_admin, existing_assembly)

        [copy] = _others(fake_store, existing_assembly)
        assert copy.title == "Existing Assembly (copy)"

    def test_respondents_with_the_confirmation(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        response = _post(logged_in_admin, populated, respondents="1", confirm_no_personal_data="1")

        [copy] = _others(fake_store, populated)
        assert response.status_code == 302
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(copy.id) == 2
        page = logged_in_admin.get(response.headers["Location"]).get_data(as_text=True)
        assert "2 respondents" in page

    def test_respondents_are_not_copied_unless_ticked(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        _post(logged_in_admin, populated)

        [copy] = _others(fake_store, populated)
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(copy.id) == 0

    def test_the_team(
        self,
        logged_in_admin: FlaskClient,
        fake_store: FakeStore,
        organiser_user: User,
        existing_assembly: Assembly,
    ) -> None:
        _give_role(fake_store, organiser_user, existing_assembly, AssemblyRole.CONFIRMATION_CALLER)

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

    def test_respondents_without_the_confirmation(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, populated: Assembly
    ) -> None:
        response = _post(logged_in_admin, populated, respondents="1")

        assert response.status_code == 422
        html = response.get_data(as_text=True)
        assert "Confirm that the respondents contain no real personal data" in html
        assert 'id="clone-respondents-warning"' in html
        assert _others(fake_store, populated) == []

    def test_respondents_posted_by_someone_who_may_not_see_them_are_left_out(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, organiser_user: User, populated: Assembly
    ) -> None:
        """The form never offers them, so they are dropped rather than refused."""
        _give_role(fake_store, organiser_user, populated, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

        _post(logged_in_organiser, populated, respondents="1", confirm_no_personal_data="1")

        [copy] = _others(fake_store, populated)
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(copy.id) == 0

    def test_unknown_project(self, logged_in_admin: FlaskClient) -> None:
        assert logged_in_admin.get(f"/backoffice/project/{uuid.uuid4()}/clone").status_code == 404
