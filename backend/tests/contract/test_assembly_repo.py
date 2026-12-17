"""ABOUTME: Contract tests for AssemblyRepository.
ABOUTME: Each test runs against both fake and SQL backends to verify identical behaviour."""

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from opendlp.domain.registration_page import RegistrationPageStatus
from opendlp.domain.value_objects import AssemblyStatus, GlobalRole
from opendlp.service_layer.repositories import AssemblyListQuery, AssemblySort
from tests.contract.conftest import ContractBackend, make_assembly

if TYPE_CHECKING:
    from opendlp.domain.assembly import Assembly


def _add_assembly(backend: ContractBackend, **kwargs: Any) -> Assembly:
    assembly = make_assembly(**kwargs)
    backend.repo.add(assembly)
    backend.commit()
    return assembly


class TestAddAndGet:
    def test_add_and_get_by_id(self, assembly_repo_backend: ContractBackend):
        assembly = _add_assembly(assembly_repo_backend, title="Test Assembly")

        retrieved = assembly_repo_backend.repo.get(assembly.id)
        assert retrieved is not None
        assert retrieved.title == "Test Assembly"

    def test_get_nonexistent_returns_none(self, assembly_repo_backend: ContractBackend):
        assert assembly_repo_backend.repo.get(uuid.uuid4()) is None

    def test_all_returns_added_assemblies(self, assembly_repo_backend: ContractBackend):
        a1 = _add_assembly(assembly_repo_backend, title="Assembly 1")
        a2 = _add_assembly(assembly_repo_backend, title="Assembly 2")

        all_assemblies = list(assembly_repo_backend.repo.all())
        ids = {a.id for a in all_assemblies}
        assert a1.id in ids
        assert a2.id in ids

    def test_questions_updated_at_round_trips(self, assembly_repo_backend: ContractBackend):
        assembly = make_assembly()
        assembly.mark_questions_changed()
        assembly_repo_backend.repo.add(assembly)
        assembly_repo_backend.commit()

        retrieved = assembly_repo_backend.repo.get(assembly.id)

        assert retrieved is not None
        assert retrieved.questions_updated_at == assembly.questions_updated_at


class TestGetActiveAssemblies:
    def test_returns_only_active(self, assembly_repo_backend: ContractBackend):
        active = _add_assembly(assembly_repo_backend, title="Active", status=AssemblyStatus.ACTIVE)
        _add_assembly(assembly_repo_backend, title="Archived", status=AssemblyStatus.ARCHIVED)

        results = list(assembly_repo_backend.repo.get_active_assemblies())
        assert len(results) == 1
        assert results[0].id == active.id

    def test_returns_empty_when_none_active(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Archived", status=AssemblyStatus.ARCHIVED)

        results = list(assembly_repo_backend.repo.get_active_assemblies())
        assert len(results) == 0


class TestGetAssembliesByStatus:
    def test_returns_matching_status(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Active 1", status=AssemblyStatus.ACTIVE)
        _add_assembly(assembly_repo_backend, title="Active 2", status=AssemblyStatus.ACTIVE)
        _add_assembly(assembly_repo_backend, title="Archived", status=AssemblyStatus.ARCHIVED)

        active = list(assembly_repo_backend.repo.get_assemblies_by_status(AssemblyStatus.ACTIVE))
        assert len(active) == 2

        archived = list(assembly_repo_backend.repo.get_assemblies_by_status(AssemblyStatus.ARCHIVED))
        assert len(archived) == 1
        assert archived[0].title == "Archived"

    def test_returns_empty_when_none_match(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Active", status=AssemblyStatus.ACTIVE)

        results = list(assembly_repo_backend.repo.get_assemblies_by_status(AssemblyStatus.ARCHIVED))
        assert len(results) == 0

    def test_orders_newest_first(self, assembly_repo_backend: ContractBackend):
        _add_assembly(
            assembly_repo_backend,
            title="Older",
            status=AssemblyStatus.ARCHIVED,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        _add_assembly(
            assembly_repo_backend,
            title="Newer",
            status=AssemblyStatus.ARCHIVED,
            created_at=datetime(2026, 6, 1, tzinfo=UTC),
        )

        results = list(assembly_repo_backend.repo.get_assemblies_by_status(AssemblyStatus.ARCHIVED))
        assert [assembly.title for assembly in results] == ["Newer", "Older"]


class TestSearchByTitle:
    def test_finds_by_partial_match(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Climate Change Assembly")
        _add_assembly(assembly_repo_backend, title="Healthcare Assembly")

        results = list(assembly_repo_backend.repo.search_by_title("climate"))
        assert len(results) == 1
        assert results[0].title == "Climate Change Assembly"

    def test_case_insensitive(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Healthcare Assembly")

        results = list(assembly_repo_backend.repo.search_by_title("HEALTHCARE"))
        assert len(results) == 1
        assert results[0].title == "Healthcare Assembly"

    def test_matches_all_containing_term(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Climate Assembly")
        _add_assembly(assembly_repo_backend, title="Healthcare Assembly")
        _add_assembly(assembly_repo_backend, title="Education Assembly")

        results = list(assembly_repo_backend.repo.search_by_title("assembly"))
        assert len(results) == 3

    def test_returns_empty_for_no_match(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Climate Assembly")

        results = list(assembly_repo_backend.repo.search_by_title("nonexistent"))
        assert len(results) == 0

    def test_excludes_archived_assemblies(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Climate Assembly")
        _add_assembly(assembly_repo_backend, title="Climate Jury", status=AssemblyStatus.ARCHIVED)

        results = list(assembly_repo_backend.repo.search_by_title("climate"))
        assert [assembly.title for assembly in results] == ["Climate Assembly"]

    def test_orders_newest_first(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Older panel", created_at=datetime(2026, 1, 1, tzinfo=UTC))
        _add_assembly(assembly_repo_backend, title="Newer panel", created_at=datetime(2026, 6, 1, tzinfo=UTC))

        results = list(assembly_repo_backend.repo.search_by_title("panel"))
        assert [assembly.title for assembly in results] == ["Newer panel", "Older panel"]


class TestGetAssembliesForUser:
    """A role lookup, deliberately not a permission check.

    Who is entitled to see more than the assemblies they hold a role on is
    decided in service_layer.permissions, so no global role - admin included -
    changes what this returns.
    """

    def test_returns_the_assemblies_the_user_holds_a_role_on(self, assembly_repo_backend: ContractBackend):
        user = assembly_repo_backend.make_user()
        theirs = _add_assembly(assembly_repo_backend, title="Theirs")
        _add_assembly(assembly_repo_backend, title="Someone else's")
        assembly_repo_backend.grant_assembly_role(user, theirs)

        results = list(assembly_repo_backend.repo.get_assemblies_for_user(user.id))
        assert [assembly.title for assembly in results] == ["Theirs"]

    def test_returns_empty_for_a_user_with_no_roles(self, assembly_repo_backend: ContractBackend):
        user = assembly_repo_backend.make_user()
        _add_assembly(assembly_repo_backend, title="Someone else's")

        assert list(assembly_repo_backend.repo.get_assemblies_for_user(user.id)) == []

    def test_an_admin_gets_no_special_treatment(self, assembly_repo_backend: ContractBackend):
        """The global role is not this method's business."""
        admin = assembly_repo_backend.make_user(global_role=GlobalRole.ADMIN)
        _add_assembly(assembly_repo_backend, title="Not theirs")

        assert list(assembly_repo_backend.repo.get_assemblies_for_user(admin.id)) == []

    def test_returns_empty_for_a_user_id_that_names_nobody(self, assembly_repo_backend: ContractBackend):
        _add_assembly(assembly_repo_backend, title="Someone else's")

        assert list(assembly_repo_backend.repo.get_assemblies_for_user(uuid.uuid4())) == []

    def test_excludes_archived_assemblies(self, assembly_repo_backend: ContractBackend):
        user = assembly_repo_backend.make_user()
        archived = _add_assembly(assembly_repo_backend, title="Archived", status=AssemblyStatus.ARCHIVED)
        assembly_repo_backend.grant_assembly_role(user, archived)

        assert list(assembly_repo_backend.repo.get_assemblies_for_user(user.id)) == []

    def test_orders_newest_first(self, assembly_repo_backend: ContractBackend):
        user = assembly_repo_backend.make_user()
        older = _add_assembly(
            assembly_repo_backend,
            title="Older",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        newer = _add_assembly(
            assembly_repo_backend,
            title="Newer",
            created_at=datetime(2026, 6, 1, tzinfo=UTC),
        )
        assembly_repo_backend.grant_assembly_role(user, older)
        assembly_repo_backend.grant_assembly_role(user, newer)

        results = list(assembly_repo_backend.repo.get_assemblies_for_user(user.id))
        assert [assembly.title for assembly in results] == ["Newer", "Older"]

    def test_returns_the_archived_ones_when_asked(self, assembly_repo_backend: ContractBackend):
        user = assembly_repo_backend.make_user()
        archived = _add_assembly(assembly_repo_backend, title="Archived", status=AssemblyStatus.ARCHIVED)
        active = _add_assembly(assembly_repo_backend, title="Active")
        _add_assembly(assembly_repo_backend, title="Someone else's archive", status=AssemblyStatus.ARCHIVED)
        assembly_repo_backend.grant_assembly_role(user, archived)
        assembly_repo_backend.grant_assembly_role(user, active)

        results = list(assembly_repo_backend.repo.get_assemblies_for_user(user.id, status=AssemblyStatus.ARCHIVED))
        assert [assembly.title for assembly in results] == ["Archived"]


class TestCreatedByUserId:
    def test_round_trips_the_creator(self, assembly_repo_backend: ContractBackend):
        creator = assembly_repo_backend.make_user()
        assembly = _add_assembly(assembly_repo_backend, created_by_user_id=creator.id)

        retrieved = assembly_repo_backend.repo.get(assembly.id)
        assert retrieved is not None
        assert retrieved.created_by_user_id == creator.id

    def test_round_trips_no_creator(self, assembly_repo_backend: ContractBackend):
        """Assemblies made before the column existed, and any whose creator was deleted."""
        assembly = _add_assembly(assembly_repo_backend)

        retrieved = assembly_repo_backend.repo.get(assembly.id)
        assert retrieved is not None
        assert retrieved.created_by_user_id is None


class TestListPage:
    """The All projects listing: filters, sorts and pages identically in SQL and in the fake."""

    @staticmethod
    def _dated(backend: ContractBackend, title: str, day: int, **kwargs: Any) -> Assembly:
        return _add_assembly(
            backend,
            title=title,
            created_at=datetime(2026, 1, day, tzinfo=UTC),
            updated_at=datetime(2026, 2, 28 - day, tzinfo=UTC),
            **kwargs,
        )

    def _titles(self, backend: ContractBackend, query: AssemblyListQuery, limit: int = 50, offset: int = 0):
        assemblies, total = backend.repo.list_page(query, limit=limit, offset=offset)
        return [a.title for a in assemblies], total

    def test_defaults_to_active_projects_newest_first(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "Old", 1)
        self._dated(assembly_repo_backend, "New", 3)
        self._dated(assembly_repo_backend, "Archived", 2, status=AssemblyStatus.ARCHIVED)

        assert self._titles(assembly_repo_backend, AssemblyListQuery()) == (["New", "Old"], 2)

    def test_status_filters(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "Active", 1)
        self._dated(assembly_repo_backend, "Archived", 2, status=AssemblyStatus.ARCHIVED)

        archived = AssemblyListQuery(status=AssemblyStatus.ARCHIVED)
        assert self._titles(assembly_repo_backend, archived) == (["Archived"], 1)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(status=None)) == (["Archived", "Active"], 2)

    def test_sorts_by_updated_and_by_title_either_way(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "banana", 1)
        self._dated(assembly_repo_backend, "Apple", 2)
        self._dated(assembly_repo_backend, "cherry", 3)

        def titles(sort: AssemblySort, descending: bool) -> list[str]:
            return self._titles(assembly_repo_backend, AssemblyListQuery(sort=sort, descending=descending))[0]

        # updated_at runs the other way from created_at in _dated.
        assert titles(AssemblySort.UPDATED, True) == ["banana", "Apple", "cherry"]
        assert titles(AssemblySort.CREATED, False) == ["banana", "Apple", "cherry"]
        # Case is ignored.
        assert titles(AssemblySort.TITLE, False) == ["Apple", "banana", "cherry"]
        assert titles(AssemblySort.TITLE, True) == ["cherry", "banana", "Apple"]

    def test_pages_and_counts_every_match(self, assembly_repo_backend: ContractBackend):
        for day in range(1, 6):
            self._dated(assembly_repo_backend, f"P{day}", day)

        assert self._titles(assembly_repo_backend, AssemblyListQuery(), limit=2, offset=0) == (["P5", "P4"], 5)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(), limit=2, offset=4) == (["P1"], 5)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(), limit=2, offset=10) == ([], 5)

    def test_breaks_ties_by_id_so_pages_do_not_overlap(self, assembly_repo_backend: ContractBackend):
        same_title = [_add_assembly(assembly_repo_backend, title="Same") for _ in range(4)]
        query = AssemblyListQuery(sort=AssemblySort.TITLE)

        first, _ = assembly_repo_backend.repo.list_page(query, limit=2, offset=0)
        second, _ = assembly_repo_backend.repo.list_page(query, limit=2, offset=2)

        assert [a.id for a in first + second] == sorted(a.id for a in same_title)

    def test_registration_published_filter(self, assembly_repo_backend: ContractBackend):
        live = self._dated(assembly_repo_backend, "Live", 1)
        test_only = self._dated(assembly_repo_backend, "Test only", 2)
        self._dated(assembly_repo_backend, "No pages", 3)
        assembly_repo_backend.make_registration_page(assembly_id=live.id, status=RegistrationPageStatus.PUBLISHED)
        assembly_repo_backend.make_registration_page(assembly_id=live.id, status=RegistrationPageStatus.CLOSED)
        assembly_repo_backend.make_registration_page(assembly_id=test_only.id, status=RegistrationPageStatus.TEST)

        published = AssemblyListQuery(registration_published=True)
        unpublished = AssemblyListQuery(registration_published=False)
        assert self._titles(assembly_repo_backend, published) == (["Live"], 1)
        assert self._titles(assembly_repo_backend, unpublished) == (["No pages", "Test only"], 2)

    def test_member_user_id_filter(self, assembly_repo_backend: ContractBackend):
        theirs = self._dated(assembly_repo_backend, "Theirs", 1)
        self._dated(assembly_repo_backend, "Not theirs", 2)
        member = assembly_repo_backend.make_user(email="pat@example.com")
        assembly_repo_backend.grant_assembly_role(member, theirs)

        assert self._titles(assembly_repo_backend, AssemblyListQuery(member_user_id=member.id)) == (["Theirs"], 1)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(member_user_id=uuid.uuid4())) == ([], 0)

    def test_search_matches_the_title_in_part_and_ignoring_case(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "Lisbon Climate Panel", 1)
        self._dated(assembly_repo_backend, "Porto Housing Jury", 2)

        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="climate")) == (["Lisbon Climate Panel"], 1)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="PORTO")) == (["Porto Housing Jury"], 1)

    def test_search_matches_a_registration_page_slug_or_short_slug(self, assembly_repo_backend: ContractBackend):
        lisbon = self._dated(assembly_repo_backend, "Lisbon", 1)
        porto = self._dated(assembly_repo_backend, "Porto", 2)
        self._dated(assembly_repo_backend, "Faro", 3)
        assembly_repo_backend.make_registration_page(assembly_id=lisbon.id, url_slug="climate-2026")
        # A second page of the same project matches as well, and the project is listed once.
        assembly_repo_backend.make_registration_page(assembly_id=lisbon.id, url_slug="climate-2026-pt")
        assembly_repo_backend.make_registration_page(assembly_id=porto.id, url_slug="housing", short_url_slug="hj26")

        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="CLIMATE-2026")) == (["Lisbon"], 1)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="hj2")) == (["Porto"], 1)

    def test_search_keeps_the_other_filters(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "Panel A", 1)
        self._dated(assembly_repo_backend, "Panel B", 2, status=AssemblyStatus.ARCHIVED)

        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="panel")) == (["Panel A"], 1)
        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="panel", status=None)) == (
            ["Panel B", "Panel A"],
            2,
        )

    def test_search_takes_wildcards_literally(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "100% renewable", 1)
        self._dated(assembly_repo_backend, "100 percent", 2)
        self._dated(assembly_repo_backend, "net_zero", 3)
        self._dated(assembly_repo_backend, "netzero", 4)
        self._dated(assembly_repo_backend, "back\\slash", 5)

        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="0%"))[0] == ["100% renewable"]
        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="t_z"))[0] == ["net_zero"]
        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="k\\s"))[0] == ["back\\slash"]

    def test_search_that_matches_nothing_gives_an_empty_page(self, assembly_repo_backend: ContractBackend):
        self._dated(assembly_repo_backend, "Something", 1)

        assert self._titles(assembly_repo_backend, AssemblyListQuery(search="nothing")) == ([], 0)
