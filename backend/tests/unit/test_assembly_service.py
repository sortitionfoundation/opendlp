"""ABOUTME: Unit tests for assembly service layer operations
ABOUTME: Tests assembly creation, updates, permissions, and lifecycle management with fake repositories"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from opendlp.domain.assembly import Assembly, AssemblyGSheet, SelectionRunRecord
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageAction, RegistrationPageStatus
from opendlp.domain.respondents import Respondent
from opendlp.domain.selection_settings import SelectionSettings
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import (
    AssemblyRole,
    AssemblyStatus,
    DataSource,
    GlobalRole,
    SelectionRunStatus,
    SelectionTaskType,
)
from opendlp.service_layer import assembly_service, target_service
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    AssemblyTitleTaken,
    CannotArchiveWhileTaskRunning,
    CannotArchiveWithPublishedPages,
    GoogleSheetConfigNotFoundError,
    InsufficientPermissions,
    UserNotFoundError,
)
from tests.data import VALID_GSHEET_URL


class TestCreateAssembly:
    """Test assembly creation functionality."""

    def test_create_assembly_success_admin(self, uow):
        """Test successful assembly creation by admin."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)

        assembly = assembly_service.create_assembly(
            uow=uow,
            title="Test Assembly",
            created_by_user_id=admin_user.id,
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert assembly.title == "Test Assembly"
        assert assembly.question == "Test question?"
        assert assembly.first_assembly_date == future_date
        assert assembly.status == AssemblyStatus.ACTIVE
        assert len(uow.assemblies.all()) == 1

    def test_create_assembly_success_organiser(self, uow):
        """Test successful assembly creation by an organiser."""
        organiser_user = User(
            email="organiser@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(organiser_user)

        future_date = date.today() + timedelta(days=30)

        assembly = assembly_service.create_assembly(
            uow=uow,
            title="Test Assembly",
            created_by_user_id=organiser_user.id,
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert assembly.title == "Test Assembly"

    def test_creator_becomes_assembly_manager(self, uow):
        """An organiser can reach what they create, which needs a role on it."""
        organiser_user = User(
            email="organiser@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(organiser_user)

        assembly = assembly_service.create_assembly(
            uow=uow, title="Test Assembly", created_by_user_id=organiser_user.id
        )

        assert organiser_user.get_assembly_role(assembly.id) == AssemblyRole.ASSEMBLY_MANAGER

    def test_admin_creator_also_becomes_assembly_manager(self, uow):
        """Uniform with an organiser - the case most likely to regress if a branch reappears."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        assembly = assembly_service.create_assembly(uow=uow, title="Test Assembly", created_by_user_id=admin_user.id)

        assert admin_user.get_assembly_role(assembly.id) == AssemblyRole.ASSEMBLY_MANAGER

    def test_creator_is_recorded_on_the_assembly(self, uow):
        organiser_user = User(
            email="organiser@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(organiser_user)

        assembly = assembly_service.create_assembly(
            uow=uow, title="Test Assembly", created_by_user_id=organiser_user.id
        )

        assert assembly.created_by_user_id == organiser_user.id

    def test_create_assembly_insufficient_permissions(self, uow):
        """Test assembly creation fails for regular user."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)

        with pytest.raises(InsufficientPermissions):
            assembly_service.create_assembly(
                uow=uow,
                title="Test Assembly",
                created_by_user_id=regular_user.id,
                question="Test question?",
                first_assembly_date=future_date,
            )

    def test_create_assembly_user_not_found(self, uow):
        """Test assembly creation fails when user not found."""
        future_date = date.today() + timedelta(days=30)

        with pytest.raises(UserNotFoundError) as exc_info:
            assembly_service.create_assembly(
                uow=uow,
                title="Test Assembly",
                created_by_user_id=uuid.uuid4(),
                question="Test question?",
                first_assembly_date=future_date,
            )

        assert "not found" in str(exc_info.value)

    def test_create_assembly_minimal_data(self, uow):
        """Test creating assembly with only required fields."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        assembly = assembly_service.create_assembly(
            uow=uow,
            title="Minimal Assembly",
            created_by_user_id=admin_user.id,
        )

        assert assembly.title == "Minimal Assembly"
        assert assembly.question == ""
        assert assembly.first_assembly_date is None
        assert assembly.status == AssemblyStatus.ACTIVE
        assert len(uow.assemblies.all()) == 1


class TestUpdateAssembly:
    """Test assembly update functionality."""

    def test_an_update_moves_updated_at(self, uow):
        """The details page shows when the project last changed, so a change has to record it."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)
        assembly = Assembly(title="Original Title")
        uow.assemblies.add(assembly)
        before = assembly.updated_at

        assembly_service.update_assembly(uow, assembly.id, admin_user.id, title="Updated Title")

        assert uow.assemblies.get(assembly.id).updated_at > before

    def test_an_update_that_leaves_the_panel_size_reports_no_moved_targets(self, uow):
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)
        assembly = Assembly(title="Original Title", number_to_select=20)
        uow.assemblies.add(assembly)

        updated, changes = assembly_service.update_assembly_reporting_changes(
            uow, assembly.id, admin_user.id, title="Updated Title", number_to_select=20
        )

        assert updated.title == "Updated Title"
        assert changes == []

    def test_a_new_panel_size_with_no_targets_reports_no_moved_targets(self, uow):
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)
        assembly = Assembly(title="Original Title", number_to_select=20)
        uow.assemblies.add(assembly)

        updated, changes = assembly_service.update_assembly_reporting_changes(
            uow, assembly.id, admin_user.id, number_to_select=40
        )

        assert updated.number_to_select == 40
        assert changes == []

    def test_update_assembly_success_admin(self, uow):
        """Test successful assembly update by admin."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Original Title",
            question="Original question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        updated_assembly = assembly_service.update_assembly(
            uow=uow,
            assembly_id=assembly.id,
            user_id=admin_user.id,
            title="Updated Title",
            question="Updated question?",
        )

        assert updated_assembly.title == "Updated Title"
        assert updated_assembly.question == "Updated question?"

    def test_update_assembly_success_assembly_manager(self, uow):
        """Test successful assembly update by assembly manager."""
        manager_user = User(email="manager@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(manager_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add assembly role
        assembly_role = UserAssemblyRole(
            user_id=manager_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.ASSEMBLY_MANAGER,
        )
        manager_user.assembly_roles.append(assembly_role)

        updated_assembly = assembly_service.update_assembly(
            uow=uow, assembly_id=assembly.id, user_id=manager_user.id, title="Updated Title"
        )

        assert updated_assembly.title == "Updated Title"

    def test_update_assembly_insufficient_permissions(self, uow):
        """Test assembly update fails for user without permissions."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions):
            assembly_service.update_assembly(
                uow=uow, assembly_id=assembly.id, user_id=regular_user.id, title="Updated Title"
            )

    def test_update_assembly_not_found(self, uow):
        """Test assembly update fails when assembly not found."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        with pytest.raises(AssemblyNotFoundError) as exc_info:
            assembly_service.update_assembly(
                uow=uow, assembly_id=uuid.uuid4(), user_id=admin_user.id, title="Updated Title"
            )

        assert "Assembly" in str(exc_info.value)
        assert "not found" in str(exc_info.value)


class TestTitleRule:
    """A title may not match an unarchived assembly the acting user can see."""

    @staticmethod
    def _organiser(uow, email="organiser@example.com"):
        user = User(email=email, global_role=GlobalRole.ORGANISER, password_hash="hash")
        uow.users.add(user)
        return user

    @staticmethod
    def _admin(uow):
        user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(user)
        return user

    @staticmethod
    def _assembly_with_role(uow, user, title):
        assembly = Assembly(title=title)
        uow.assemblies.add(assembly)
        user.assembly_roles.append(
            UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)
        )
        return assembly

    def test_create_refused_when_user_has_project_with_same_title(self, uow):
        organiser = self._organiser(uow)
        self._assembly_with_role(uow, organiser, "Climate Assembly")

        with pytest.raises(AssemblyTitleTaken) as exc_info:
            assembly_service.create_assembly(uow=uow, title="Climate Assembly", created_by_user_id=organiser.id)

        assert "Climate Assembly" in exc_info.value.user_msg()

    def test_match_ignores_case_and_surrounding_whitespace(self, uow):
        organiser = self._organiser(uow)
        self._assembly_with_role(uow, organiser, "Climate Assembly")

        with pytest.raises(AssemblyTitleTaken):
            assembly_service.create_assembly(uow=uow, title="  climate ASSEMBLY ", created_by_user_id=organiser.id)

    def test_create_allowed_when_matching_project_is_not_visible_to_user(self, uow):
        """An organiser cannot see another organiser's project, so its title is no clash - and is not revealed."""
        other = self._organiser(uow, email="other@example.com")
        self._assembly_with_role(uow, other, "Climate Assembly")
        organiser = self._organiser(uow)

        assembly = assembly_service.create_assembly(uow=uow, title="Climate Assembly", created_by_user_id=organiser.id)

        assert assembly.title == "Climate Assembly"

    def test_admin_clashes_with_any_unarchived_project(self, uow):
        other = self._organiser(uow, email="other@example.com")
        self._assembly_with_role(uow, other, "Climate Assembly")
        admin = self._admin(uow)

        with pytest.raises(AssemblyTitleTaken):
            assembly_service.create_assembly(uow=uow, title="Climate Assembly", created_by_user_id=admin.id)

    def test_create_allowed_when_matching_project_is_archived(self, uow):
        organiser = self._organiser(uow)
        archived = self._assembly_with_role(uow, organiser, "Climate Assembly")
        archived.archive()

        assembly = assembly_service.create_assembly(uow=uow, title="Climate Assembly", created_by_user_id=organiser.id)

        assert assembly.title == "Climate Assembly"

    def test_rename_refused_when_title_taken(self, uow):
        organiser = self._organiser(uow)
        self._assembly_with_role(uow, organiser, "Climate Assembly")
        second = self._assembly_with_role(uow, organiser, "Climate Assembly 2")

        with pytest.raises(AssemblyTitleTaken):
            assembly_service.update_assembly(
                uow=uow, assembly_id=second.id, user_id=organiser.id, title="Climate Assembly"
            )

        assert second.title == "Climate Assembly 2"

    def test_rename_to_a_change_of_case_of_own_title_allowed(self, uow):
        organiser = self._organiser(uow)
        assembly = self._assembly_with_role(uow, organiser, "Climate assembly")

        updated = assembly_service.update_assembly(
            uow=uow, assembly_id=assembly.id, user_id=organiser.id, title="Climate Assembly"
        )

        assert updated.title == "Climate Assembly"

    def test_edit_of_already_duplicated_title_allowed_when_title_unchanged(self, uow):
        """Duplicates from before the rule must not block edits that leave the title alone."""
        organiser = self._organiser(uow)
        self._assembly_with_role(uow, organiser, "Climate Assembly")
        duplicate = self._assembly_with_role(uow, organiser, "Climate Assembly")

        updated = assembly_service.update_assembly(
            uow=uow, assembly_id=duplicate.id, user_id=organiser.id, title="Climate Assembly", question="New?"
        )

        assert updated.question == "New?"

    def test_is_title_available_excludes_given_assembly(self, uow):
        organiser = self._organiser(uow)
        assembly = self._assembly_with_role(uow, organiser, "Climate Assembly")

        assert not assembly_service.is_title_available(uow, organiser.id, "Climate Assembly")
        assert assembly_service.is_title_available(
            uow, organiser.id, "Climate Assembly", exclude_assembly_id=assembly.id
        )


class TestListAssemblies:
    """list_assemblies lists every assembly with its data source, filtered by membership and archive status."""

    def test_lists_every_active_assembly_with_data_source(self, uow):
        empty = Assembly(title="Empty")
        with_gsheet = Assembly(title="Sheet", gsheet=AssemblyGSheet(assembly_id=uuid.uuid4(), url=VALID_GSHEET_URL))
        with_respondents = Assembly(title="Database")
        sheet_chosen = Assembly(title="Sheet chosen", data_source=DataSource.GSHEET)
        archived = Assembly(title="Archived")
        archived.archive()
        for assembly in (empty, with_gsheet, with_respondents, sheet_chosen, archived):
            uow.assemblies.add(assembly)
        uow.respondents.add(Respondent(assembly_id=with_respondents.id, external_id="r1"))

        sources = {listing.assembly.title: listing.data_source for listing in assembly_service.list_assemblies(uow)}

        assert sources == {"Empty": "csv", "Sheet": "gsheet", "Database": "csv", "Sheet chosen": "gsheet"}

    def test_include_archived(self, uow):
        archived = Assembly(title="Archived")
        archived.archive()
        uow.assemblies.add(archived)

        listings = assembly_service.list_assemblies(uow, include_archived=True)

        assert [listing.assembly.title for listing in listings] == ["Archived"]

    def test_member_filter_keeps_only_assemblies_with_a_role_even_for_an_admin(self, uow):
        """An admin can see everything, but membership is about roles."""
        admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin)
        theirs = Assembly(title="Theirs")
        uow.assemblies.add(theirs)
        uow.assemblies.add(Assembly(title="Not theirs"))
        admin.assembly_roles.append(
            UserAssemblyRole(user_id=admin.id, assembly_id=theirs.id, role=AssemblyRole.ASSEMBLY_MANAGER)
        )

        listings = assembly_service.list_assemblies(uow, member_user_id=admin.id)

        assert [listing.assembly.title for listing in listings] == ["Theirs"]


class TestGetAssemblyWithPermissions:
    """Test assembly retrieval with permission checks."""

    def test_get_assembly_success_admin(self, uow):
        """Test successful assembly retrieval by admin."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        retrieved_assembly = assembly_service.get_assembly_with_permissions(
            uow=uow, assembly_id=assembly.id, user_id=admin_user.id
        )

        assert retrieved_assembly == assembly

    def test_get_assembly_success_with_role(self, uow):
        """Test successful assembly retrieval by user with assembly role."""
        user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add assembly role
        assembly_role = UserAssemblyRole(
            user_id=user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.CONFIRMATION_CALLER,
        )
        user.assembly_roles.append(assembly_role)

        retrieved_assembly = assembly_service.get_assembly_with_permissions(
            uow=uow, assembly_id=assembly.id, user_id=user.id
        )

        assert retrieved_assembly == assembly

    def test_get_assembly_insufficient_permissions(self, uow):
        """Test assembly retrieval fails without permissions."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions):
            assembly_service.get_assembly_with_permissions(uow=uow, assembly_id=assembly.id, user_id=regular_user.id)


def _admin(uow) -> User:
    admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    uow.users.add(admin)
    return admin


def _member(uow, assembly: Assembly, role: AssemblyRole) -> User:
    """A user whose only standing on the assembly is this role on it."""
    user = User(email=f"{role.value}@example.com", global_role=GlobalRole.USER, password_hash="hash")
    user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
    uow.users.add(user)
    return user


def _registration_page(uow, assembly: Assembly, name: str, status: RegistrationPageStatus) -> RegistrationPage:
    page = RegistrationPage(assembly_id=assembly.id, name=name, url_slug=name.lower().replace(" ", "-"), status=status)
    uow.registration_pages.add(page)
    return page


class TestArchiveAssembly:
    """Test assembly archival functionality."""

    def test_archive_assembly_success(self, uow):
        """Test successful assembly archival."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        archived_assembly = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin_user.id)

        assert archived_assembly.status == AssemblyStatus.ARCHIVED

    def test_archive_assembly_insufficient_permissions(self, uow):
        """Test assembly archival fails without permissions."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions):
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=regular_user.id)

    def test_the_projects_manager_can_archive_it(self, uow):
        assembly = Assembly(title="Managed")
        uow.assemblies.add(assembly)
        manager = _member(uow, assembly, AssemblyRole.ASSEMBLY_MANAGER)

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=manager.id)

        assert archived.status == AssemblyStatus.ARCHIVED
        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ARCHIVED

    @pytest.mark.parametrize("role", [AssemblyRole.CONFIRMATION_CALLER, AssemblyRole.READ_ONLY])
    def test_other_team_members_are_refused(self, uow, role):
        assembly = Assembly(title="Not theirs to archive")
        uow.assemblies.add(assembly)
        member = _member(uow, assembly, role)

        with pytest.raises(InsufficientPermissions):
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=member.id)

        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ACTIVE

    def test_archiving_marks_the_project_updated_and_returns_a_detached_copy(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Finished", updated_at=datetime(2026, 1, 1, tzinfo=UTC))
        uow.assemblies.add(assembly)

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert archived is not uow.assemblies.get(assembly.id)
        assert uow.assemblies.get(assembly.id).updated_at > datetime(2026, 1, 1, tzinfo=UTC)

    def test_a_published_page_refuses_it_and_names_the_published_pages(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)
        _registration_page(uow, assembly, "Welsh", RegistrationPageStatus.PUBLISHED)
        _registration_page(uow, assembly, "Draft", RegistrationPageStatus.TEST)
        _registration_page(uow, assembly, "Last year", RegistrationPageStatus.CLOSED)

        with pytest.raises(CannotArchiveWithPublishedPages) as exc_info:
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert exc_info.value.page_names == ["English", "Welsh"]
        assert exc_info.value.user_msg() == (
            "The registration pages 'English', 'Welsh' are published. Close them before archiving this project."
        )
        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ACTIVE

    def test_the_refusal_names_a_single_page_in_the_singular(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)

        with pytest.raises(CannotArchiveWithPublishedPages) as exc_info:
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert exc_info.value.user_msg() == (
            "The registration page 'English' is published. Close it before archiving this project."
        )

    def test_test_pages_are_closed_and_closed_pages_stay_as_they_are(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Done recruiting")
        uow.assemblies.add(assembly)
        draft = _registration_page(uow, assembly, "Draft", RegistrationPageStatus.TEST)
        closed = _registration_page(uow, assembly, "Closed", RegistrationPageStatus.CLOSED)

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert archived.status == AssemblyStatus.ARCHIVED
        stored_draft = uow.registration_pages.get(draft.id)
        assert stored_draft.status == RegistrationPageStatus.CLOSED
        assert stored_draft.url_slug == "draft"
        assert stored_draft.activity[-1].text == "Closed when the project was archived"
        assert uow.registration_pages.get(closed.id).status == RegistrationPageStatus.CLOSED
        assert uow.registration_pages.get(closed.id).activity == []

    @pytest.mark.parametrize("status", [SelectionRunStatus.PENDING, SelectionRunStatus.RUNNING])
    def test_refused_while_a_writing_task_is_unfinished(self, uow, status):
        admin = _admin(uow)
        assembly = Assembly(title="Selecting")
        uow.assemblies.add(assembly)
        uow.selection_run_records.add(
            SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=uuid.uuid4(),
                task_type=SelectionTaskType.SELECT_FROM_DB,
                status=status,
            )
        )

        with pytest.raises(CannotArchiveWhileTaskRunning) as exc_info:
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ACTIVE
        assert "still running on this project" in exc_info.value.user_msg()

    def test_a_finished_task_does_not_stop_it(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Selected")
        uow.assemblies.add(assembly)
        uow.selection_run_records.add(
            SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=uuid.uuid4(),
                task_type=SelectionTaskType.SELECT_FROM_DB,
                status=SelectionRunStatus.COMPLETED,
            )
        )

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert archived.status == AssemblyStatus.ARCHIVED

    def test_an_archived_project_is_left_as_it_is(self, uow):
        admin = _admin(uow)
        archived_at = datetime(2026, 1, 1, tzinfo=UTC)
        assembly = Assembly(title="Archived already", status=AssemblyStatus.ARCHIVED, updated_at=archived_at)
        uow.assemblies.add(assembly)

        result = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert result.status == AssemblyStatus.ARCHIVED
        assert uow.assemblies.get(assembly.id).updated_at == archived_at

    def test_an_unknown_project_is_not_found(self, uow):
        admin = _admin(uow)

        with pytest.raises(AssemblyNotFoundError):
            assembly_service.archive_assembly(uow=uow, assembly_id=uuid.uuid4(), user_id=admin.id)


class TestArchiveAssemblyWithForce:
    """force=True closes the published registration pages, then archives."""

    def test_it_closes_the_published_pages_and_archives_the_project(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        english = _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)
        welsh = _registration_page(uow, assembly, "Welsh", RegistrationPageStatus.PUBLISHED)

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id, force=True)

        assert archived.status == AssemblyStatus.ARCHIVED
        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ARCHIVED
        assert uow.registration_pages.get(english.id).status == RegistrationPageStatus.CLOSED
        assert uow.registration_pages.get(welsh.id).status == RegistrationPageStatus.CLOSED

    def test_each_page_records_who_closed_it_and_why(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        english = _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)

        assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id, force=True)

        [entry] = uow.registration_pages.get(english.id).activity
        assert entry.action is RegistrationPageAction.CLOSE
        assert entry.author_id == admin.id
        assert entry.text == "Closed when the project was archived"

    def test_every_page_ends_up_closed_with_its_address(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)
        draft = _registration_page(uow, assembly, "Draft", RegistrationPageStatus.TEST)
        closed = _registration_page(uow, assembly, "Last year", RegistrationPageStatus.CLOSED)

        assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id, force=True)

        for page, url_slug in [(draft, "draft"), (closed, "last-year")]:
            stored = uow.registration_pages.get(page.id)
            assert stored.status == RegistrationPageStatus.CLOSED
            assert stored.url_slug == url_slug
        assert uow.registration_pages.get(closed.id).activity == []

    def test_the_projects_manager_can_force_it(self, uow):
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        english = _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)
        manager = _member(uow, assembly, AssemblyRole.ASSEMBLY_MANAGER)

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=manager.id, force=True)

        assert archived.status == AssemblyStatus.ARCHIVED
        assert uow.registration_pages.get(english.id).status == RegistrationPageStatus.CLOSED

    @pytest.mark.parametrize("role", [AssemblyRole.CONFIRMATION_CALLER, AssemblyRole.READ_ONLY])
    def test_other_team_members_are_refused_and_close_nothing(self, uow, role):
        assembly = Assembly(title="Not theirs to archive")
        uow.assemblies.add(assembly)
        english = _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)
        member = _member(uow, assembly, role)

        with pytest.raises(InsufficientPermissions):
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=member.id, force=True)

        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ACTIVE
        assert uow.registration_pages.get(english.id).status == RegistrationPageStatus.PUBLISHED

    def test_without_it_a_published_page_still_refuses_and_stays_published(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Still recruiting")
        uow.assemblies.add(assembly)
        english = _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)

        with pytest.raises(CannotArchiveWithPublishedPages):
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id, force=False)

        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ACTIVE
        assert uow.registration_pages.get(english.id).status == RegistrationPageStatus.PUBLISHED
        assert uow.registration_pages.get(english.id).activity == []

    def test_with_nothing_published_it_archives_as_usual(self, uow):
        admin = _admin(uow)
        assembly = Assembly(title="Done recruiting")
        uow.assemblies.add(assembly)

        archived = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id, force=True)

        assert archived.status == AssemblyStatus.ARCHIVED

    def test_an_archived_project_and_its_pages_are_left_as_they_are(self, uow):
        """Nothing stops a page being published after archiving yet; force does not reach it."""
        admin = _admin(uow)
        archived_at = datetime(2026, 1, 1, tzinfo=UTC)
        assembly = Assembly(title="Archived already", status=AssemblyStatus.ARCHIVED, updated_at=archived_at)
        uow.assemblies.add(assembly)
        english = _registration_page(uow, assembly, "English", RegistrationPageStatus.PUBLISHED)

        result = assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id, force=True)

        assert result.status == AssemblyStatus.ARCHIVED
        assert uow.assemblies.get(assembly.id).updated_at == archived_at
        assert uow.registration_pages.get(english.id).status == RegistrationPageStatus.PUBLISHED


class TestUnarchiveAssembly:
    """Unarchiving: the same people as archiving, and nothing else changes."""

    def test_an_admin_can_unarchive_a_project(self, uow):
        admin = _admin(uow)
        assembly = Assembly(
            title="Back again", status=AssemblyStatus.ARCHIVED, updated_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
        uow.assemblies.add(assembly)

        active = assembly_service.unarchive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert active.status == AssemblyStatus.ACTIVE
        assert active is not uow.assemblies.get(assembly.id)
        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ACTIVE
        assert uow.assemblies.get(assembly.id).updated_at > datetime(2026, 1, 1, tzinfo=UTC)

    def test_the_projects_manager_can_unarchive_it(self, uow):
        assembly = Assembly(title="Back again", status=AssemblyStatus.ARCHIVED)
        uow.assemblies.add(assembly)
        manager = _member(uow, assembly, AssemblyRole.ASSEMBLY_MANAGER)

        active = assembly_service.unarchive_assembly(uow=uow, assembly_id=assembly.id, user_id=manager.id)

        assert active.status == AssemblyStatus.ACTIVE

    @pytest.mark.parametrize("role", [AssemblyRole.CONFIRMATION_CALLER, AssemblyRole.READ_ONLY])
    def test_other_team_members_are_refused(self, uow, role):
        assembly = Assembly(title="Not theirs to unarchive", status=AssemblyStatus.ARCHIVED)
        uow.assemblies.add(assembly)
        member = _member(uow, assembly, role)

        with pytest.raises(InsufficientPermissions):
            assembly_service.unarchive_assembly(uow=uow, assembly_id=assembly.id, user_id=member.id)

        assert uow.assemblies.get(assembly.id).status == AssemblyStatus.ARCHIVED

    def test_someone_without_a_role_is_refused(self, uow):
        outsider = User(email="outsider@example.com", global_role=GlobalRole.ORGANISER, password_hash="hash")
        uow.users.add(outsider)
        assembly = Assembly(title="Someone else's", status=AssemblyStatus.ARCHIVED)
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions):
            assembly_service.unarchive_assembly(uow=uow, assembly_id=assembly.id, user_id=outsider.id)

    def test_an_active_project_is_left_as_it_is(self, uow):
        admin = _admin(uow)
        updated_at = datetime(2026, 1, 1, tzinfo=UTC)
        assembly = Assembly(title="Never archived", updated_at=updated_at)
        uow.assemblies.add(assembly)

        result = assembly_service.unarchive_assembly(uow=uow, assembly_id=assembly.id, user_id=admin.id)

        assert result.status == AssemblyStatus.ACTIVE
        assert uow.assemblies.get(assembly.id).updated_at == updated_at

    def test_an_unknown_user_is_not_found(self, uow):
        assembly = Assembly(title="Archived", status=AssemblyStatus.ARCHIVED)
        uow.assemblies.add(assembly)

        with pytest.raises(UserNotFoundError):
            assembly_service.unarchive_assembly(uow=uow, assembly_id=assembly.id, user_id=uuid.uuid4())


class TestGetUserAccessibleAssemblies:
    """Test getting user's accessible assemblies."""

    def test_get_accessible_assemblies_admin(self, uow):
        """Test admin can access all assemblies."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        # Add assemblies
        future_date = date.today() + timedelta(days=30)
        assembly1 = Assembly(
            title="Assembly 1",
            question="Question 1?",
            first_assembly_date=future_date,
        )
        assembly2 = Assembly(
            title="Assembly 2",
            question="Question 2?",
            first_assembly_date=future_date + timedelta(days=1),
        )
        uow.assemblies.add(assembly1)
        uow.assemblies.add(assembly2)

        assemblies = assembly_service.get_user_accessible_assemblies(uow=uow, user_id=admin_user.id)

        assert len(assemblies) == 2

    def test_get_accessible_assemblies_user_not_found(self, uow):
        """Test error when user not found."""

        with pytest.raises(UserNotFoundError) as exc_info:
            assembly_service.get_user_accessible_assemblies(uow=uow, user_id=uuid.uuid4())

        assert "not found" in str(exc_info.value)


class TestAssemblyGSheetOperations:
    """Test AssemblyGSheet management operations."""

    def test_add_assembly_gsheet_success_admin(self, uow):
        """Test successful AssemblyGSheet creation by admin."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        assembly_gsheet = assembly_service.add_assembly_gsheet(
            uow=uow,
            assembly_id=assembly.id,
            user_id=admin_user.id,
            url=VALID_GSHEET_URL,
            team="uk",
        )

        assert assembly_gsheet.assembly_id == assembly.id
        assert assembly_gsheet.url == VALID_GSHEET_URL
        assert len(uow.assembly_gsheets.all()) == 1
        # UK team defaults are applied to selection settings, not to gsheet
        assert assembly.selection_settings is not None
        assert assembly.selection_settings.id_column == "nationbuilder_id"  # UK default

    def test_add_assembly_gsheet_with_overrides(self, uow):
        """Test adding AssemblyGSheet with custom options."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        assembly_gsheet = assembly_service.add_assembly_gsheet(
            uow=uow,
            assembly_id=assembly.id,
            user_id=admin_user.id,
            url=VALID_GSHEET_URL,
            team="other",
            select_registrants_tab="Custom Registrants",
            id_column="custom_id",
        )

        assert assembly_gsheet.select_registrants_tab == "Custom Registrants"
        # id_column is now on selection settings, not on gsheet
        assert assembly.selection_settings is not None
        assert assembly.selection_settings.id_column == "custom_id"

    def test_add_assembly_gsheet_assembly_manager(self, uow):
        """Test AssemblyGSheet creation by assembly manager."""
        manager_user = User(email="manager@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(manager_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add assembly role
        assembly_role = UserAssemblyRole(
            user_id=manager_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.ASSEMBLY_MANAGER,
        )
        manager_user.assembly_roles.append(assembly_role)

        assembly_gsheet = assembly_service.add_assembly_gsheet(
            uow=uow,
            assembly_id=assembly.id,
            user_id=manager_user.id,
            url=VALID_GSHEET_URL,
        )

        assert assembly_gsheet.assembly_id == assembly.id

    def test_add_assembly_gsheet_insufficient_permissions(self, uow):
        """Test AssemblyGSheet creation fails for user without permissions."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions):
            assembly_service.add_assembly_gsheet(
                uow=uow,
                assembly_id=assembly.id,
                user_id=regular_user.id,
                url=VALID_GSHEET_URL,
            )

    def test_add_assembly_gsheet_already_exists(self, uow):
        """Test AssemblyGSheet creation fails when assembly already has one."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add first gsheet
        existing_gsheet = AssemblyGSheet(assembly_id=assembly.id, url=VALID_GSHEET_URL)
        uow.assembly_gsheets.add(existing_gsheet)

        with pytest.raises(ValueError) as exc_info:
            assembly_service.add_assembly_gsheet(
                uow=uow,
                assembly_id=assembly.id,
                user_id=admin_user.id,
                url=VALID_GSHEET_URL,
            )

        assert "already has a Google Spreadsheet configuration" in str(exc_info.value)

    def test_update_assembly_gsheet_success(self, uow):
        """Test successful AssemblyGSheet update."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add existing gsheet
        existing_gsheet = AssemblyGSheet(assembly_id=assembly.id, url=VALID_GSHEET_URL)
        uow.assembly_gsheets.add(existing_gsheet)

        updated_gsheet = assembly_service.update_assembly_gsheet(
            uow=uow,
            assembly_id=assembly.id,
            user_id=admin_user.id,
            select_registrants_tab="Updated Tab",
            id_column="updated_id",
            check_same_address_cols_string="updated, columns, here",
            team="other",
        )

        assert updated_gsheet.select_registrants_tab == "Updated Tab"
        # id_column and check_same_address_cols are now on selection settings
        assert assembly.selection_settings is not None
        assert assembly.selection_settings.id_column == "updated_id"
        assert assembly.selection_settings.check_same_address_cols == ["updated", "columns", "here"]

    def test_update_assembly_gsheet_not_found(self, uow):
        """Test AssemblyGSheet update fails when gsheet doesn't exist."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        with pytest.raises(GoogleSheetConfigNotFoundError) as exc_info:
            assembly_service.update_assembly_gsheet(
                uow=uow,
                assembly_id=assembly.id,
                user_id=admin_user.id,
                select_registrants_tab="Updated Tab",
            )

        assert "does not have a Google Spreadsheet configuration" in str(exc_info.value)

    def test_get_assembly_gsheet_success(self, uow):
        """Test successful AssemblyGSheet retrieval."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add existing gsheet
        existing_gsheet = AssemblyGSheet(
            assembly_id=assembly.id,
            url=VALID_GSHEET_URL,
            select_registrants_tab="Custom Tab",
        )
        uow.assembly_gsheets.add(existing_gsheet)

        retrieved_gsheet = assembly_service.get_assembly_gsheet(
            uow=uow,
            assembly_id=assembly.id,
            user_id=admin_user.id,
        )

        assert retrieved_gsheet is not None
        assert retrieved_gsheet.assembly_id == assembly.id
        assert retrieved_gsheet.url == VALID_GSHEET_URL
        assert retrieved_gsheet.select_registrants_tab == "Custom Tab"

    def test_get_assembly_gsheet_not_found(self, uow):
        """Test AssemblyGSheet retrieval returns None when not found."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        retrieved_gsheet = assembly_service.get_assembly_gsheet(
            uow=uow,
            assembly_id=assembly.id,
            user_id=admin_user.id,
        )

        assert retrieved_gsheet is None

    def test_get_assembly_gsheet_insufficient_permissions(self, uow):
        """Test AssemblyGSheet retrieval fails without permissions."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add existing gsheet
        existing_gsheet = AssemblyGSheet(assembly_id=assembly.id, url=VALID_GSHEET_URL)
        uow.assembly_gsheets.add(existing_gsheet)

        with pytest.raises(InsufficientPermissions):
            assembly_service.get_assembly_gsheet(
                uow=uow,
                assembly_id=assembly.id,
                user_id=regular_user.id,
            )


class TestSelectionSettingsDomainModel:
    """Test SelectionSettings domain model functionality used in assembly service context."""

    def test_check_same_address_cols_string_property(self):
        """Test check_same_address_cols_string property converts list to comma-separated string."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            check_same_address_cols=["primary_address1", "zip_royal_mail", "city"],
        )

        assert sel_settings.check_same_address_cols_string == "primary_address1, zip_royal_mail, city"

    def test_check_same_address_cols_string_property_empty_list(self):
        """Test check_same_address_cols_string property with empty list."""
        sel_settings = SelectionSettings(assembly_id=uuid.uuid4(), check_same_address_cols=[])

        assert sel_settings.check_same_address_cols_string == ""

    def test_columns_to_keep_string_property(self):
        """Test columns_to_keep_string property converts list to comma-separated string."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            columns_to_keep=["first_name", "last_name", "email", "mobile_number"],
        )

        assert sel_settings.columns_to_keep_string == "first_name, last_name, email, mobile_number"

    def test_columns_to_keep_string_property_empty_list(self):
        """Test columns_to_keep_string property with empty list."""
        sel_settings = SelectionSettings(assembly_id=uuid.uuid4(), columns_to_keep=[])

        assert sel_settings.columns_to_keep_string == ""

    def test_convert_str_kwargs_address_cols(self):
        """Test convert_str_kwargs method updates check_same_address_cols from string."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="address1, postal_code, city",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == ["address1", "postal_code", "city"]

    def test_convert_str_kwargs_columns_to_keep(self):
        """Test convert_str_kwargs method updates columns_to_keep from string."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            columns_to_keep_string="first_name, last_name, email",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.columns_to_keep == ["first_name", "last_name", "email"]

    def test_convert_str_kwargs_both_fields(self):
        """Test convert_str_kwargs method updates both fields simultaneously."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="street, postcode",
            columns_to_keep_string="name, email, phone",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == ["street", "postcode"]
        assert sel_settings.columns_to_keep == ["name", "email", "phone"]

    def test_convert_str_kwargs_with_spaces_and_empty_values(self):
        """Test convert_str_kwargs handles extra spaces and empty values."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="  address1 ,  , postal_code ,  city  ",
            columns_to_keep_string="first_name, , last_name,  email , ",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == ["address1", "postal_code", "city"]
        assert sel_settings.columns_to_keep == ["first_name", "last_name", "email"]

    def test_convert_str_kwargs_empty_strings(self):
        """Test convert_str_kwargs with empty strings produces empty lists."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            check_same_address_cols=["original_address"],
            columns_to_keep=["original_column"],
        )
        converted = SelectionSettings.convert_str_kwargs(check_same_address_cols_string="", columns_to_keep_string="")
        for key, value in converted.items():
            setattr(sel_settings, key, value)

        assert sel_settings.check_same_address_cols == []
        assert sel_settings.columns_to_keep == []

    def test_convert_str_kwargs_single_field(self):
        """Test convert_str_kwargs with only one field provided."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            check_same_address_cols=["original_address"],
            columns_to_keep=["original_column"],
        )
        # Update only address columns
        converted = SelectionSettings.convert_str_kwargs(check_same_address_cols_string="new_address, new_postcode")
        for key, value in converted.items():
            setattr(sel_settings, key, value)

        assert sel_settings.check_same_address_cols == ["new_address", "new_postcode"]
        assert sel_settings.columns_to_keep == ["original_column"]  # Should remain unchanged


class TestCreateTargetCategoryAutoPopulate:
    """Test auto-population of target category values from respondent data."""

    def _setup(self, uow):
        admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin)
        assembly = Assembly(title="Test", question="?", number_to_select=30)
        uow.assemblies.add(assembly)
        return admin, assembly

    def test_auto_populates_values_from_matching_respondent_column(self, uow):
        """Creating a category whose name matches a respondent column auto-adds its values."""
        admin, assembly = self._setup(uow)
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="1", attributes={"Gender": "Male"}))
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="2", attributes={"Gender": "Female"}))
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="3", attributes={"Gender": "Non-binary"}))

        category = target_service.create_target_category(uow, admin.id, assembly.id, name="Gender")

        value_names = sorted(v.value for v in category.values)
        assert value_names == ["Female", "Male", "Non-binary"]
        assert all(v.min == 0 for v in category.values)
        assert all(v.max == 0 for v in category.values)

    def test_auto_populates_case_insensitive(self, uow):
        """Auto-population matches column names case-insensitively."""
        admin, assembly = self._setup(uow)
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="1", attributes={"Gender": "Male"}))
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="2", attributes={"Gender": "Female"}))

        category = target_service.create_target_category(uow, admin.id, assembly.id, name="gender")

        value_names = sorted(v.value for v in category.values)
        assert value_names == ["Female", "Male"]

    def test_no_auto_populate_when_no_matching_column(self, uow):
        """No values are added when category name doesn't match any respondent column."""
        admin, assembly = self._setup(uow)
        uow.respondents.add(Respondent(assembly_id=assembly.id, external_id="1", attributes={"Gender": "Male"}))

        category = target_service.create_target_category(uow, admin.id, assembly.id, name="Ethnicity")

        assert category.values == []

    def test_no_auto_populate_when_no_respondents(self, uow):
        """No values are added when there are no respondents."""
        admin, assembly = self._setup(uow)

        category = target_service.create_target_category(uow, admin.id, assembly.id, name="Gender")

        assert category.values == []

    def test_no_auto_populate_for_high_cardinality_column(self, uow):
        """Columns with >= 20 distinct values are not auto-populated."""
        admin, assembly = self._setup(uow)
        for i in range(25):
            uow.respondents.add(
                Respondent(assembly_id=assembly.id, external_id=str(i), attributes={"PostCode": f"PC{i:03d}"})
            )

        category = target_service.create_target_category(uow, admin.id, assembly.id, name="PostCode")

        assert category.values == []


class TestOrganiserIsConfinedToTheirOwnAssemblies:
    """An organiser holds nothing over an assembly they were not added to.

    Creating assemblies and reading everyone else's are different capabilities;
    before issue 913 the one role granted both.
    """

    def _setup(self, uow):
        organiser = User(
            email="organiser@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(organiser)
        assembly = Assembly(title="Someone else's", question="?")
        uow.assemblies.add(assembly)
        return organiser, assembly

    def test_cannot_view(self, uow):
        organiser, assembly = self._setup(uow)

        with pytest.raises(InsufficientPermissions):
            assembly_service.get_assembly_with_permissions(uow, assembly.id, organiser.id)

    def test_cannot_update(self, uow):
        organiser, assembly = self._setup(uow)

        with pytest.raises(InsufficientPermissions):
            assembly_service.update_assembly(uow=uow, assembly_id=assembly.id, user_id=organiser.id, title="Mine now")

    def test_cannot_archive(self, uow):
        organiser, assembly = self._setup(uow)

        with pytest.raises(InsufficientPermissions):
            assembly_service.archive_assembly(uow=uow, assembly_id=assembly.id, user_id=organiser.id)

    def test_can_do_all_three_on_an_assembly_they_created(self, uow):
        """The mirror: creating it grants the assembly-manager role that permits all this."""
        organiser, _ = self._setup(uow)
        mine = assembly_service.create_assembly(uow=uow, title="Mine", created_by_user_id=organiser.id)

        assert assembly_service.get_assembly_with_permissions(uow, mine.id, organiser.id).title == "Mine"
        assembly_service.update_assembly(uow=uow, assembly_id=mine.id, user_id=organiser.id, title="Mine, renamed")
        assembly_service.archive_assembly(uow=uow, assembly_id=mine.id, user_id=organiser.id)


class TestGetAssemblyCreatorName:
    """Naming the creator on the details page, and the three ways there is nobody to name."""

    def test_returns_the_creators_display_name(self, uow):
        creator = User(
            email="creator@example.com",
            first_name="Ada",
            last_name="Lovelace",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(creator)
        assembly = assembly_service.create_assembly(uow=uow, title="Theirs", created_by_user_id=creator.id)

        assert assembly_service.get_assembly_creator_name(uow, assembly) == "Ada Lovelace"

    def test_returns_empty_when_no_creator_was_recorded(self, uow):
        """Assemblies created before the column existed carry no creator."""
        assembly = Assembly(title="Predates the column", question="?")
        uow.assemblies.add(assembly)

        assert assembly_service.get_assembly_creator_name(uow, assembly) == ""

    def test_returns_empty_when_the_creator_has_been_deleted(self, uow):
        """The foreign key is SET NULL, but a stale id must not blow up the page either."""
        assembly = Assembly(title="Orphaned", question="?", created_by_user_id=uuid.uuid4())
        uow.assemblies.add(assembly)

        assert assembly_service.get_assembly_creator_name(uow, assembly) == ""

    def test_falls_back_to_the_email_prefix_when_the_creator_has_no_name(self, uow):
        """display_name's own fallback, which matters for accounts created by invite."""
        creator = User(
            email="nameless@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        uow.users.add(creator)
        assembly = assembly_service.create_assembly(uow=uow, title="Theirs", created_by_user_id=creator.id)

        assert assembly_service.get_assembly_creator_name(uow, assembly) == "nameless"


class TestGetOrCreateSelectionSettings:
    def _admin_and_assembly(self, uow) -> tuple[User, Assembly]:
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)
        assembly = Assembly(title="Test Assembly", question="Test question?")
        uow.assemblies.add(assembly)
        return admin_user, assembly

    def test_a_project_with_no_settings_is_given_the_defaults(self, uow):
        admin_user, assembly = self._admin_and_assembly(uow)
        assert assembly.selection_settings is None

        settings = assembly_service.get_or_create_selection_settings(uow, admin_user.id, assembly.id)

        assert settings.assembly_id == assembly.id
        assert uow.assemblies.get(assembly.id).selection_settings is not None
        assert uow.committed

    def test_settings_already_held_are_returned_as_they_are(self, uow):
        admin_user, assembly = self._admin_and_assembly(uow)
        assembly.selection_settings = SelectionSettings(assembly_id=assembly.id, id_column="person_ref")

        settings = assembly_service.get_or_create_selection_settings(uow, admin_user.id, assembly.id)

        assert settings.id_column == "person_ref"
        assert not uow.committed

    def test_someone_with_no_role_on_the_project_is_refused(self, uow):
        _admin_user, assembly = self._admin_and_assembly(uow)
        stranger = User(email="stranger@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(stranger)

        with pytest.raises(InsufficientPermissions):
            assembly_service.get_or_create_selection_settings(uow, stranger.id, assembly.id)

        assert assembly.selection_settings is None

    def test_an_unknown_user_is_refused(self, uow):
        _admin_user, assembly = self._admin_and_assembly(uow)

        with pytest.raises(UserNotFoundError):
            assembly_service.get_or_create_selection_settings(uow, uuid.uuid4(), assembly.id)

    def test_an_unknown_project_is_refused(self, uow):
        admin_user, _assembly = self._admin_and_assembly(uow)

        with pytest.raises(AssemblyNotFoundError):
            assembly_service.get_or_create_selection_settings(uow, admin_user.id, uuid.uuid4())
