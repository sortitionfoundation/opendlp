# ABOUTME: Unit tests for the All projects listing service and the reading of its query string
# ABOUTME: Covers permission, paging, the facts beside each project, and how filters and sort are parsed

import uuid
from datetime import UTC, datetime

import pytest

from opendlp.domain.assembly import Assembly, AssemblyGSheet
from opendlp.domain.registration_page import (
    RegistrationPage,
    RegistrationPageStatus,
    RegistrationSummary,
    summarise_registration,
)
from opendlp.domain.respondents import Respondent
from opendlp.domain.targets import TargetCategory
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, AssemblyStatus, DataSource, GlobalRole, RespondentStatus
from opendlp.entrypoints.all_projects_params import MAX_SEARCH_LENGTH, AllProjectsParams
from opendlp.service_layer.exceptions import InsufficientPermissions, UserNotFoundError
from opendlp.service_layer.project_listing import DEFAULT_PER_PAGE, list_all_projects, list_your_projects
from opendlp.service_layer.repositories import AssemblyListQuery, AssemblySort

GSHEET_URL = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit"


def _user(uow, role: GlobalRole = GlobalRole.ADMIN) -> User:
    user = User(
        email=f"{role.value}-{uuid.uuid4().hex[:6]}@example.com",
        global_role=role,
        password_hash="hash",  # pragma: allowlist secret
    )
    uow.users.add(user)
    return user


def _assembly(uow, title: str, day: int = 1, **kwargs) -> Assembly:
    assembly = Assembly(title=title, created_at=datetime(2026, 3, day, tzinfo=UTC), **kwargs)
    uow.assemblies.add(assembly)
    return assembly


class TestSummariseRegistration:
    @pytest.mark.parametrize(
        ("statuses", "expected"),
        [
            ([], RegistrationSummary.NONE),
            ([RegistrationPageStatus.CLOSED], RegistrationSummary.CLOSED),
            ([RegistrationPageStatus.CLOSED, RegistrationPageStatus.TEST], RegistrationSummary.TEST),
            (
                [RegistrationPageStatus.TEST, RegistrationPageStatus.PUBLISHED, RegistrationPageStatus.CLOSED],
                RegistrationSummary.PUBLISHED,
            ),
        ],
    )
    def test_the_liveliest_page_speaks_for_the_project(self, statuses, expected) -> None:
        assert summarise_registration(statuses) == expected


class TestListAllProjects:
    def test_only_someone_who_sees_every_project_may_list_them(self, uow) -> None:
        for role in (GlobalRole.ORGANISER, GlobalRole.USER):
            with pytest.raises(InsufficientPermissions):
                list_all_projects(uow, _user(uow, role).id, AssemblyListQuery())

    def test_an_unknown_user_is_refused(self, uow) -> None:
        with pytest.raises(UserNotFoundError):
            list_all_projects(uow, uuid.uuid4(), AssemblyListQuery())

    def test_lists_every_project_whoever_holds_roles_on_it(self, uow) -> None:
        admin = _user(uow)
        mine = _assembly(uow, "Mine", day=1)
        _assembly(uow, "Someone else's", day=2)
        admin.assembly_roles.append(
            UserAssemblyRole(user_id=admin.id, assembly_id=mine.id, role=AssemblyRole.READ_ONLY)
        )

        listing = list_all_projects(uow, admin.id, AssemblyListQuery())

        assert [(row.title, row.is_member) for row in listing.rows] == [("Someone else's", False), ("Mine", True)]
        assert (listing.total_count, listing.total_pages, listing.page) == (2, 1, 1)

    def test_gives_each_row_its_facts(self, uow) -> None:
        admin = _user(uow)
        in_sheets = _assembly(uow, "In Sheets", day=1)
        in_opendlp = _assembly(uow, "In OpenDLP", day=2, data_source=DataSource.OPENDLP)
        uow.assembly_gsheets.add(AssemblyGSheet(assembly_id=in_sheets.id, url=GSHEET_URL))
        uow.target_categories.add(TargetCategory(assembly_id=in_opendlp.id, name="Age"))
        for external_id in ("R1", "R2"):
            uow.respondents.add(Respondent(assembly_id=in_opendlp.id, external_id=external_id))
        uow.respondents.add(
            Respondent(assembly_id=in_opendlp.id, external_id="R3", selection_status=RespondentStatus.DELETED)
        )
        for status in (RegistrationPageStatus.PUBLISHED, RegistrationPageStatus.PUBLISHED, RegistrationPageStatus.TEST):
            uow.registration_pages.add(RegistrationPage(assembly_id=in_opendlp.id, status=status))

        rows = {row.title: row for row in list_all_projects(uow, admin.id, AssemblyListQuery()).rows}

        assert rows["In Sheets"].data_source == "gsheet"
        assert rows["In Sheets"].respondents_count == 0
        assert rows["In Sheets"].registration == RegistrationSummary.NONE
        assert rows["In OpenDLP"].data_source == "csv"
        assert rows["In OpenDLP"].respondents_count == 2
        assert rows["In OpenDLP"].registration == RegistrationSummary.PUBLISHED
        assert rows["In OpenDLP"].published_pages_count == 2

    def test_pages_through_the_projects(self, uow) -> None:
        admin = _user(uow)
        for day in range(1, 6):
            _assembly(uow, f"P{day}", day=day)

        listing = list_all_projects(uow, admin.id, AssemblyListQuery(), page=3, per_page=2)

        assert [row.title for row in listing.rows] == ["P1"]
        assert (listing.total_count, listing.total_pages, listing.page, listing.per_page) == (5, 3, 3, 2)

    @pytest.mark.parametrize(("page", "per_page"), [(0, 0), (-1, 101)])
    def test_out_of_range_paging_falls_back_to_the_defaults(self, uow, page: int, per_page: int) -> None:
        admin = _user(uow)
        _assembly(uow, "Only")

        listing = list_all_projects(uow, admin.id, AssemblyListQuery(), page=page, per_page=per_page)

        assert (listing.page, listing.per_page) == (1, DEFAULT_PER_PAGE)
        assert [row.title for row in listing.rows] == ["Only"]

    def test_archived_rows_say_so(self, uow) -> None:
        admin = _user(uow)
        _assembly(uow, "Old", status=AssemblyStatus.ARCHIVED)

        [row] = list_all_projects(uow, admin.id, AssemblyListQuery(status=None)).rows

        assert row.is_archived


class TestAllProjectsParams:
    def test_defaults(self) -> None:
        params = AllProjectsParams.from_args({})

        assert params.list_query() == AssemblyListQuery()
        assert params.url_args() == {}
        assert not params.is_filtered

    def test_reads_every_filter_and_the_sort(self) -> None:
        params = AllProjectsParams.from_args({
            "status": "all",
            "registration": "unpublished",
            "member": " 0F8FAD5B-D9CB-469F-A165-70867728950E ",
            "sort": "title",
            "page": "2",
            "per_page": "50",
        })

        assert params.list_query() == AssemblyListQuery(
            status=None,
            registration_published=False,
            member_user_id=uuid.UUID("0f8fad5b-d9cb-469f-a165-70867728950e"),
            sort=AssemblySort.TITLE,
            descending=False,
        )
        assert params.is_filtered
        assert params.url_args() == {
            "status": "all",
            "registration": "unpublished",
            "member": "0f8fad5b-d9cb-469f-a165-70867728950e",
            "sort": "title",
            "dir": "asc",
            "per_page": 50,
            "page": 2,
        }
        assert "page" not in params.url_args(with_page=False)

    def test_unknown_values_fall_back_to_the_defaults(self) -> None:
        params = AllProjectsParams.from_args({
            "status": "deleted",
            "registration": "maybe",
            "sort": "colour",
            "dir": "sideways",
            "page": "first",
            "per_page": "1000",
        })

        assert params == AllProjectsParams()

    def test_a_member_that_is_not_a_user_id_is_dropped(self) -> None:
        """An email in the URL, as an old link has it, is no filter at all rather than an error."""
        params = AllProjectsParams.from_args({"member": "pat@example.com"})

        assert params.member == ""
        assert params.list_query() == AssemblyListQuery()
        assert not params.is_filtered

    def test_round_trips_through_a_query_string(self) -> None:
        params = AllProjectsParams.from_query_string("status=archived&sort=updated&dir=asc&page=3&evil=https://x.test")

        assert params.url_args() == {"status": "archived", "sort": "updated", "dir": "asc", "page": 3}


class TestAllProjectsSearch:
    def test_reads_the_search_trimmed(self) -> None:
        params = AllProjectsParams.from_args({"q": "  Climate panel "})

        assert params.search == "Climate panel"
        assert params.list_query() == AssemblyListQuery(search="Climate panel")
        assert params.is_filtered
        assert params.url_args() == {"q": "Climate panel"}

    @pytest.mark.parametrize("value", ["", "   ", "x" * (MAX_SEARCH_LENGTH + 1), "nul\x00byte"])
    def test_a_blank_overlong_or_unstorable_search_is_no_filter(self, value: str) -> None:
        """A shared or bookmarked URL never fails: what cannot be searched for is dropped."""
        params = AllProjectsParams.from_args({"q": value})

        assert params.search == ""
        assert params.list_query() == AssemblyListQuery()
        assert not params.is_filtered
        assert params.url_args() == {}

    def test_the_longest_search_is_kept(self) -> None:
        assert AllProjectsParams.from_args({"q": "x" * MAX_SEARCH_LENGTH}).search == "x" * MAX_SEARCH_LENGTH

    @pytest.mark.parametrize(
        ("pasted", "term"),
        [
            ("https://opendlp.example/register/climate-2026", "climate-2026"),
            ("https://opendlp.example/register/climate-2026/thank-you?x=1#top", "climate-2026"),
            ("http://localhost:5000/r/cl26", "cl26"),
            ("opendlp.example/register/climate-2026", "climate-2026"),
            ("/r/cl26?utm=mail", "cl26"),
            # Not a registration address: searched as typed.
            ("https://opendlp.example/backoffice/dashboard", "https://opendlp.example/backoffice/dashboard"),
            ("https://opendlp.example/register/", "https://opendlp.example/register/"),
            ("Climate and/or housing", "Climate and/or housing"),
            ("climate-2026", "climate-2026"),
        ],
    )
    def test_a_pasted_registration_url_searches_for_its_slug(self, pasted: str, term: str) -> None:
        params = AllProjectsParams.from_args({"q": pasted})

        # The box keeps what was pasted; the query looks for the slug.
        assert params.search == pasted
        assert params.list_query().search == term

    def test_round_trips_with_the_other_filters(self) -> None:
        params = AllProjectsParams.from_query_string("q=climate&status=all&page=2")

        assert params.url_args() == {"status": "all", "q": "climate", "page": 2}


class TestAllProjectsSortHeaders:
    def test_the_current_column_turns_the_other_way(self) -> None:
        params = AllProjectsParams.from_args({})  # created, newest first

        assert params.aria_sort("created") == "descending"
        assert params.sort_args("created") == {"sort": "created", "dir": "asc"}

    def test_another_column_starts_in_its_own_default_direction(self) -> None:
        params = AllProjectsParams.from_args({"sort": "created", "dir": "asc"})

        assert params.aria_sort("title") == "none"
        assert params.aria_sort("updated") == "none"
        assert params.sort_args("title") == {"sort": "title", "dir": "asc"}
        # Back to the default view: nothing in the query string.
        assert params.sort_args("created") == {}
        assert params.sort_args("updated") == {"sort": "updated", "dir": "desc"}

    def test_a_header_keeps_the_filters_and_goes_back_to_the_first_page(self) -> None:
        params = AllProjectsParams.from_args({
            "sort": "title",
            "dir": "asc",
            "q": "panel",
            "page": "3",
            "per_page": "50",
        })

        assert params.aria_sort("title") == "ascending"
        assert params.sort_args("title") == {"q": "panel", "sort": "title", "dir": "desc", "per_page": 50}

    def test_the_filter_form_keeps_the_sort_and_page_size(self) -> None:
        params = AllProjectsParams.from_args({"sort": "updated", "dir": "asc", "per_page": "50", "status": "all"})

        assert params.form_kept_args() == {"sort": "updated", "dir": "asc", "per_page": 50}
        assert AllProjectsParams().form_kept_args() == {}


class TestListYourProjects:
    def _member(self, user: User, assembly: Assembly, role: AssemblyRole) -> None:
        user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))

    def test_the_cards_are_the_users_own_projects_newest_first(self, uow):
        user = _user(uow, GlobalRole.USER)
        older = _assembly(uow, "Older", day=1)
        newer = _assembly(uow, "Newer", day=5)
        _assembly(uow, "Someone else's", day=3)
        for assembly in (older, newer):
            self._member(user, assembly, AssemblyRole.READ_ONLY)

        cards = list_your_projects(uow, user.id)

        assert [card.assembly.title for card in cards] == ["Newer", "Older"]

    def test_archived_ones_come_on_request(self, uow):
        user = _user(uow, GlobalRole.USER)
        active = _assembly(uow, "Active one")
        archived = _assembly(uow, "Archived one", status=AssemblyStatus.ARCHIVED)
        for assembly in (active, archived):
            self._member(user, assembly, AssemblyRole.READ_ONLY)

        assert [c.assembly.title for c in list_your_projects(uow, user.id)] == ["Active one"]
        assert [c.assembly.title for c in list_your_projects(uow, user.id, AssemblyStatus.ARCHIVED)] == ["Archived one"]

    def test_only_who_may_archive_gets_a_cards_menu(self, uow):
        user = _user(uow, GlobalRole.USER)
        managed = _assembly(uow, "Managed", day=2)
        read = _assembly(uow, "Read only", day=1)
        self._member(user, managed, AssemblyRole.ASSEMBLY_MANAGER)
        self._member(user, read, AssemblyRole.READ_ONLY)

        cards = {card.assembly.title: card for card in list_your_projects(uow, user.id)}

        assert cards["Managed"].can_archive is True
        assert cards["Read only"].can_archive is False

    def test_an_admin_may_archive_every_card_they_hold_a_role_on(self, uow):
        admin = _user(uow, GlobalRole.ADMIN)
        assembly = _assembly(uow, "Theirs")
        self._member(admin, assembly, AssemblyRole.READ_ONLY)

        [card] = list_your_projects(uow, admin.id)

        assert card.can_archive is True

    def test_each_card_counts_its_published_pages(self, uow):
        user = _user(uow, GlobalRole.USER)
        assembly = _assembly(uow, "Panel")
        self._member(user, assembly, AssemblyRole.ASSEMBLY_MANAGER)
        for name, status in [
            ("English", RegistrationPageStatus.PUBLISHED),
            ("Welsh", RegistrationPageStatus.PUBLISHED),
            ("Draft", RegistrationPageStatus.TEST),
            ("Old", RegistrationPageStatus.CLOSED),
        ]:
            uow.registration_pages.add(
                RegistrationPage(assembly_id=assembly.id, name=name, url_slug=name.lower(), status=status)
            )

        [card] = list_your_projects(uow, user.id)

        assert card.published_pages_count == 2

    def test_user_not_found(self, uow):
        with pytest.raises(UserNotFoundError):
            list_your_projects(uow, uuid.uuid4())
