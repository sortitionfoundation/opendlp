# ABOUTME: Component tests for the admins' All projects page and its row actions, over a FakeUnitOfWork
# ABOUTME: Covers who may open it, the table, filters, search and sort in the URL, the empty state, and the home page

import re
from datetime import UTC, datetime

import pytest
from flask.testing import FlaskClient

from opendlp.domain.assembly import Assembly, AssemblyGSheet
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.value_objects import AssemblyRole, AssemblyStatus
from opendlp.service_layer.user_service import assign_assembly_role
from tests.fakes import FakeStore, FakeUnitOfWork

PAGE = "/admin/projects"
GSHEET_URL = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit"


def _project(
    fake_store: FakeStore, title: str, day: int = 1, status: AssemblyStatus = AssemblyStatus.ACTIVE
) -> Assembly:
    with FakeUnitOfWork(store=fake_store) as uow:
        assembly = Assembly(
            title=title,
            question="?",
            status=status,
            created_at=datetime(2026, 4, day, 9, 0, tzinfo=UTC),
            # Updated in the opposite order from created, so the two sorts differ.
            updated_at=datetime(2026, 5, 28 - day, 9, 0, tzinfo=UTC),
        )
        uow.assemblies.add(assembly)
        return assembly.create_detached_copy()


def _give_role(fake_store: FakeStore, user, assembly: Assembly, role=AssemblyRole.ASSEMBLY_MANAGER) -> None:
    with FakeUnitOfWork(store=fake_store) as uow:
        assign_assembly_role(uow, user.id, assembly.id, role)


def _role(fake_store: FakeStore, user, assembly: Assembly) -> AssemblyRole | None:
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.users.get(user.id).get_assembly_role(assembly.id)


def _status(fake_store: FakeStore, assembly: Assembly) -> AssemblyStatus:
    with FakeUnitOfWork(store=fake_store) as uow:
        return uow.assemblies.get(assembly.id).status


def _row(html: str, assembly: Assembly) -> str:
    """The table row holding the project's link."""
    link = html.index(f'href="/backoffice/project/{assembly.id}"')
    return html[html.rindex("<tr", 0, link) : html.index("</tr>", link)]


def _headers(html: str) -> dict[str, str]:
    """Each column header's text, and its opening tag."""
    head = html[html.index("<thead") : html.index("</thead>")]
    return {
        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", cell)).strip(): opening
        for opening, cell in re.findall(r"(<th(?:\s[^>]*)?>)(.*?)</th>", head, flags=re.DOTALL)
    }


def _header_link(html: str, label: str) -> str:
    head = html[html.index("<thead") : html.index("</thead>")]
    match = re.search(r'<a href="([^"]*)"[^>]*>\s*' + re.escape(label) + r"\s*[<]", head)
    assert match, f"no sort link on {label}"
    return match.group(1).replace("&amp;", "&")


def _titles(html: str) -> list[str]:
    body = html[html.index("<tbody") : html.index("</tbody>")]
    return re.findall(r'href="/backoffice/project/[^"]+"\s+class="[^"]*"\s+style="[^"]*">([^<]+)</a>', body)


class TestWhoMayOpenIt:
    def test_an_admin_may(self, logged_in_admin: FlaskClient) -> None:
        response = logged_in_admin.get(PAGE)

        assert response.status_code == 200

    def test_it_is_the_projects_tab_of_site_admin(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get(PAGE).data.decode()

        assert re.search(r'id="admin-tabs-tab-projects"[^>]*aria-selected="true"', html)
        assert 'id="admin-tabs-panel-projects"' in html
        assert re.search(r'href="/admin/users"[^>]*\s+role="tab"', html)

    def test_the_other_site_admin_tabs_link_to_it(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get("/admin/users").data.decode()

        assert re.search(r'href="/admin/projects"[^>]*\s+role="tab"[^>]*id="admin-tabs-tab-projects"', html)

    @pytest.mark.parametrize("who", ["logged_in_organiser", "logged_in_user"])
    def test_anyone_else_is_refused(self, request, who: str) -> None:
        client: FlaskClient = request.getfixturevalue(who)

        assert client.get(PAGE).status_code == 403

    def test_it_needs_a_sign_in(self, client: FlaskClient) -> None:
        response = client.get(PAGE)

        assert response.status_code == 302
        assert "/auth/login" in response.location

    @pytest.mark.parametrize("who", ["logged_in_organiser", "logged_in_user"])
    def test_only_an_admin_may_add_themselves(
        self, request, fake_store: FakeStore, who: str, existing_assembly: Assembly
    ) -> None:
        client: FlaskClient = request.getfixturevalue(who)

        response = client.post(f"/backoffice/project/{existing_assembly.id}/add-me")

        assert response.status_code == 403


class TestTable:
    def test_shows_the_seven_columns_and_a_menu_per_row(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        mine = _project(fake_store, "Climate Jury", day=2)
        _give_role(fake_store, admin_user, mine)
        theirs = _project(fake_store, "Health Panel", day=1)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.assembly_gsheets.add(AssemblyGSheet(assembly_id=theirs.id, url=GSHEET_URL))
            uow.registration_pages.add(RegistrationPage(assembly_id=mine.id, status=RegistrationPageStatus.PUBLISHED))
            for external_id in ("R1", "R2", "R3"):
                uow.respondents.add(Respondent(assembly_id=mine.id, external_id=external_id))

        html = logged_in_admin.get(PAGE).data.decode()

        assert list(_headers(html)) == [
            "Title",
            "Status",
            "Registration",
            "Data source",
            "Respondents",
            "Created",
            "Updated",
            "Actions",
        ]
        mine_row = _row(html, mine)
        assert ">Member</strong>" in mine_row
        assert ">Active</strong>" in mine_row
        assert "Published" in mine_row
        assert "OpenDLP" in mine_row
        assert re.search(r">\s*3\s*</td>", mine_row)
        assert "Apr 2, 2026" in mine_row
        assert "May 26, 2026" in mine_row
        theirs_row = _row(html, theirs)
        assert ">Member</strong>" not in theirs_row
        assert "Google Sheets" in theirs_row
        assert "No page" in theirs_row
        assert 'aria-label="Actions for Climate Jury"' in mine_row
        assert 'x-data="projectRow"' in mine_row
        assert 'aria-haspopup="menu"' in mine_row

    def test_the_row_menu_offers_archive_and_add_me_where_they_apply(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        mine = _project(fake_store, "Mine", day=2)
        _give_role(fake_store, admin_user, mine)
        archived = _project(fake_store, "Old", day=1, status=AssemblyStatus.ARCHIVED)

        html = logged_in_admin.get(f"{PAGE}?status=all").data.decode()

        mine_row = _row(html, mine)
        assert "Archive project" in mine_row
        assert "Archive this project?" in mine_row
        assert f'action="/backoffice/project/{mine.id}/archive"' in mine_row
        assert "Add me as Project Manager" not in mine_row
        archived_row = _row(html, archived)
        assert "Unarchive project" in archived_row
        assert f'action="/backoffice/project/{archived.id}/unarchive"' in archived_row
        assert "Archive this project?" not in archived_row
        assert "Add me as Project Manager" in archived_row
        assert f'action="/backoffice/project/{archived.id}/add-me"' in archived_row
        assert 'name="csrf_token"' in archived_row

    def test_a_published_page_makes_the_archive_dialog_close_it_too(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        live = _project(fake_store, "Live")
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.registration_pages.add(RegistrationPage(assembly_id=live.id, status=RegistrationPageStatus.PUBLISHED))

        row = _row(logged_in_admin.get(PAGE).data.decode(), live)

        assert re.search(r'<input[^>]*name="force"[^>]*value="1"', row)
        assert "Close page and archive" in row


class TestFiltersAndSort:
    def test_defaults_to_active_projects_newest_first(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        _project(fake_store, "Older", day=1)
        _project(fake_store, "Newer", day=3)
        _project(fake_store, "Archived", day=2, status=AssemblyStatus.ARCHIVED)

        html = logged_in_admin.get(PAGE).data.decode()

        assert _titles(html) == ["Newer", "Older"]
        assert "2 projects" in html

    def test_filters_and_sort_come_from_the_url(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        _project(fake_store, "Bravo", day=1)
        _project(fake_store, "alpha", day=2, status=AssemblyStatus.ARCHIVED)
        _project(fake_store, "Charlie", day=3)

        html = logged_in_admin.get(f"{PAGE}?status=all&sort=title&dir=asc").data.decode()

        assert _titles(html) == ["alpha", "Bravo", "Charlie"]
        # The form shows the view it is showing, and the Title header says it sorts.
        assert re.search(r'<option value="all"\s+selected', html)
        assert 'aria-sort="ascending"' in _headers(html)["Title"]

    def test_filters_by_published_registration(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        live = _project(fake_store, "Live", day=1)
        _project(fake_store, "Quiet", day=2)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.registration_pages.add(RegistrationPage(assembly_id=live.id, status=RegistrationPageStatus.PUBLISHED))

        assert _titles(logged_in_admin.get(f"{PAGE}?registration=published").data.decode()) == ["Live"]
        assert _titles(logged_in_admin.get(f"{PAGE}?registration=unpublished").data.decode()) == ["Quiet"]

    def test_filters_by_a_member_and_shows_their_email(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, regular_user
    ) -> None:
        theirs = _project(fake_store, "Theirs", day=1)
        _project(fake_store, "Not theirs", day=2)
        _give_role(fake_store, regular_user, theirs, AssemblyRole.READ_ONLY)

        html = logged_in_admin.get(f"{PAGE}?member={regular_user.id}").data.decode()

        assert _titles(html) == ["Theirs"]
        # The URL carries the id; the field shows the email, and submits the id again.
        assert f'data-selected-id="{regular_user.id}" data-selected-label="user@example.com"' in html
        assert re.search(r'<input type="hidden" name="member" id="filter-member"', html)

    def test_the_member_field_searches_users_and_can_be_cleared(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get(PAGE).data.decode()

        assert "fetchUrl: '/admin/users/search'" in html
        assert 'id="filter-member_search"' in html
        assert 'data-clear-submits="true"' in html
        assert 'aria-label="Clear email"' in html
        assert "data-selected-id" not in html

    def test_an_email_in_the_url_is_not_a_filter(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, regular_user
    ) -> None:
        """The URL takes a user id, so that no address ends up in a query string or a log."""
        theirs = _project(fake_store, "Theirs", day=1)
        _project(fake_store, "Not theirs", day=2)
        _give_role(fake_store, regular_user, theirs, AssemblyRole.READ_ONLY)

        html = logged_in_admin.get(f"{PAGE}?member=user@example.com").data.decode()

        assert _titles(html) == ["Not theirs", "Theirs"]
        assert "data-selected-id" not in html

    def test_no_match_says_so_and_offers_the_way_back(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        _project(fake_store, "Something")

        html = logged_in_admin.get(f"{PAGE}?member=00000000-0000-0000-0000-000000000000").data.decode()

        assert 'id="projects-table"' not in html
        assert "No projects match these filters." in html
        assert "Show every active project" in html

    def test_unknown_values_are_ignored(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        _project(fake_store, "Something")

        response = logged_in_admin.get(f"{PAGE}?status=bogus&sort=colour&dir=up&page=x&per_page=9999")

        assert response.status_code == 200
        assert _titles(response.data.decode()) == ["Something"]

    def test_paginates_keeping_the_filters(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        for day in range(1, 6):
            _project(fake_store, f"P{day}", day=day)

        html = logged_in_admin.get(f"{PAGE}?per_page=2&sort=title&dir=desc&page=2").data.decode()

        assert _titles(html) == ["P3", "P2"]
        assert "Showing 3-4 of 5 projects" in html
        assert "per_page=2" in html
        assert re.search(r'href="/admin/projects\?[^"]*sort=title[^"]*page=3"', html)


class TestSearch:
    def test_the_search_box_is_labelled_and_says_what_it_searches(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get(PAGE).data.decode()

        assert re.search(r'<label for="filter-search"[^>]*>\s*Search\s*</label>', html)
        assert re.search(r'<input\s+type="text"\s+name="q"\s+id="filter-search"', html)
        assert 'placeholder="Search by title or registration URL"' in html
        assert 'aria-label="Clear search"' in html

    def test_a_search_narrows_the_table_and_stays_in_the_box(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        _project(fake_store, "Lisbon Climate Panel", day=1)
        _project(fake_store, "Porto Housing Jury", day=2)

        html = logged_in_admin.get(f"{PAGE}?q=climate").data.decode()

        assert _titles(html) == ["Lisbon Climate Panel"]
        assert re.search(r'name="q"\s+id="filter-search"\s+value="climate"', html)

    def test_finds_a_project_by_its_registration_page_address(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        """Whose page holds this slug? Paste the address and find out."""
        lisbon = _project(fake_store, "Lisbon", day=1)
        _project(fake_store, "Porto", day=2)
        with FakeUnitOfWork(store=fake_store) as uow:
            uow.registration_pages.add(
                RegistrationPage(assembly_id=lisbon.id, url_slug="climate-2026", short_url_slug="cl26")
            )

        by_url = logged_in_admin.get(f"{PAGE}?q=https://opendlp.example/register/climate-2026").data.decode()
        by_short_url = logged_in_admin.get(f"{PAGE}?q=https://opendlp.example/r/cl26").data.decode()
        by_slug = logged_in_admin.get(f"{PAGE}?q=climate-20").data.decode()

        assert _titles(by_url) == ["Lisbon"]
        assert _titles(by_short_url) == ["Lisbon"]
        assert _titles(by_slug) == ["Lisbon"]

    def test_no_match_says_so(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        _project(fake_store, "Something")

        html = logged_in_admin.get(f"{PAGE}?q=nothing+like+it").data.decode()

        assert "No projects match these filters." in html

    def test_an_overlong_search_is_ignored(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        _project(fake_store, "Something")

        response = logged_in_admin.get(f"{PAGE}?q={'x' * 500}")

        assert response.status_code == 200
        assert _titles(response.data.decode()) == ["Something"]

    def test_clear_all_clears_the_search(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get(f"{PAGE}?q=climate&sort=title").data.decode()

        assert re.search(
            r'<a href="/admin/projects"\s+role="button"[^>]*>(?:(?!</a>).)*Clear all', html, flags=re.DOTALL
        )

    def test_pages_keep_the_search(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        for day in range(1, 4):
            _project(fake_store, f"Panel {day}", day=day)

        html = logged_in_admin.get(f"{PAGE}?q=panel&per_page=2").data.decode()

        assert re.search(r'href="/admin/projects\?[^"]*q=panel[^"]*page=2"', html)


class TestSortByHeaders:
    def test_the_sort_is_on_the_headers_not_in_the_form(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get(PAGE).data.decode()

        assert 'name="sort"' not in html.split("<thead")[0]
        assert "Sort by" not in html
        assert 'id="sort-dir"' not in html

    def test_the_sorted_header_carries_aria_sort_and_a_tooltip(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        _project(fake_store, "Something")

        headers = _headers(logged_in_admin.get(PAGE).data.decode())

        assert 'aria-sort="descending"' in headers["Created"]
        assert "aria-sort" not in headers["Title"]
        assert "aria-sort" not in headers["Updated"]
        # Columns that do not sort have no link.
        assert "aria-sort" not in headers["Status"]
        html = logged_in_admin.get(PAGE).data.decode()
        assert re.search(r'<a href="[^"]*"[^>]*title="Descending"', html)

    def test_a_header_link_sorts_by_its_column_and_turns_the_current_one_round(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        _project(fake_store, "Bravo", day=1)
        _project(fake_store, "alpha", day=2)
        _project(fake_store, "Charlie", day=3)
        html = logged_in_admin.get(PAGE).data.decode()

        title_link = _header_link(html, "Title")
        by_title = logged_in_admin.get(title_link).data.decode()
        assert _titles(by_title) == ["alpha", "Bravo", "Charlie"]
        assert 'aria-sort="ascending"' in _headers(by_title)["Title"]

        by_title_desc = logged_in_admin.get(_header_link(by_title, "Title")).data.decode()
        assert _titles(by_title_desc) == ["Charlie", "Bravo", "alpha"]

        # Updated runs the other way from Created in these projects.
        by_updated = logged_in_admin.get(_header_link(html, "Updated")).data.decode()
        assert _titles(by_updated) == ["Bravo", "alpha", "Charlie"]
        assert 'aria-sort="descending"' in _headers(by_updated)["Updated"]

        oldest_first = logged_in_admin.get(_header_link(html, "Created")).data.decode()
        assert _titles(oldest_first) == ["Bravo", "alpha", "Charlie"]

    def test_header_links_keep_the_filters_and_the_form_keeps_the_sort(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        _project(fake_store, "Something")

        html = logged_in_admin.get(f"{PAGE}?status=all&q=some&sort=title&dir=asc&page=1").data.decode()

        assert _header_link(html, "Updated") == "/admin/projects?status=all&q=some&sort=updated&dir=desc"
        form = html[html.index('aria-label="Filter projects"') : html.index("</form>")]
        assert '<input type="hidden" name="sort" value="title" />' in form
        assert '<input type="hidden" name="dir" value="asc" />' in form


class TestUserSearch:
    """The endpoint the team member filter's dropdown fetches from."""

    SEARCH = "/admin/users/search"

    def test_an_admin_gets_partial_matches_on_email_and_name(
        self, logged_in_admin: FlaskClient, regular_user, organiser_user
    ) -> None:
        by_email = logged_in_admin.get(f"{self.SEARCH}?q=user@ex")
        by_name = logged_in_admin.get(f"{self.SEARCH}?q=organi")

        assert by_email.status_code == 200
        assert by_email.get_json() == [
            {"id": str(regular_user.id), "label": "user@example.com", "sublabel": "Test User"}
        ]
        assert [user["label"] for user in by_name.get_json()] == ["organiser@example.com"]

    def test_it_finds_users_who_are_already_members(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, regular_user
    ) -> None:
        _give_role(fake_store, regular_user, _project(fake_store, "Theirs"), AssemblyRole.READ_ONLY)

        assert [user["label"] for user in logged_in_admin.get(f"{self.SEARCH}?q=user@").get_json()] == [
            "user@example.com"
        ]

    def test_a_blank_search_finds_nobody(self, logged_in_admin: FlaskClient, regular_user) -> None:
        assert logged_in_admin.get(f"{self.SEARCH}?q=%20").get_json() == []
        assert logged_in_admin.get(self.SEARCH).get_json() == []

    @pytest.mark.parametrize("who", ["logged_in_organiser", "logged_in_user"])
    def test_anyone_else_is_refused(self, request, who: str) -> None:
        client: FlaskClient = request.getfixturevalue(who)

        assert client.get(f"{self.SEARCH}?q=admin").status_code == 403

    def test_it_needs_a_sign_in(self, client: FlaskClient) -> None:
        response = client.get(f"{self.SEARCH}?q=admin")

        assert response.status_code == 302
        assert "/auth/login" in response.location


class TestRowActions:
    def test_add_me_makes_the_admin_a_project_manager_and_comes_back(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        project = _project(fake_store, "Climate Jury")

        response = logged_in_admin.post(
            f"/backoffice/project/{project.id}/add-me",
            data={"return_to": "projects", "return_query": "status=all&sort=title"},
        )

        assert response.status_code == 302
        assert response.location == "/admin/projects?status=all&sort=title&dir=asc"
        assert _role(fake_store, admin_user, project) == AssemblyRole.ASSEMBLY_MANAGER
        page = logged_in_admin.get(response.location).data.decode()
        assert "You are now a Project Manager of Climate Jury" in page
        assert ">Member</strong>" in _row(page, project)

    def test_add_me_for_a_missing_project_says_so(self, logged_in_admin: FlaskClient) -> None:
        response = logged_in_admin.post(
            "/backoffice/project/00000000-0000-0000-0000-000000000000/add-me", follow_redirects=True
        )

        assert "Project not found" in response.data.decode()

    def test_archive_from_the_table_comes_back_to_the_same_view(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        project = _project(fake_store, "Climate Jury")

        response = logged_in_admin.post(
            f"/backoffice/project/{project.id}/archive",
            data={"return_to": "projects", "return_query": "registration=unpublished&page=2"},
        )

        assert response.status_code == 302
        assert response.location == "/admin/projects?registration=unpublished&page=2"
        assert _status(fake_store, project) == AssemblyStatus.ARCHIVED

    def test_unarchive_from_the_table_comes_back_to_the_same_view(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        project = _project(fake_store, "Climate Jury", status=AssemblyStatus.ARCHIVED)

        response = logged_in_admin.post(
            f"/backoffice/project/{project.id}/unarchive",
            data={"return_to": "projects", "return_query": "status=archived"},
        )

        assert response.location == "/admin/projects?status=archived"
        assert _status(fake_store, project) == AssemblyStatus.ACTIVE

    def test_the_way_back_cannot_lead_off_the_page(self, fake_store: FakeStore, logged_in_admin: FlaskClient) -> None:
        project = _project(fake_store, "Climate Jury")

        response = logged_in_admin.post(
            f"/backoffice/project/{project.id}/archive",
            data={"return_to": "projects", "return_query": "next=https://evil.example/&status=//evil.example"},
        )

        assert response.location == "/admin/projects"

    def test_without_return_to_archive_still_goes_to_the_project(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient
    ) -> None:
        project = _project(fake_store, "Climate Jury")

        response = logged_in_admin.post(f"/backoffice/project/{project.id}/archive")

        assert response.location == f"/backoffice/project/{project.id}"


class TestYourProjects:
    def test_an_admin_sees_only_their_own_projects_and_no_all_projects_button(
        self, fake_store: FakeStore, logged_in_admin: FlaskClient, admin_user
    ) -> None:
        """Every project is in Site Admin, which the account menu leads to."""
        mine = _project(fake_store, "Mine")
        _give_role(fake_store, admin_user, mine)
        someone_elses = _project(fake_store, "Someone else's")

        html = logged_in_admin.get("/backoffice/dashboard").data.decode()

        assert f'id="assembly-{mine.id}"' in html
        assert f'id="assembly-{someone_elses.id}"' not in html
        assert "All projects" not in html
        assert f'href="{PAGE}"' not in html
        assert re.search(r'<a href="/admin/"[^>]*>(?:(?!</a>).)*Site Admin', html, flags=re.DOTALL)

    def test_an_admin_with_no_projects_is_pointed_to_site_admin(self, logged_in_admin: FlaskClient) -> None:
        html = logged_in_admin.get("/backoffice/dashboard").data.decode()

        assert 'id="no-assemblies-card"' in html
        card = html[html.index('id="no-assemblies-card"') :]
        assert "You are not a member of any project." in card
        assert re.search(r"under\s+the Projects tab of\s+<a href=\"/admin/projects\"[^>]*>Site Admin</a>", card)
        assert "All projects" not in card

    @pytest.mark.parametrize("who", ["logged_in_organiser", "logged_in_user"])
    def test_no_one_else_gets_the_link(self, request, who: str) -> None:
        client: FlaskClient = request.getfixturevalue(who)

        html = client.get("/backoffice/dashboard").data.decode()

        assert f'href="{PAGE}"' not in html
        assert "You are not a member of any project." not in html
