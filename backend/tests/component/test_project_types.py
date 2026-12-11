# ABOUTME: Component tests for project types over a FakeUnitOfWork: creating one, changing it, and where it shows
# ABOUTME: The create dialog's choice, the details page's Type row, badges, the All projects filter, banners, publishing

import re

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageHtml, RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, ProjectType
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeStore, FakeUnitOfWork

READY_FORM = "<form>{{ csrf_form_element }}{{ form_action }}</form>"


def _set_type(fake_store: FakeStore, assembly: Assembly, project_type: ProjectType) -> None:
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.assemblies.get(assembly.id).project_type = project_type
        uow.commit()


def _type(fake_store: FakeStore, assembly: Assembly) -> ProjectType:
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.assemblies.get(assembly.id).project_type


def _details(client: FlaskClient, assembly: Assembly) -> str:
    return client.get(f"/backoffice/project/{assembly.id}").get_data(as_text=True)


def _ready_page(fake_store: FakeStore, assembly: Assembly, status: RegistrationPageStatus) -> RegistrationPage:
    page = RegistrationPage(assembly_id=assembly.id, url_slug="my-slug", status=status, name="English")
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.registration_pages.add(page)
        uow.registration_page_html_sources.add(RegistrationPageHtml(registration_page_id=page.id, form_html=READY_FORM))
        uow.commit()
    return page


def _page_status(fake_store: FakeStore, page: RegistrationPage) -> RegistrationPageStatus:
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.registration_pages.get(page.id).status


@pytest.fixture
def managed_by_organiser(fake_store: FakeStore, organiser_user: User, existing_assembly: Assembly) -> Assembly:
    with FakeUnitOfWork(store=fake_store) as uow:
        assign_assembly_role(uow, organiser_user.id, existing_assembly.id, AssemblyRole.ASSEMBLY_MANAGER)
    return existing_assembly


class TestCreatingAProject:
    def test_the_dialog_offers_the_three_types_with_live_chosen(self, logged_in_organiser: FlaskClient) -> None:
        html = logged_in_organiser.get("/backoffice/project/new", headers={"HX-Request": "true"}).get_data(as_text=True)

        radios = re.findall(r'<input[^>]*name="project_type"[^>]*>', html)
        assert [re.search(r'value="([^"]+)"', r).group(1) for r in radios] == ["LIVE", "TEMPLATE", "DUMMY"]
        assert "checked" in radios[0]
        assert "Demo or training" in html

    @pytest.mark.parametrize("project_type", list(ProjectType))
    def test_the_chosen_type_is_saved(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, project_type: ProjectType
    ) -> None:
        logged_in_organiser.post(
            "/backoffice/project/new/save",
            data={"title": "Typed project", "number_to_select": "0", "project_type": project_type.name},
            headers={"HX-Request": "true"},
        )

        with FakeUnitOfWork(store=fake_store) as uow:
            created = next(a for a in uow.assemblies.all() if a.title == "Typed project")
            assert created.project_type is project_type


class TestTheTypeRow:
    def test_an_admin_gets_a_dropdown(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        html = _details(logged_in_admin, existing_assembly)

        assert 'id="project-type-row"' in html
        assert 'id="project-type-select"' in html
        assert f'action="/backoffice/project/{existing_assembly.id}/type"' in html

    def test_a_manager_sees_the_badge_only(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, managed_by_organiser: Assembly
    ) -> None:
        _set_type(fake_store, managed_by_organiser, ProjectType.TEMPLATE)

        html = _details(logged_in_organiser, managed_by_organiser)

        row = html[html.index('id="project-type-row"') :][:1500]
        assert "Template" in row
        assert 'id="project-type-select"' not in html

    def test_an_admin_changes_it(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/type", data={"project_type": "TEMPLATE"}, follow_redirects=True
        )

        assert "Project type changed to Template" in response.get_data(as_text=True)
        assert _type(fake_store, existing_assembly) is ProjectType.TEMPLATE

    def test_a_refusal_comes_back_as_a_flash(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/type", data={"project_type": "DUMMY"}, follow_redirects=True
        )

        assert "A live project cannot become a demo or training project" in response.get_data(as_text=True)
        assert _type(fake_store, existing_assembly) is ProjectType.LIVE

    def test_a_published_page_stops_it_becoming_a_template(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _ready_page(fake_store, existing_assembly, RegistrationPageStatus.PUBLISHED)

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/type", data={"project_type": "TEMPLATE"}, follow_redirects=True
        )

        assert "Close or unpublish this project&#39;s registration pages" in response.get_data(as_text=True)
        assert _type(fake_store, existing_assembly) is ProjectType.LIVE

    def test_a_manager_cannot_post_it(
        self, logged_in_organiser: FlaskClient, fake_store: FakeStore, managed_by_organiser: Assembly
    ) -> None:
        response = logged_in_organiser.post(
            f"/backoffice/project/{managed_by_organiser.id}/type", data={"project_type": "TEMPLATE"}
        )

        assert response.status_code in (302, 403)
        assert _type(fake_store, managed_by_organiser) is ProjectType.LIVE


class TestWhereTheTypeShows:
    def test_a_card_shows_a_badge_for_a_template_or_a_demo_only(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        assert "Demo or training" not in logged_in_admin.get("/backoffice/dashboard").get_data(as_text=True)

        _set_type(fake_store, existing_assembly, ProjectType.DUMMY)

        assert "Demo or training" in logged_in_admin.get("/backoffice/dashboard").get_data(as_text=True)

    def test_the_all_projects_table_filters_by_type(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.assemblies.add(Assembly(title="A template", project_type=ProjectType.TEMPLATE))
            uow.commit()

        html = logged_in_admin.get("/admin/projects?type=template").get_data(as_text=True)

        assert "A template" in html
        assert existing_assembly.title not in html
        assert 'id="filter-type"' in html

    def test_a_demo_warns_on_its_pages(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.DUMMY)

        html = _details(logged_in_admin, existing_assembly)

        assert 'id="project-type-banner"' in html
        assert "don&#39;t use real personal data" in html or "don't use real personal data" in html

    def test_a_live_project_has_no_banner(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        assert 'id="project-type-banner"' not in _details(logged_in_admin, existing_assembly)


class TestPublishing:
    def _preview(self, client: FlaskClient, assembly: Assembly) -> str:
        return client.get(f"/backoffice/project/{assembly.id}/registration/my-slug?section=preview").get_data(
            as_text=True
        )

    def test_a_template_offers_no_publish(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)
        _ready_page(fake_store, existing_assembly, RegistrationPageStatus.TEST)

        body = self._preview(logged_in_admin, existing_assembly)

        assert 'value="publish"' not in body
        assert 'id="template-publish-note"' in body

    def test_a_template_post_is_refused(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)
        page = _ready_page(fake_store, existing_assembly, RegistrationPageStatus.TEST)

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/registration/my-slug/save",
            data={"action": "publish"},
            follow_redirects=True,
        )

        assert "templates never hold respondents" in response.get_data(as_text=True)
        assert _page_status(fake_store, page) is RegistrationPageStatus.TEST

    def test_a_demo_asks_to_confirm(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.DUMMY)
        _ready_page(fake_store, existing_assembly, RegistrationPageStatus.TEST)

        body = self._preview(logged_in_admin, existing_assembly)

        assert 'name="confirm_demo"' in body
        assert "will not collect real personal data" in body

    def test_a_demo_unconfirmed_is_refused_and_confirmed_goes_live(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.DUMMY)
        page = _ready_page(fake_store, existing_assembly, RegistrationPageStatus.TEST)
        save = f"/backoffice/project/{existing_assembly.id}/registration/my-slug/save"

        refused = logged_in_admin.post(save, data={"action": "publish"}, follow_redirects=True)
        assert "Confirm that its registration page will not collect real personal data" in refused.get_data(
            as_text=True
        )
        assert _page_status(fake_store, page) is RegistrationPageStatus.TEST

        logged_in_admin.post(save, data={"action": "publish", "confirm_demo": "1"})
        assert _page_status(fake_store, page) is RegistrationPageStatus.PUBLISHED

    def test_a_live_project_asks_nothing(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _ready_page(fake_store, existing_assembly, RegistrationPageStatus.TEST)

        assert 'name="confirm_demo"' not in self._preview(logged_in_admin, existing_assembly)


class TestATemplateRefusesRespondentsOnItsPages:
    def test_starting_a_selection_says_why(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.respondents.add(Respondent(assembly_id=existing_assembly.id, external_id="r1"))
            uow.commit()

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/selection/db/run", follow_redirects=True
        )

        assert "templates never hold respondents" in response.get_data(as_text=True)

    def test_the_selection_tab_offers_no_selection(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        """Running a selection is a permission a template withholds, so the buttons are not drawn."""
        url = f"/backoffice/project/{existing_assembly.id}/selection"
        body = logged_in_admin.get(url).get_data(as_text=True)
        assert "Run Selection" in body
        assert 'aria-describedby="replacement-step-hint"' in body

        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)
        body = logged_in_admin.get(url).get_data(as_text=True)

        assert "Run Selection" not in body
        assert "Run Test Selection" not in body
        assert 'aria-describedby="replacement-step-hint"' not in body

    def test_the_respondents_tab_offers_no_upload(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        url = f"/backoffice/project/{existing_assembly.id}/respondents"
        assert "Upload respondents" in logged_in_admin.get(url).get_data(as_text=True)

        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)

        assert "Upload respondents" not in logged_in_admin.get(url).get_data(as_text=True)

    def test_a_posted_upload_is_refused_saying_why(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        """The route's own permission check refuses before the upload is read."""
        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)

        response = logged_in_admin.post(
            f"/backoffice/project/{existing_assembly.id}/data-source/upload-respondents", follow_redirects=True
        )

        assert "templates never hold respondents" in response.get_data(as_text=True)
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.count_by_assembly_id(existing_assembly.id) == 0

    def test_the_selection_settings_stay_open(
        self, logged_in_admin: FlaskClient, fake_store: FakeStore, existing_assembly: Assembly
    ) -> None:
        """A template's selection settings are copied into the projects cloned from it."""
        _set_type(fake_store, existing_assembly, ProjectType.TEMPLATE)

        body = logged_in_admin.get(f"/backoffice/project/{existing_assembly.id}/selection").get_data(as_text=True)
        dialog = logged_in_admin.get(
            f"/backoffice/project/{existing_assembly.id}/data/csv/settings", headers={"HX-Request": "true"}
        )

        assert 'data-focus-id="selection-settings-cog"' in body
        assert dialog.status_code == 200
