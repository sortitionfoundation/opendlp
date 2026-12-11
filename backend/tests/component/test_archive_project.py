# ABOUTME: Component tests for archiving and unarchiving a project, over a FakeUnitOfWork
# ABOUTME: Covers the Status row's pencil, the routes, the banner, the cards' menu and the Archived view of Your projects

import re
import uuid

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly import Assembly
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import AssemblyRole, AssemblyStatus, RespondentStatus
from opendlp.service_layer.assembly_service import archive_assembly
from opendlp.service_layer.registration_page_service import create_registration_page_with_slugs
from opendlp.service_layer.respondent_field_schema_service import initialise_empty_schema
from opendlp.service_layer.respondent_service import create_respondent
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeStore, FakeUnitOfWork


def _details(assembly: Assembly) -> str:
    return f"/backoffice/project/{assembly.id}"


def _status_row(html: str) -> str:
    """The Status row's value: the badge, and the pencil and its dialog when offered."""
    start = html.index(">Status</dt>")
    return html[start : html.index("</dd>", start)]


def _button_tags(html: str, label: str) -> list[str]:
    """The opening tag of every button whose text is the label."""
    return re.findall(rf"<button[^>]*>\s*<span>{re.escape(label)}</span>", html)


def _pencil(row: str) -> str:
    """The opening tag of the Status row's pencil, or "" when there is none."""
    match = re.search(r'<button[^>]*id="change-status-button"[^>]*>', row)
    return match.group(0) if match else ""


def _tick(row: str) -> str:
    """The opening tag of the Status row's tick, which confirms a changed status."""
    match = re.search(r'<button[^>]*aria-label="Save status"[^>]*>', row)
    return match.group(0) if match else ""


def _stored(fake_store: FakeStore, assembly: Assembly) -> Assembly:
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.assemblies.get(assembly.id).create_detached_copy()


def _set_status(fake_store: FakeStore, assembly: Assembly, status: AssemblyStatus) -> None:
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.assemblies.get(assembly.id).status = status
        uow.commit()


def _seed_page(
    fake_store: FakeStore, assembly: Assembly, name: str, status: RegistrationPageStatus
) -> RegistrationPage:
    page = RegistrationPage(assembly_id=assembly.id, name=name, url_slug=name.lower().replace(" ", "-"), status=status)
    with FakeUnitOfWork(store=fake_store) as uow:
        uow.registration_pages.add(page)
        uow.commit()
    return page


def _page_status(fake_store: FakeStore, page: RegistrationPage) -> RegistrationPageStatus:
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.registration_pages.get(page.id).status


def _force_field(row: str) -> str:
    """The tag of the dialog's force field, or "" when it has none."""
    match = re.search(r'<input[^>]*name="force"[^>]*>', row)
    return match.group(0) if match else ""


def _with_role(fake_store: FakeStore, client: FlaskClient, user, assembly: Assembly, role: AssemblyRole):
    with FakeUnitOfWork(store=fake_store) as uow:
        assign_assembly_role(uow, user.id, assembly.id, role)
    return client


@pytest.fixture
def manager(fake_store: FakeStore, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly):
    """The regular user, signed in, managing the project alongside its creator."""
    return _with_role(fake_store, logged_in_user, regular_user, existing_assembly, AssemblyRole.ASSEMBLY_MANAGER)


@pytest.fixture
def reader(fake_store: FakeStore, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly):
    """The regular user, signed in, with a read-only role on the project."""
    return _with_role(fake_store, logged_in_user, regular_user, existing_assembly, AssemblyRole.READ_ONLY)


class TestStatusRow:
    @pytest.mark.parametrize("who", ["logged_in_admin", "manager"])
    def test_an_admin_and_a_manager_get_the_pencil_and_the_archive_confirmation(
        self, request, who: str, existing_assembly: Assembly
    ) -> None:
        client: FlaskClient = request.getfixturevalue(who)

        row = _status_row(client.get(_details(existing_assembly)).data.decode())

        # The pencil opens the row as the rows above it open: a status dropdown,
        # with a tick that takes a change to its confirmation and an X.
        opener = _pencil(row)
        assert 'aria-label="Change status"' in opener
        assert 'x-ref="edit"' in opener
        assert '@click="startEditing()"' in opener
        assert "disabled" not in opener
        assert 'x-data="statusEdit"' in row
        assert 'data-status="active"' in row
        assert 'aria-haspopup="menu"' in row
        assert 'aria-label="Status"' in row
        items = re.findall(r'<button[^>]*role="menuitemradio"[^>]*>.*?</button>', row, re.DOTALL)
        assert [re.search(r">(\w+)</strong>", item).group(1) for item in items] == ["Active", "Archived"]
        assert "@click=\"choose('archived')\"" in items[1]
        assert 'aria-haspopup="dialog"' in _tick(row)
        assert '@click="save()"' in _tick(row)
        assert 'aria-label="Cancel changing status"' in row
        [confirm] = _button_tags(row, "Archive project")
        # Archiving can be undone, so it is the primary and takes the focus.
        assert 'type="submit"' in confirm
        assert "btn--primary" in confirm
        assert 'x-ref="initialFocus"' in confirm
        assert f'action="{_details(existing_assembly)}/archive"' in row
        assert 'name="csrf_token"' in row
        assert "Archive this project?" in row
        assert "It will no longer appear in project lists." in row
        assert "Nothing is deleted, and you can unarchive it at any time." in row
        [keep] = _button_tags(row, "Keep it active")
        assert "btn--secondary" in keep
        assert 'x-ref="initialFocus"' not in keep
        assert row.index("Keep it active") < row.index('type="submit"')
        # With nothing published there is nothing more to close.
        assert _force_field(row) == ""
        assert "published registration page" not in row

    @pytest.mark.parametrize("role", [AssemblyRole.READ_ONLY, AssemblyRole.CONFIRMATION_CALLER])
    def test_other_team_members_get_the_status_alone(
        self, fake_store: FakeStore, logged_in_user: FlaskClient, regular_user, existing_assembly: Assembly, role
    ) -> None:
        client = _with_role(fake_store, logged_in_user, regular_user, existing_assembly, role)

        row = _status_row(client.get(_details(existing_assembly)).data.decode())

        assert "Active" in row
        assert _pencil(row) == ""
        assert "Archive project" not in row
        assert "/archive" not in row

    def test_a_published_page_is_closed_with_the_project_without_being_named(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _seed_page(fake_store, existing_assembly, "English", RegistrationPageStatus.PUBLISHED)

        row = _status_row(logged_in_admin.get(_details(existing_assembly)).data.decode())

        # The tick opens the confirmation, as it does with nothing published.
        assert "disabled" not in _pencil(row)
        assert 'aria-haspopup="dialog"' in _tick(row)
        assert not _button_tags(row, "Archive project")
        assert f'action="{_details(existing_assembly)}/archive"' in row
        # The form posts force=1, and the dialog says what that does.
        force = _force_field(row)
        assert 'type="hidden"' in force
        assert 'value="1"' in force
        assert 'id="archive-project-dialog-closes-pages"' in row
        assert (
            "Archiving will also close its published registration page, so it stops taking new registrations."
        ) in row
        assert "English" not in row
        # The action says it closes the page, is red for it, and takes the focus.
        [confirm] = _button_tags(row, "Close page and archive")
        assert 'type="submit"' in confirm
        assert "btn--danger" in confirm
        assert 'x-ref="initialFocus"' in confirm
        assert 'aria-describedby="archive-project-dialog-closes-pages"' in confirm
        assert ":disabled" not in confirm
        assert _button_tags(row, "Keep it active")

    def test_several_published_pages_are_counted_and_no_other_page_is(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _seed_page(fake_store, existing_assembly, "English", RegistrationPageStatus.PUBLISHED)
        _seed_page(fake_store, existing_assembly, "Welsh", RegistrationPageStatus.PUBLISHED)
        _seed_page(fake_store, existing_assembly, "Gaelic", RegistrationPageStatus.PUBLISHED)
        _seed_page(fake_store, existing_assembly, "Draft", RegistrationPageStatus.TEST)
        _seed_page(fake_store, existing_assembly, "Last year", RegistrationPageStatus.CLOSED)

        row = _status_row(logged_in_admin.get(_details(existing_assembly)).data.decode())

        assert (
            "Archiving will also close the 3 published registration pages, so they stop taking new registrations."
        ) in row
        assert _button_tags(row, "Close pages and archive")
        for name in ["English", "Welsh", "Gaelic", "Draft", "Last year"]:
            assert name not in row

    @pytest.mark.parametrize("status", [RegistrationPageStatus.TEST, RegistrationPageStatus.CLOSED])
    def test_test_and_closed_pages_ask_for_no_box(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, existing_assembly: Assembly, status
    ) -> None:
        _seed_page(fake_store, existing_assembly, "English", status)

        row = _status_row(logged_in_admin.get(_details(existing_assembly)).data.decode())

        [confirm] = _button_tags(row, "Archive project")
        assert f'action="{_details(existing_assembly)}/archive"' in row
        assert _force_field(row) == ""
        assert "published registration page" not in row
        assert "btn--primary" in confirm

    def test_an_active_project_reads_active_on_a_green_badge_with_a_dot(
        self, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        row = _status_row(logged_in_admin.get(_details(existing_assembly)).data.decode())

        badge = re.search(r"<strong[^>]*>.*?</strong>", row, re.DOTALL).group(0)
        assert badge.endswith(">Active</strong>")
        assert "rounded-full" in badge
        assert "var(--color-success-background)" in badge
        assert "border: 1px solid var(--color-success-border)" in badge
        assert 'aria-hidden="true"' in badge
        # The pencil comes after the badge, at the end of the row.
        assert row.index(">Active</strong>") < row.index('id="change-status-button"')

    def test_an_archived_project_reads_archived_in_grey_and_the_pencil_unarchives(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        row = _status_row(logged_in_admin.get(_details(existing_assembly)).data.decode())

        # At rest the row reads Archived in grey; the dropdown starts on it.
        badge = re.search(r"<strong[^>]*>.*?</strong>", row, re.DOTALL).group(0)
        assert badge.endswith(">Archived</strong>")
        assert "var(--color-subtle-background-panels)" in badge
        assert 'data-status="archived"' in row
        assert "Archive project" not in row
        assert 'aria-label="Change status"' in _pencil(row)
        assert "Unarchive this project?" in row
        assert f'action="{_details(existing_assembly)}/unarchive"' in row
        [confirm] = _button_tags(row, "Unarchive project")
        assert 'type="submit"' in confirm
        assert "btn--primary" in confirm
        assert 'x-ref="initialFocus"' in confirm
        [keep] = _button_tags(row, "Keep it archived")
        assert "btn--secondary" in keep
        assert 'name="return_to"' not in row

    def test_a_reader_of_an_archived_project_gets_no_pencil(
        self, fake_store: FakeStore, reader: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        row = _status_row(reader.get(_details(existing_assembly)).data.decode())

        assert ">Archived</strong>" in row
        assert _pencil(row) == ""
        assert "/unarchive" not in row


class TestArchiveRoute:
    def test_a_manager_archives_the_project(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        response = manager.post(f"{_details(existing_assembly)}/archive", follow_redirects=True)

        assert response.request.path == _details(existing_assembly)
        html = response.data.decode()
        assert "Project archived" in html
        assert "Project archived, and" not in html
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ARCHIVED

    def test_force_closes_the_published_pages_and_archives_the_project(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        english = _seed_page(fake_store, existing_assembly, "English", RegistrationPageStatus.PUBLISHED)
        draft = _seed_page(fake_store, existing_assembly, "Draft", RegistrationPageStatus.TEST)

        response = manager.post(f"{_details(existing_assembly)}/archive", data={"force": "1"}, follow_redirects=True)

        assert response.request.path == _details(existing_assembly)
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ARCHIVED
        assert _page_status(fake_store, english) == RegistrationPageStatus.CLOSED
        assert _page_status(fake_store, draft) == RegistrationPageStatus.CLOSED

    @pytest.mark.parametrize(
        ("published", "message"),
        [
            (["English"], "Project archived, and its published registration page closed"),
            (["English", "Welsh"], "Project archived, and its published registration pages closed"),
        ],
    )
    def test_the_flash_says_whether_force_closed_one_page_or_several(
        self,
        fake_store: FakeStore,
        manager: FlaskClient,
        existing_assembly: Assembly,
        published: list[str],
        message: str,
    ) -> None:
        pages = [
            _seed_page(fake_store, existing_assembly, name, RegistrationPageStatus.PUBLISHED) for name in published
        ]

        response = manager.post(f"{_details(existing_assembly)}/archive", data={"force": "1"}, follow_redirects=True)

        html = response.data.decode()
        assert message in html
        assert html.count("Project archived, and its published registration") == 1
        assert [_page_status(fake_store, page) for page in pages] == [RegistrationPageStatus.CLOSED] * len(pages)

    def test_force_with_nothing_published_says_only_that_the_project_is_archived(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _seed_page(fake_store, existing_assembly, "Draft", RegistrationPageStatus.TEST)

        response = manager.post(f"{_details(existing_assembly)}/archive", data={"force": "1"}, follow_redirects=True)

        html = response.data.decode()
        assert "Project archived" in html
        assert "Project archived, and" not in html
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ARCHIVED

    def test_force_does_not_get_a_reader_past_the_refusal(
        self, fake_store: FakeStore, reader: FlaskClient, existing_assembly: Assembly
    ) -> None:
        english = _seed_page(fake_store, existing_assembly, "English", RegistrationPageStatus.PUBLISHED)

        response = reader.post(f"{_details(existing_assembly)}/archive", data={"force": "1"}, follow_redirects=True)

        assert "You don&#39;t have permission to do this." in response.data.decode()
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ACTIVE
        assert _page_status(fake_store, english) == RegistrationPageStatus.PUBLISHED

    def test_it_redirects_to_the_project(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        response = logged_in_admin.post(f"{_details(existing_assembly)}/archive")

        assert response.status_code == 302
        assert response.location == _details(existing_assembly)

    def test_a_reader_is_refused(self, fake_store: FakeStore, reader: FlaskClient, existing_assembly: Assembly) -> None:
        response = reader.post(f"{_details(existing_assembly)}/archive", follow_redirects=True)

        assert response.request.path == _details(existing_assembly)
        assert "You don&#39;t have permission to do this." in response.data.decode()
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ACTIVE

    def test_without_force_a_published_page_is_refused_by_name(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, existing_assembly: Assembly
    ) -> None:
        welsh = _seed_page(fake_store, existing_assembly, "Welsh", RegistrationPageStatus.PUBLISHED)

        # A form drawn before the page was published posts no force.
        response = logged_in_admin.post(f"{_details(existing_assembly)}/archive", follow_redirects=True)

        assert response.request.path == _details(existing_assembly)
        assert (
            "The registration page &#39;Welsh&#39; is published. Close it before archiving this project."
            in response.data.decode()
        )
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ACTIVE
        assert _page_status(fake_store, welsh) == RegistrationPageStatus.PUBLISHED

    def test_an_unknown_project_goes_back_to_your_projects(self, logged_in_admin: FlaskClient) -> None:
        response = logged_in_admin.post(
            "/backoffice/project/00000000-0000-0000-0000-000000000000/archive", follow_redirects=True
        )

        assert response.request.path == "/backoffice/dashboard"
        assert "Project not found" in response.data.decode()

    def test_it_needs_a_sign_in(self, client: FlaskClient, existing_assembly: Assembly) -> None:
        response = client.post(f"{_details(existing_assembly)}/archive")

        assert response.status_code == 302
        assert "/auth/login" in response.location


class TestUnarchiveRoute:
    def test_a_manager_unarchives_the_project(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        response = manager.post(f"{_details(existing_assembly)}/unarchive", follow_redirects=True)

        assert response.request.path == _details(existing_assembly)
        assert "Project unarchived" in response.data.decode()
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ACTIVE

    def test_a_reader_is_refused(self, fake_store: FakeStore, reader: FlaskClient, existing_assembly: Assembly) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        response = reader.post(f"{_details(existing_assembly)}/unarchive", follow_redirects=True)

        assert response.request.path == _details(existing_assembly)
        assert "You don&#39;t have permission to do this." in response.data.decode()
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ARCHIVED

    def test_an_unknown_project_goes_back_to_your_projects(self, logged_in_admin: FlaskClient) -> None:
        response = logged_in_admin.post(
            "/backoffice/project/00000000-0000-0000-0000-000000000000/unarchive", follow_redirects=True
        )

        assert response.request.path == "/backoffice/dashboard"
        assert "Project not found" in response.data.decode()


# Every page that renders the project tabs. "{editor}" is the registration
# editor, which opens on the page the archived_project fixture gives the project.
PROJECT_TABS = [
    "",
    "/dashboard",
    "/targets",
    "/registration",
    "/registration/{editor}",
    "/respondent-schema",
    "/target-sources",
    "/respondents",
    "/selection",
]


@pytest.fixture
def archived_project(fake_store: FakeStore, admin_user, existing_assembly: Assembly) -> tuple[Assembly, str]:
    """The existing project, archived, and the url_slug of a registration page it has."""
    with FakeUnitOfWork(store=fake_store) as uow:
        page = create_registration_page_with_slugs(uow, admin_user.id, existing_assembly.id, name="English")
    _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)
    return existing_assembly, page.url_slug


def _tab_url(project: tuple[Assembly, str], tab: str) -> str:
    assembly, url_slug = project
    return _details(assembly) + tab.format(editor=url_slug)


class TestArchivedBanner:
    @pytest.mark.parametrize("tab", PROJECT_TABS)
    def test_a_manager_sees_it_with_the_unarchive_button_on_every_tab(
        self, manager: FlaskClient, archived_project: tuple[Assembly, str], tab: str
    ) -> None:
        response = manager.get(_tab_url(archived_project, tab))

        assert response.status_code == 200
        html = response.data.decode()
        assert html.count('id="archived-banner"') == 1
        assert "This project is archived. It doesn't appear in project lists." in html
        assert f'action="{_details(archived_project[0])}/unarchive"' in html
        assert _button_tags(html, "Unarchive project")

    @pytest.mark.parametrize("tab", PROJECT_TABS)
    def test_a_reader_sees_it_without_the_button(
        self, reader: FlaskClient, archived_project: tuple[Assembly, str], tab: str
    ) -> None:
        response = reader.get(_tab_url(archived_project, tab))

        assert response.status_code == 200
        html = response.data.decode()
        assert html.count('id="archived-banner"') == 1
        assert "/unarchive" not in html
        assert "Unarchive project" not in html

    def test_it_is_information_not_a_warning(
        self, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        html = manager.get(_details(archived_project[0])).data.decode()

        banner_start = html.rindex("<div", 0, html.index('id="archived-banner"'))
        banner_tag = html[banner_start : html.index(">", banner_start)]
        assert "var(--color-info-100)" in banner_tag
        assert "var(--color-warning-100)" not in banner_tag

    @pytest.mark.parametrize("tab", ["", "/targets", "/registration", "/respondents", "/selection"])
    def test_an_active_project_has_none(self, manager: FlaskClient, existing_assembly: Assembly, tab: str) -> None:
        html = manager.get(f"{_details(existing_assembly)}{tab}").data.decode()

        assert "archived-banner" not in html
        assert "This project is archived." not in html


OLD_ARCHIVED_PAGE = "/backoffice/projects/archived"
DASHBOARD = "/backoffice/dashboard"
ARCHIVED_VIEW = "/backoffice/dashboard?show=archived"


def _project(fake_store: FakeStore, title: str, status: AssemblyStatus = AssemblyStatus.ARCHIVED) -> Assembly:
    with FakeUnitOfWork(store=fake_store) as uow:
        assembly = Assembly(title=title, question=f"What is {title} for?", status=status)
        uow.assemblies.add(assembly)
        uow.commit()
        return assembly.create_detached_copy()


def _card(html: str, assembly: Assembly) -> str:
    """One project's card, from its opening tag to the next card or the end of the list."""
    start = html.index(f'id="assembly-{assembly.id}"')
    end = html.find('id="assembly-', start + 1)
    return html[start : end if end != -1 else html.index("</section>", start)]


def _toggle(html: str) -> str:
    start = html.index('id="projects-view-toggle"')
    return html[start : html.index("</nav>", start)]


class TestArchivedView:
    def test_an_admin_sees_their_own_archived_projects_and_no_active_one(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        jury = _project(fake_store, "Climate Jury")
        panel = _project(fake_store, "Health Panel")
        someone_elses = _project(fake_store, "Water Forum")
        active = _project(fake_store, "Transport Assembly", status=AssemblyStatus.ACTIVE)
        for project in (jury, panel, active):
            _with_role(fake_store, logged_in_admin, admin_user, project, AssemblyRole.ASSEMBLY_MANAGER)

        response = logged_in_admin.get(ARCHIVED_VIEW)

        assert response.status_code == 200
        html = response.data.decode()
        assert f'href="{_details(jury)}"' in html
        assert f'href="{_details(panel)}"' in html
        # Every archived project is under All projects; this view is the admin's own.
        assert f'id="assembly-{someone_elses.id}"' not in html
        assert f'id="assembly-{active.id}"' not in html
        # Each card shows the project's status.
        assert html.count(">Archived</strong>") == 2

    def test_anyone_else_sees_only_their_own(
        self, fake_store: FakeStore, logged_in_user: FlaskClient, regular_user
    ) -> None:
        theirs = _project(fake_store, "Climate Jury")
        someone_elses = _project(fake_store, "Health Panel")
        _with_role(fake_store, logged_in_user, regular_user, theirs, AssemblyRole.READ_ONLY)

        html = logged_in_user.get(ARCHIVED_VIEW).data.decode()

        assert f'id="assembly-{theirs.id}"' in html
        assert f'id="assembly-{someone_elses.id}"' not in html

    def test_with_nothing_archived_it_says_so(self, logged_in_admin: FlaskClient, existing_assembly: Assembly) -> None:
        html = logged_in_admin.get(ARCHIVED_VIEW).data.decode()

        assert 'id="no-archived-projects-card"' in html
        assert "No archived projects" in html
        assert 'id="no-assemblies-card"' not in html
        assert f'id="assembly-{existing_assembly.id}"' not in html

    def test_an_unexpected_error_still_renders_the_page(
        self, monkeypatch: pytest.MonkeyPatch, logged_in_admin: FlaskClient
    ) -> None:
        def broken(*_args, **_kwargs):
            raise RuntimeError("the database went away")

        monkeypatch.setattr("opendlp.entrypoints.blueprints.backoffice.list_your_projects", broken)

        response = logged_in_admin.get(ARCHIVED_VIEW)

        assert response.status_code == 500
        assert "No archived projects" in response.data.decode()


class TestTheToggle:
    def test_the_active_view_selects_active(self, logged_in_user: FlaskClient) -> None:
        toggle = _toggle(logged_in_user.get(DASHBOARD).data.decode())

        assert 'aria-label="Show projects"' in toggle
        links = re.findall(r"<a [^>]*>[^<]*</a>", toggle)
        assert len(links) == 2
        [active, archived] = links
        assert f'href="{DASHBOARD}"' in active
        assert 'aria-current="page"' in active
        assert active.endswith(">Active</a>")
        assert 'href="/backoffice/dashboard?show=archived"' in archived
        assert "aria-current" not in archived
        assert archived.endswith(">Archived</a>")

    def test_the_archived_view_selects_archived(self, logged_in_user: FlaskClient) -> None:
        toggle = _toggle(logged_in_user.get(ARCHIVED_VIEW).data.decode())

        [active, archived] = re.findall(r"<a [^>]*>[^<]*</a>", toggle)
        assert "aria-current" not in active
        assert 'aria-current="page"' in archived

    def test_an_unknown_view_is_the_active_one(self, logged_in_user: FlaskClient) -> None:
        toggle = _toggle(logged_in_user.get(f"{DASHBOARD}?show=everything").data.decode())

        [active, _archived] = re.findall(r"<a [^>]*>[^<]*</a>", toggle)
        assert 'aria-current="page"' in active

    def test_the_archived_projects_button_is_gone(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get(DASHBOARD).data.decode()

        assert "/backoffice/projects/archived" not in html
        assert ">Archived projects<" not in html
        # The other buttons stay.
        assert 'href="/admin/projects"' in html
        assert "Create project" in html


class TestTheOldArchivedAddress:
    def test_it_redirects_to_the_archived_view(self, logged_in_user: FlaskClient) -> None:
        response = logged_in_user.get(OLD_ARCHIVED_PAGE)

        assert response.status_code == 301
        assert response.location == ARCHIVED_VIEW

    def test_it_keeps_the_query_string(self, logged_in_user: FlaskClient) -> None:
        response = logged_in_user.get(f"{OLD_ARCHIVED_PAGE}?utm=mail&page=2")

        assert response.status_code == 301
        assert response.location.startswith("/backoffice/dashboard?")
        query = response.location.split("?", 1)[1].split("&")
        assert sorted(query) == ["page=2", "show=archived", "utm=mail"]

    def test_a_visitor_still_needs_to_sign_in(self, client: FlaskClient) -> None:
        response = client.get(OLD_ARCHIVED_PAGE, follow_redirects=False)
        assert response.status_code == 301

        response = client.get(response.location)

        assert response.status_code == 302
        assert "/auth/login" in response.location


class TestYourProjects:
    def test_an_archived_project_leaves_it(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        archived = _project(fake_store, "Climate Jury")
        active = _project(fake_store, "Health Panel", status=AssemblyStatus.ACTIVE)
        for project in (archived, active):
            _with_role(fake_store, logged_in_admin, admin_user, project, AssemblyRole.ASSEMBLY_MANAGER)

        html = logged_in_admin.get(DASHBOARD).data.decode()

        assert f'id="assembly-{active.id}"' in html
        assert f'id="assembly-{archived.id}"' not in html
        assert ">Active</strong>" not in html


class TestProjectCard:
    def test_the_title_is_the_cards_only_link(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        project = _project(fake_store, "Health Panel", status=AssemblyStatus.ACTIVE)
        _with_role(fake_store, logged_in_admin, admin_user, project, AssemblyRole.ASSEMBLY_MANAGER)

        card = _card(logged_in_admin.get(DASHBOARD).data.decode(), project)

        assert card.count("<a ") == 1
        assert f'<a href="{_details(project)}"' in card
        assert 'class="project-card__link">Health Panel</a>' in card
        # The card is a container, not a link, so the menu button may sit on it.
        assert card.startswith(f'id="assembly-{project.id}"')
        assert "project-card" in card

    def test_a_manager_gets_the_menu_with_archive(
        self, fake_store: FakeStore, logged_in_user: FlaskClient, regular_user
    ) -> None:
        project = _project(fake_store, "Health Panel", status=AssemblyStatus.ACTIVE)
        _with_role(fake_store, logged_in_user, regular_user, project, AssemblyRole.ASSEMBLY_MANAGER)

        card = _card(logged_in_user.get(DASHBOARD).data.decode(), project)

        toggle = re.search(r'<button[^>]*aria-haspopup="menu"[^>]*>', card).group(0)
        assert 'aria-label="Actions for Health Panel"' in toggle
        assert 'class="icon-button"' in toggle
        assert 'x-data="projectRow"' in card
        [item] = re.findall(r'<button[^>]*role="menuitem"[^>]*>[^<]*</button>', card)
        assert item.endswith(">Archive project</button>")
        assert 'aria-haspopup="dialog"' in item
        assert '@click="openArchive()"' in item
        # The menu comes after the title, so Tab reaches the title first.
        assert card.index("project-card__link") < card.index('aria-haspopup="menu"')
        # The confirmation is the project page's, and comes back to Your projects.
        assert "Archive this project?" in card
        assert f'action="{_details(project)}/archive"' in card
        assert '<input type="hidden" name="return_to" value="dashboard" />' in card
        assert '<input type="hidden" name="return_query" value="" />' in card
        assert 'id="archive-dialog-' in card

    def test_the_menus_confirmation_counts_the_published_pages(
        self, fake_store: FakeStore, logged_in_user: FlaskClient, regular_user
    ) -> None:
        project = _project(fake_store, "Health Panel", status=AssemblyStatus.ACTIVE)
        _with_role(fake_store, logged_in_user, regular_user, project, AssemblyRole.ASSEMBLY_MANAGER)
        _seed_page(fake_store, project, "English", RegistrationPageStatus.PUBLISHED)
        _seed_page(fake_store, project, "Welsh", RegistrationPageStatus.PUBLISHED)

        card = _card(logged_in_user.get(DASHBOARD).data.decode(), project)

        assert 'value="1"' in _force_field(card)
        assert "Archiving will also close the 2 published registration pages" in card

    @pytest.mark.parametrize("role", [AssemblyRole.READ_ONLY, AssemblyRole.CONFIRMATION_CALLER])
    def test_other_team_members_get_no_menu(
        self, fake_store: FakeStore, logged_in_user: FlaskClient, regular_user, role
    ) -> None:
        project = _project(fake_store, "Health Panel", status=AssemblyStatus.ACTIVE)
        _with_role(fake_store, logged_in_user, regular_user, project, role)

        card = _card(logged_in_user.get(DASHBOARD).data.decode(), project)

        assert 'aria-haspopup="menu"' not in card
        assert "Archive project" not in card
        assert "x-data" not in card

    def test_an_archived_card_offers_unarchive(
        self, fake_store: FakeStore, logged_in_user: FlaskClient, regular_user
    ) -> None:
        project = _project(fake_store, "Climate Jury")
        _with_role(fake_store, logged_in_user, regular_user, project, AssemblyRole.ASSEMBLY_MANAGER)

        card = _card(logged_in_user.get(ARCHIVED_VIEW).data.decode(), project)

        [item] = re.findall(r'<button[^>]*role="menuitem"[^>]*>[^<]*</button>', card)
        assert item.endswith(">Unarchive project</button>")
        assert '@click="openUnarchive()"' in item
        assert "Unarchive this project?" in card
        assert f'action="{_details(project)}/unarchive"' in card
        assert '<input type="hidden" name="return_to" value="dashboard" />' in card
        assert '<input type="hidden" name="return_query" value="show=archived" />' in card
        assert "Archive this project?" not in card


class TestActionsFromACardComeBack:
    def test_archiving_comes_back_to_the_active_view(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        response = manager.post(
            f"{_details(existing_assembly)}/archive",
            data={"return_to": "dashboard", "return_query": ""},
            follow_redirects=True,
        )

        assert response.request.path == DASHBOARD
        assert response.request.query_string == b""
        html = response.data.decode()
        assert "Project archived" in html
        assert f'id="assembly-{existing_assembly.id}"' not in html
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ARCHIVED

    def test_unarchiving_comes_back_to_the_archived_view(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        response = manager.post(
            f"{_details(existing_assembly)}/unarchive",
            data={"return_to": "dashboard", "return_query": "show=archived"},
        )

        assert response.status_code == 302
        assert response.location == ARCHIVED_VIEW
        assert _stored(fake_store, existing_assembly).status == AssemblyStatus.ACTIVE

    def test_an_unknown_view_comes_back_to_the_active_one(
        self, manager: FlaskClient, existing_assembly: Assembly
    ) -> None:
        response = manager.post(
            f"{_details(existing_assembly)}/archive",
            data={"return_to": "dashboard", "return_query": "show=https://example.com"},
        )

        assert response.location == DASHBOARD

    def test_a_refusal_comes_back_too(self, fake_store: FakeStore, reader: FlaskClient, existing_assembly: Assembly):
        response = reader.post(
            f"{_details(existing_assembly)}/archive",
            data={"return_to": "dashboard", "return_query": ""},
            follow_redirects=True,
        )

        assert response.request.path == DASHBOARD
        assert "You don&#39;t have permission to do this." in response.data.decode()


@pytest.fixture
def closed_by_archiving(fake_store: FakeStore, admin_user, existing_assembly: Assembly) -> RegistrationPage:
    """The existing project archived with its published page, which archiving closed."""
    with FakeUnitOfWork(store=fake_store) as uow:
        page = create_registration_page_with_slugs(uow, admin_user.id, existing_assembly.id, name="English")
        uow.registration_pages.get(page.id).status = RegistrationPageStatus.PUBLISHED
        uow.commit()
    with FakeUnitOfWork(store=fake_store) as uow:
        archive_assembly(uow, existing_assembly.id, admin_user.id, force=True)
        uow.commit()
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.registration_pages.get(page.id).create_detached_copy()


class TestAnArchivedProjectOffersNoChanges:
    """The tabs still open, but what would change the project is gone from them."""

    def test_the_banner_says_what_can_still_be_done(
        self, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        html = manager.get(_details(archived_project[0])).data.decode()

        assert "You can still look through it, export from it, correct or delete respondents" in html

    def test_the_details_have_no_pencils(
        self, fake_store: FakeStore, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        assembly = archived_project[0]
        _set_status(fake_store, assembly, AssemblyStatus.ACTIVE)
        assert "/edit-field" in manager.get(_details(assembly)).data.decode()
        _set_status(fake_store, assembly, AssemblyStatus.ARCHIVED)

        html = manager.get(_details(assembly)).data.decode()

        assert "/edit-field" not in html

    def test_the_selection_tab_has_no_settings(
        self, fake_store: FakeStore, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        assembly = archived_project[0]
        _set_status(fake_store, assembly, AssemblyStatus.ACTIVE)
        assert 'data-focus-id="selection-settings-cog"' in manager.get(_details(assembly) + "/selection").data.decode()
        _set_status(fake_store, assembly, AssemblyStatus.ARCHIVED)

        html = manager.get(_details(assembly) + "/selection").data.decode()

        assert 'data-focus-id="selection-settings-cog"' not in html

    def test_the_selection_tab_offers_no_selection(
        self, fake_store: FakeStore, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        assembly = archived_project[0]
        _set_status(fake_store, assembly, AssemblyStatus.ACTIVE)
        assert "Run Selection" in manager.get(_details(assembly) + "/selection").data.decode()
        _set_status(fake_store, assembly, AssemblyStatus.ARCHIVED)

        html = manager.get(_details(assembly) + "/selection").data.decode()

        assert "Run Selection" not in html
        assert 'aria-describedby="replacement-step-hint"' not in html

    def test_the_registration_list_has_no_create_button_and_no_switch(
        self, fake_store: FakeStore, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        assembly = archived_project[0]
        _set_status(fake_store, assembly, AssemblyStatus.ACTIVE)
        assert (
            'data-form="allow-multiple-registration-pages"'
            in manager.get(_details(assembly) + "/registration").data.decode()
        )
        _set_status(fake_store, assembly, AssemblyStatus.ARCHIVED)

        html = manager.get(_details(assembly) + "/registration").data.decode()

        assert "Create registration page" not in html
        assert 'data-form="allow-multiple-registration-pages"' not in html

    def test_the_questions_cannot_be_added_to_or_edited(
        self, fake_store: FakeStore, manager: FlaskClient, admin_user, existing_assembly: Assembly
    ) -> None:
        with FakeUnitOfWork(store=fake_store) as uow:
            initialise_empty_schema(uow, admin_user.id, existing_assembly.id)
            uow.commit()

        assert "Add a question" in manager.get(_details(existing_assembly) + "/respondent-schema").data.decode()
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        html = manager.get(_details(existing_assembly) + "/respondent-schema").data.decode()

        assert 'id="schema-editor"' in html
        assert "Add a question" not in html
        assert "data-drag-handle" not in html


class TestChangingAPagesUrlsWhileArchived:
    """The one change an archived project allows: its pages' URLs, to give an address up."""

    def test_the_page_step_offers_to_edit_the_urls(
        self, manager: FlaskClient, existing_assembly: Assembly, closed_by_archiving: RegistrationPage
    ) -> None:
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}"
        html = manager.get(url).data.decode()

        assert re.search(r'<a href="[^"]*section=page&amp;edit=1"[^>]*>\s*<span>Edit URLs</span>', html)

    def test_in_edit_mode_the_urls_are_editable_and_the_name_is_not(
        self, manager: FlaskClient, existing_assembly: Assembly, closed_by_archiving: RegistrationPage
    ) -> None:
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}?section=page&edit=1"
        html = manager.get(url).data.decode()

        url_input = re.search(r'<input[^>]*name="url_slug"[^>]*>', html)
        name_input = re.search(r'<input[^>]*name="page_name"[^>]*>', html)
        assert url_input and "disabled" not in url_input.group(0)
        # Read-only, the name is shown as text, so the form does not post it.
        assert name_input is None
        assert "only this page's URLs can be changed" in html

    def test_a_reader_is_not_offered_it(
        self, reader: FlaskClient, existing_assembly: Assembly, closed_by_archiving: RegistrationPage
    ) -> None:
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}"

        assert "Edit URLs" not in reader.get(url).data.decode()
        assert not _button_tags(reader.get(f"{url}?section=page&edit=1").data.decode(), "Save")

    def test_a_reader_who_posts_new_urls_anyway_is_refused(
        self,
        fake_store: FakeStore,
        reader: FlaskClient,
        existing_assembly: Assembly,
        closed_by_archiving: RegistrationPage,
    ) -> None:
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}/save"

        response = reader.post(
            url, data={"step": "page", "action": "save", "url_slug": "taken-by-a-reader"}, follow_redirects=True
        )

        assert "You don&#39;t have permission to do this." in response.data.decode()
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.registration_pages.get(closed_by_archiving.id).url_slug == closed_by_archiving.url_slug

    def test_the_other_steps_stay_read_only(
        self, manager: FlaskClient, existing_assembly: Assembly, closed_by_archiving: RegistrationPage
    ) -> None:
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}?section=intro&edit=1"
        html = manager.get(url).data.decode()

        assert not _button_tags(html, "Save")

    def test_saving_new_urls_changes_them(
        self,
        fake_store: FakeStore,
        manager: FlaskClient,
        existing_assembly: Assembly,
        closed_by_archiving: RegistrationPage,
    ) -> None:
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}/save"
        manager.post(
            url,
            data={
                "step": "page",
                "action": "save",
                "page_name": closed_by_archiving.name,
                "url_slug": "english-2026-old",
                "short_url_slug": "",
            },
        )

        with FakeUnitOfWork(store=fake_store) as uow:
            stored = uow.registration_pages.get(closed_by_archiving.id)
            assert stored.url_slug == "english-2026-old"
            assert stored.status == RegistrationPageStatus.CLOSED


class TestAChangeAttemptedAnyway:
    """From a page opened before the project was archived, say."""

    def test_a_route_refuses_it_saying_why(self, manager: FlaskClient, archived_project: tuple[Assembly, str]) -> None:
        assembly = archived_project[0]

        response = manager.post(f"{_details(assembly)}/selection/db/run", follow_redirects=True)

        assert response.request.path == _details(assembly)
        assert "This project is archived, so it can&#39;t be changed. Unarchive it first." in response.data.decode()

    def test_cancelling_a_task_is_not_refused_for_the_archiving(
        self, manager: FlaskClient, archived_project: tuple[Assembly, str]
    ) -> None:
        """An unknown task is answered as unknown, which shows the archiving did not stop the call."""
        assembly = archived_project[0]

        response = manager.post(f"{_details(assembly)}/selection/db/{uuid.uuid4()}/cancel", follow_redirects=True)

        html = response.data.decode()
        assert "Task not found" in html
        assert "This project is archived, so it can&#39;t be changed" not in html

    def test_a_refusal_from_a_service_says_why_too(
        self,
        fake_store: FakeStore,
        manager: FlaskClient,
        existing_assembly: Assembly,
        closed_by_archiving: RegistrationPage,
    ) -> None:
        """Deleting a page has no route decorator: the service refuses, and its reason reaches the page."""
        url = f"{_details(existing_assembly)}/registration/{closed_by_archiving.url_slug}/delete"

        response = manager.post(url, follow_redirects=True)

        html = response.data.decode()
        assert "This project is archived, so it can&#39;t be changed. Unarchive it first." in html
        assert "You don&#39;t have permission" not in html
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.registration_pages.get(closed_by_archiving.id) is not None


@pytest.fixture
def published_page(fake_store: FakeStore, admin_user, existing_assembly: Assembly) -> RegistrationPage:
    """A published page on the existing project, with its HTML source."""
    with FakeUnitOfWork(store=fake_store) as uow:
        page = create_registration_page_with_slugs(uow, admin_user.id, existing_assembly.id, name="English")
        uow.registration_pages.get(page.id).status = RegistrationPageStatus.PUBLISHED
        uow.commit()
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.registration_pages.get(page.id).create_detached_copy()


def _preview(assembly: Assembly, page: RegistrationPage) -> str:
    return f"{_details(assembly)}/registration/{page.url_slug}?section=preview"


def _post_action(client: FlaskClient, assembly: Assembly, page: RegistrationPage, action: str):
    return client.post(
        f"{_details(assembly)}/registration/{page.url_slug}/save", data={"action": action}, follow_redirects=True
    )


class TestClosingIsNotPublishing:
    """Closing a page has its own permission, which an archived project keeps; unpublishing goes with publishing."""

    def test_a_manager_of_an_active_project_is_offered_both(
        self, manager: FlaskClient, existing_assembly: Assembly, published_page: RegistrationPage
    ) -> None:
        html = manager.get(_preview(existing_assembly, published_page)).data.decode()

        assert 'value="unpublish"' in html
        assert "openConfirmClose()" in html
        assert 'value="close"' in html

    def test_a_reader_is_offered_neither(
        self, reader: FlaskClient, existing_assembly: Assembly, published_page: RegistrationPage
    ) -> None:
        html = reader.get(_preview(existing_assembly, published_page)).data.decode()

        assert 'value="unpublish"' not in html
        assert "openConfirmClose()" not in html
        assert 'value="close"' not in html

    def test_a_reader_gets_no_close_in_the_pages_list(
        self, reader: FlaskClient, existing_assembly: Assembly, published_page: RegistrationPage
    ) -> None:
        html = reader.get(f"{_details(existing_assembly)}/registration").data.decode()

        assert published_page.name in html
        assert 'value="close"' not in html

    def test_a_page_still_live_on_an_archived_project_offers_only_close(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly, published_page: RegistrationPage
    ) -> None:
        """Archiving closes every page, so this should not happen; if it does, the page can be shut."""
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        html = manager.get(_preview(existing_assembly, published_page)).data.decode()

        assert 'value="unpublish"' not in html
        assert "openConfirmClose()" in html

    def test_closing_it_works(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly, published_page: RegistrationPage
    ) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        _post_action(manager, existing_assembly, published_page, "close")

        assert _page_status(fake_store, published_page) == RegistrationPageStatus.CLOSED

    def test_unpublishing_it_is_refused_saying_why(
        self, fake_store: FakeStore, manager: FlaskClient, existing_assembly: Assembly, published_page: RegistrationPage
    ) -> None:
        _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)

        response = _post_action(manager, existing_assembly, published_page, "unpublish")

        assert "This project is archived, so it can&#39;t be changed. Unarchive it first." in response.data.decode()
        assert _page_status(fake_store, published_page) == RegistrationPageStatus.PUBLISHED


@pytest.fixture
def archived_with_respondent(fake_store: FakeStore, admin_user, existing_assembly: Assembly) -> Respondent:
    """The existing project, archived, with one selected respondent."""
    with FakeUnitOfWork(store=fake_store) as uow:
        initialise_empty_schema(uow, admin_user.id, existing_assembly.id)
        respondent = create_respondent(
            uow,
            admin_user.id,
            existing_assembly.id,
            external_id="R001",
            attributes={},
            email="before@example.com",
            selection_status=RespondentStatus.SELECTED,
        )
        uow.commit()
    _set_status(fake_store, existing_assembly, AssemblyStatus.ARCHIVED)
    return respondent


def _respondent_url(assembly: Assembly, respondent: Respondent) -> str:
    return f"{_details(assembly)}/respondents/{respondent.id}"


class TestCorrectingARespondentWhileArchived:
    """Someone may ask for their details to be corrected for as long as we hold them."""

    def test_the_respondent_page_offers_edit_and_no_status_move(
        self, manager: FlaskClient, existing_assembly: Assembly, archived_with_respondent: Respondent
    ) -> None:
        html = manager.get(_respondent_url(existing_assembly, archived_with_respondent)).data.decode()

        assert f"{_respondent_url(existing_assembly, archived_with_respondent)}/edit" in html
        assert "Delete personal data" in html
        assert 'name="new_status"' not in html

    def test_saving_an_edit_changes_the_respondent(
        self,
        fake_store: FakeStore,
        manager: FlaskClient,
        existing_assembly: Assembly,
        archived_with_respondent: Respondent,
    ) -> None:
        response = manager.post(
            f"{_respondent_url(existing_assembly, archived_with_respondent)}/edit",
            data={"email": "after@example.com", "comment": "They asked us to correct it"},
            follow_redirects=True,
        )

        assert "Respondent updated" in response.data.decode()
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(archived_with_respondent.id).email == "after@example.com"

    def test_a_reader_is_not_offered_edit(
        self, reader: FlaskClient, existing_assembly: Assembly, archived_with_respondent: Respondent
    ) -> None:
        html = reader.get(_respondent_url(existing_assembly, archived_with_respondent)).data.decode()

        assert f"{_respondent_url(existing_assembly, archived_with_respondent)}/edit" not in html

    def test_a_status_move_posted_anyway_is_refused(
        self,
        fake_store: FakeStore,
        manager: FlaskClient,
        existing_assembly: Assembly,
        archived_with_respondent: Respondent,
    ) -> None:
        response = manager.post(
            f"{_respondent_url(existing_assembly, archived_with_respondent)}/transition-status",
            data={"new_status": RespondentStatus.CONFIRMED.value, "comment": "called them"},
            follow_redirects=True,
        )

        assert "This project is archived, so it can&#39;t be changed. Unarchive it first." in response.data.decode()
        with FakeUnitOfWork(store=fake_store) as uow:
            assert uow.respondents.get(archived_with_respondent.id).selection_status == RespondentStatus.SELECTED
