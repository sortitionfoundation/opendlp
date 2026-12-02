"""ABOUTME: Unit tests for permission checking utilities
ABOUTME: Tests role-based access control functions and decorators with various user roles"""

import uuid
from datetime import date, timedelta

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.service_layer.exceptions import AssemblyNotFoundError, InsufficientPermissions, UserNotFoundError
from opendlp.service_layer.permissions import (
    NO_CAPABILITIES,
    UserCapabilities,
    can_administer_site,
    can_call_confirmations,
    can_create_assembly,
    can_edit_respondent,
    can_manage_assembly,
    can_manage_assembly_members,
    can_see_all_assemblies,
    can_view_assembly,
    capabilities_for,
    check_global_permission,
    global_permissions_for,
    has_global_admin,
    has_global_permission,
    has_project_permission,
    holds_everywhere,
    project_permissions_for,
    require_project_permission,
    require_project_permission_for,
)


def _user(global_role: GlobalRole) -> User:
    """Build a user with the given global role and no assembly roles."""
    return User(
        email=f"{global_role.name.lower()}@example.com",
        global_role=global_role,
        password_hash="hash",  # pragma: allowlist secret
    )


def _assembly() -> Assembly:
    return Assembly(title="Resolver", question="?", first_assembly_date=date.today() + timedelta(days=30))


def _give_role(user: User, assembly_id: uuid.UUID, role: AssemblyRole) -> None:
    user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly_id, role=role))


class TestProjectPermissionsFor:
    """The resolver combines what the global role grants everywhere with the user's roles on this project."""

    @pytest.mark.parametrize("global_role", [GlobalRole.ORGANISER, GlobalRole.USER])
    def test_no_role_on_the_project_grants_nothing(self, global_role):
        assert project_permissions_for(_user(global_role), _assembly()) == frozenset()

    def test_an_admin_holds_everything_without_a_role(self):
        assert project_permissions_for(_user(GlobalRole.ADMIN), _assembly()) == frozenset(ProjectPermission)

    def test_a_role_grants_its_permissions_on_its_own_project(self):
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)

        assert project_permissions_for(user, assembly) == frozenset({
            ProjectPermission.VIEW_PROJECT,
            ProjectPermission.VIEW_RESPONDENT_STATISTICS,
            ProjectPermission.VIEW_RESPONDENTS,
        })

    def test_a_role_on_another_project_grants_nothing_here(self):
        user = _user(GlobalRole.USER)
        _give_role(user, uuid.uuid4(), AssemblyRole.ASSEMBLY_MANAGER)

        assert project_permissions_for(user, _assembly()) == frozenset()

    def test_two_roles_on_one_project_combine(self):
        """The (user, assembly) index is not unique, so two roles are possible; both count."""
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)
        _give_role(user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)

        granted = project_permissions_for(user, assembly)

        assert ProjectPermission.RECORD_CONFIRMATIONS in granted
        assert ProjectPermission.VIEW_RESPONDENTS in granted
        assert ProjectPermission.EDIT_PROJECT_DETAILS not in granted

    def test_has_project_permission_asks_the_resolver(self):
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)

        assert has_project_permission(user, assembly, ProjectPermission.EDIT_RESPONDENTS) is True
        assert has_project_permission(user, assembly, ProjectPermission.DELETE_RESPONDENTS) is False


class TestHoldsEverywhere:
    """Whether a permission comes with the global role, on every project, rather than from membership."""

    def test_admin_holds_project_permissions_everywhere(self):
        assert holds_everywhere(_user(GlobalRole.ADMIN), ProjectPermission.MANAGE_TEAM) is True

    def test_a_project_manager_does_not_hold_them_everywhere(self):
        """Managing one project's team is not the same as being able to manage every team."""
        user, assembly = _user(GlobalRole.ORGANISER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.ASSEMBLY_MANAGER)

        assert holds_everywhere(user, ProjectPermission.MANAGE_TEAM) is False


class TestGlobalPermissionsFor:
    """A user's global permissions come from their global role alone."""

    def test_admin_holds_every_global_permission(self):
        assert global_permissions_for(_user(GlobalRole.ADMIN)) == frozenset(GlobalPermission)

    def test_organiser_may_only_create_projects(self):
        assert global_permissions_for(_user(GlobalRole.ORGANISER)) == frozenset({GlobalPermission.CREATE_PROJECT})

    def test_user_holds_no_global_permission(self):
        assert global_permissions_for(_user(GlobalRole.USER)) == frozenset()

    def test_a_project_role_grants_no_global_permission(self):
        user = _user(GlobalRole.USER)
        _give_role(user, uuid.uuid4(), AssemblyRole.ASSEMBLY_MANAGER)

        assert global_permissions_for(user) == frozenset()

    def test_has_global_permission_asks_the_role(self):
        organiser = _user(GlobalRole.ORGANISER)

        assert has_global_permission(organiser, GlobalPermission.CREATE_PROJECT) is True
        assert has_global_permission(organiser, GlobalPermission.MANAGE_USERS) is False


class TestCanManageAssembly:
    """Test assembly management permission checks."""

    def test_admin_can_manage_any_assembly(self):
        """Test admin can manage any assembly."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_manage_assembly(admin_user, assembly) is True

    def test_organiser_cannot_manage_an_assembly_they_have_no_role_on(self):
        """An organiser holds no privilege over assemblies they were not added to."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_manage_assembly(_user(GlobalRole.ORGANISER), assembly) is False

    def test_assembly_manager_can_manage_specific_assembly(self):
        """Test assembly manager can manage their assigned assembly."""
        manager_user = User(email="manager@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        # Add assembly role
        assembly_role = UserAssemblyRole(
            user_id=manager_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.ASSEMBLY_MANAGER,
        )
        manager_user.assembly_roles.append(assembly_role)

        assert can_manage_assembly(manager_user, assembly) is True

    def test_confirmation_caller_cannot_manage_assembly(self):
        """Test confirmation caller cannot manage assembly."""
        caller_user = User(email="caller@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        # Add confirmation caller role
        assembly_role = UserAssemblyRole(
            user_id=caller_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.CONFIRMATION_CALLER,
        )
        caller_user.assembly_roles.append(assembly_role)

        assert can_manage_assembly(caller_user, assembly) is False

    def test_regular_user_cannot_manage_assembly(self):
        """Test regular user cannot manage assembly."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_manage_assembly(regular_user, assembly) is False


class TestCanViewAssembly:
    """Test assembly viewing permission checks."""

    def test_admin_can_view_any_assembly(self):
        """Test admin can view any assembly."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_view_assembly(admin_user, assembly) is True

    def test_organiser_cannot_view_an_assembly_they_have_no_role_on(self):
        """The point of the organiser role: creating assemblies does not mean reading everyone's."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_view_assembly(_user(GlobalRole.ORGANISER), assembly) is False

    def test_assembly_role_can_view_assembly(self):
        """Test user with assembly role can view assembly."""
        user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        # Add any assembly role
        assembly_role = UserAssemblyRole(
            user_id=user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.CONFIRMATION_CALLER,
        )
        user.assembly_roles.append(assembly_role)

        assert can_view_assembly(user, assembly) is True

    def test_regular_user_cannot_view_assembly(self):
        """Test regular user cannot view assembly without role."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_view_assembly(regular_user, assembly) is False


class TestCanCallConfirmations:
    """Test confirmation calling permission checks."""

    def test_admin_can_call_confirmations(self):
        """Test admin can call confirmations for any assembly."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_call_confirmations(admin_user, assembly) is True

    def test_assembly_manager_can_call_confirmations(self):
        """Test assembly manager can call confirmations."""
        manager_user = User(email="manager@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        # Add assembly manager role
        assembly_role = UserAssemblyRole(
            user_id=manager_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.ASSEMBLY_MANAGER,
        )
        manager_user.assembly_roles.append(assembly_role)

        assert can_call_confirmations(manager_user, assembly) is True

    def test_confirmation_caller_can_call_confirmations(self):
        """Test confirmation caller can call confirmations."""
        caller_user = User(email="caller@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        # Add confirmation caller role
        assembly_role = UserAssemblyRole(
            user_id=caller_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.CONFIRMATION_CALLER,
        )
        caller_user.assembly_roles.append(assembly_role)

        assert can_call_confirmations(caller_user, assembly) is True

    def test_regular_user_cannot_call_confirmations(self):
        """Test regular user cannot call confirmations."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        assert can_call_confirmations(regular_user, assembly) is False


class TestCanEditRespondent:
    def _assembly(self) -> Assembly:
        return Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=date.today() + timedelta(days=30),
        )

    def test_admin_can_edit(self) -> None:
        user = User(email="a@example.com", global_role=GlobalRole.ADMIN, password_hash="h")
        assert can_edit_respondent(user, self._assembly()) is True

    def test_organiser_without_a_role_cannot_edit(self) -> None:
        assert can_edit_respondent(_user(GlobalRole.ORGANISER), self._assembly()) is False

    def test_assembly_manager_can_edit(self) -> None:
        user = User(email="m@example.com", global_role=GlobalRole.USER, password_hash="h")
        assembly = self._assembly()
        user.assembly_roles.append(
            UserAssemblyRole(
                user_id=user.id,
                assembly_id=assembly.id,
                role=AssemblyRole.ASSEMBLY_MANAGER,
            )
        )
        assert can_edit_respondent(user, assembly) is True

    def test_confirmation_caller_can_edit(self) -> None:
        user = User(email="c@example.com", global_role=GlobalRole.USER, password_hash="h")
        assembly = self._assembly()
        user.assembly_roles.append(
            UserAssemblyRole(
                user_id=user.id,
                assembly_id=assembly.id,
                role=AssemblyRole.CONFIRMATION_CALLER,
            )
        )
        assert can_edit_respondent(user, assembly) is True

    def test_user_without_role_cannot_edit(self) -> None:
        user = User(email="u@example.com", global_role=GlobalRole.USER, password_hash="h")
        assert can_edit_respondent(user, self._assembly()) is False

    def test_read_only_cannot_edit(self) -> None:
        user = User(email="r@example.com", global_role=GlobalRole.USER, password_hash="h")
        assembly = self._assembly()
        user.assembly_roles.append(
            UserAssemblyRole(
                user_id=user.id,
                assembly_id=assembly.id,
                role=AssemblyRole.READ_ONLY,
            )
        )
        assert can_edit_respondent(user, assembly) is False


class TestReadOnlyPermissions:
    def _assembly(self) -> Assembly:
        return Assembly(
            title="A",
            question="?",
            first_assembly_date=date.today() + timedelta(days=30),
        )

    def _read_only_user(self, assembly_id):
        user = User(email="ro@example.com", global_role=GlobalRole.USER, password_hash="h")
        user.assembly_roles.append(
            UserAssemblyRole(user_id=user.id, assembly_id=assembly_id, role=AssemblyRole.READ_ONLY)
        )
        return user

    def test_read_only_can_view(self) -> None:
        assembly = self._assembly()
        user = self._read_only_user(assembly.id)
        assert can_view_assembly(user, assembly) is True

    def test_read_only_cannot_manage(self) -> None:
        assembly = self._assembly()
        user = self._read_only_user(assembly.id)
        assert can_manage_assembly(user, assembly) is False

    def test_read_only_cannot_call_confirmations(self) -> None:
        assembly = self._assembly()
        user = self._read_only_user(assembly.id)
        assert can_call_confirmations(user, assembly) is False


class TestGlobalRoleChecks:
    """Test global role checking functions."""

    def test_has_global_admin(self):
        """Test global admin detection."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        organiser_user = User(
            email="organiser@example.com",
            global_role=GlobalRole.ORGANISER,
            password_hash="hash",  # pragma: allowlist secret
        )
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")

        assert has_global_admin(admin_user) is True
        assert has_global_admin(organiser_user) is False
        assert has_global_admin(regular_user) is False

    def test_can_create_assembly(self):
        """Admins and organisers can create assemblies; plain users cannot."""
        assert can_create_assembly(_user(GlobalRole.ADMIN)) is True
        assert can_create_assembly(_user(GlobalRole.ORGANISER)) is True
        assert can_create_assembly(_user(GlobalRole.USER)) is False

    def test_can_see_all_assemblies(self):
        """Only admins see every assembly."""
        assert can_see_all_assemblies(_user(GlobalRole.ADMIN)) is True
        assert can_see_all_assemblies(_user(GlobalRole.ORGANISER)) is False
        assert can_see_all_assemblies(_user(GlobalRole.USER)) is False

    def test_can_administer_site(self):
        """Only admins manage users, invites and the admin UI."""
        assert can_administer_site(_user(GlobalRole.ADMIN)) is True
        assert can_administer_site(_user(GlobalRole.ORGANISER)) is False
        assert can_administer_site(_user(GlobalRole.USER)) is False


class TestUserCapabilities:
    """Test the capability bundle handed to templates."""

    def test_capabilities_for_admin(self):
        """An admin may do everything the bundle covers."""
        perms = capabilities_for(_user(GlobalRole.ADMIN))
        assert perms == UserCapabilities(create_assembly=True, see_all_assemblies=True, administer_site=True)

    def test_capabilities_for_organiser(self):
        """An organiser may create assemblies and nothing else global."""
        perms = capabilities_for(_user(GlobalRole.ORGANISER))
        assert perms == UserCapabilities(create_assembly=True, see_all_assemblies=False, administer_site=False)

    def test_capabilities_for_user(self):
        """A plain user has no global capabilities."""
        assert capabilities_for(_user(GlobalRole.USER)) == NO_CAPABILITIES

    def test_no_capabilities_permits_nothing(self):
        """The anonymous bundle permits nothing, so templates can ask it safely."""
        assert NO_CAPABILITIES.create_assembly is False
        assert NO_CAPABILITIES.see_all_assemblies is False
        assert NO_CAPABILITIES.administer_site is False


class TestRequireProjectPermissionLoading:
    """The service decorator loads the user and project, and refuses what the user may not do."""

    def test_permitted_call_runs_with_its_arguments(self, uow):
        """Test decorator allows access with sufficient permission."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def test_function(uow, user_id, assembly_id, data):
            return f"success with {data}"

        # Should succeed because admin can manage any assembly
        result = test_function(uow, admin_user.id, assembly.id, "test_data")
        assert result == "success with test_data"

    def test_refused_call_raises(self, uow):
        """Test decorator blocks access with insufficient permission."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def test_function(uow, user_id, assembly_id, data):
            return f"success with {data}"  # pragma: no cover

        # Should fail because regular user cannot manage assembly
        with pytest.raises(InsufficientPermissions):
            test_function(uow, regular_user.id, assembly.id, "test_data")

    def test_missing_user_raises_not_found(self, uow):
        """Test decorator handles user not found."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def test_function(uow, user_id, assembly_id, data):
            return f"success with {data}"  # pragma: no cover

        # Should fail with user not found
        with pytest.raises(UserNotFoundError) as exc_info:
            test_function(uow, uuid.uuid4(), assembly.id, "test_data")
        assert "User" in str(exc_info.value) and "not found" in str(exc_info.value)

    def test_missing_assembly_raises_not_found(self, uow):
        """Test decorator handles assembly not found."""
        admin_user = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
        uow.users.add(admin_user)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def test_function(uow, user_id, assembly_id, data):
            return f"success with {data}"  # pragma: no cover

        # Should fail with assembly not found
        with pytest.raises(AssemblyNotFoundError) as exc_info:
            test_function(uow, admin_user.id, uuid.uuid4(), "test_data")
        assert "Assembly" in str(exc_info.value) and "not found" in str(exc_info.value)

    def test_each_decorator_asks_its_own_permission(self, uow):
        """Test decorator works with different permission functions."""
        regular_user = User(email="user@example.com", global_role=GlobalRole.USER, password_hash="hash")
        uow.users.add(regular_user)

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )
        uow.assemblies.add(assembly)

        # Add assembly role so user can view but not manage
        assembly_role = UserAssemblyRole(
            user_id=regular_user.id,
            assembly_id=assembly.id,
            role=AssemblyRole.CONFIRMATION_CALLER,
        )
        regular_user.assembly_roles.append(assembly_role)

        @require_project_permission(ProjectPermission.VIEW_PROJECT)
        def view_function(uow, user_id, assembly_id):
            return "can view"

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def manage_function(uow, user_id, assembly_id):
            return "can manage"  # pragma: no cover

        # Should succeed for view (user has assembly role)
        result = view_function(uow, regular_user.id, assembly.id)
        assert result == "can view"

        # Should fail for manage (user cannot manage)
        with pytest.raises(InsufficientPermissions):
            manage_function(uow, regular_user.id, assembly.id)


class TestRequireProjectPermissionArgumentBinding:
    """The decorator finds its arguments by name, however the caller passes them.

    It once read them positionally and skipped the check entirely when they came
    as keywords - see docs/agent/718-permissions/issues-noted.md.
    """

    def _user_and_assembly(self, uow, global_role: GlobalRole) -> tuple[User, Assembly]:
        user = _user(global_role)
        uow.users.add(user)
        assembly = Assembly(title="Binding", question="?", first_assembly_date=date.today() + timedelta(days=30))
        uow.assemblies.add(assembly)
        return user, assembly

    def test_keyword_call_is_checked_and_denied(self, uow):
        user, assembly = self._user_and_assembly(uow, GlobalRole.USER)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def service(uow, user_id, assembly_id):
            return "ran"  # pragma: no cover

        with pytest.raises(InsufficientPermissions):
            service(uow=uow, user_id=user.id, assembly_id=assembly.id)

    def test_mixed_positional_and_keyword_call_is_checked_and_denied(self, uow):
        user, assembly = self._user_and_assembly(uow, GlobalRole.USER)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def service(uow, user_id, assembly_id):
            return "ran"  # pragma: no cover

        with pytest.raises(InsufficientPermissions):
            service(uow, user_id=user.id, assembly_id=assembly.id)

    def test_keyword_call_that_is_permitted_runs_with_its_arguments(self, uow):
        user, assembly = self._user_and_assembly(uow, GlobalRole.ADMIN)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def service(uow, user_id, assembly_id, data=""):
            return (user_id, assembly_id, data)

        assert service(uow=uow, assembly_id=assembly.id, user_id=user.id, data="x") == (user.id, assembly.id, "x")

    def test_arguments_are_read_by_name_not_position(self, uow):
        """A function whose ids come in another order is still checked against the right ones."""
        user, assembly = self._user_and_assembly(uow, GlobalRole.USER)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def service(uow, assembly_id, user_id):
            return "ran"  # pragma: no cover

        with pytest.raises(InsufficientPermissions):
            service(uow, assembly.id, user.id)

    def test_decorating_a_function_without_uow_fails_at_once(self):
        def service(user_id, assembly_id):
            return "ran"  # pragma: no cover

        with pytest.raises(TypeError, match="uow"):
            require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)(service)

    def test_decorating_a_function_without_user_id_fails_at_once(self):
        def service(uow, assembly_id):
            return "ran"  # pragma: no cover

        with pytest.raises(TypeError, match="user_id"):
            require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)(service)

    def test_decorating_a_function_without_assembly_id_fails_at_once(self):
        def service(uow, user_id):
            return "ran"  # pragma: no cover

        with pytest.raises(TypeError, match="assembly_id"):
            require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)(service)

    def test_annotations_naming_type_checking_only_imports_are_not_evaluated(self, uow):
        """Services annotate `uow` with a type imported only under TYPE_CHECKING."""
        user, assembly = self._user_and_assembly(uow, GlobalRole.ADMIN)

        @require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)
        def service(uow: NotImportedAtRuntime, user_id, assembly_id):  # noqa: F821  # type: ignore[name-defined]
            return "ran"

        assert service(uow, user.id, assembly.id) == "ran"

    def test_decorating_a_function_that_takes_only_kwargs_fails_at_once(self):
        def service(**kwargs):
            return "ran"  # pragma: no cover

        with pytest.raises(TypeError, match="uow"):
            require_project_permission(ProjectPermission.EDIT_PROJECT_DETAILS)(service)


# The permission matrix, written as a table because the table *is* the
# specification. Every global role crossed with every assembly role (and with
# holding no role at all), for every capability. The coming permissions refactor
# should be able to re-run this unchanged against its new implementation.
#
# Each row is (global role, assembly role or None, the capabilities that are True).
# Anything not listed for a row must be False.
ALL_CAPABILITIES = (
    "view",
    "manage",
    "edit_respondent",
    "call_confirmations",
    "manage_members",
    "create_assembly",
    "see_all_assemblies",
    "administer_site",
)

GLOBAL_CAPABILITIES = ("create_assembly", "see_all_assemblies", "administer_site")

PERMISSION_MATRIX = [
    # An admin may do everything, whatever assembly role they also hold.
    (GlobalRole.ADMIN, None, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.ASSEMBLY_MANAGER, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.CONFIRMATION_CALLER, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.READ_ONLY, ALL_CAPABILITIES),
    # An organiser may create assemblies, and holds nothing over an assembly
    # until they are given a role on it.
    (GlobalRole.ORGANISER, None, ("create_assembly",)),
    (
        GlobalRole.ORGANISER,
        AssemblyRole.ASSEMBLY_MANAGER,
        ("view", "manage", "edit_respondent", "call_confirmations", "manage_members", "create_assembly"),
    ),
    (
        GlobalRole.ORGANISER,
        AssemblyRole.CONFIRMATION_CALLER,
        ("view", "edit_respondent", "call_confirmations", "create_assembly"),
    ),
    (GlobalRole.ORGANISER, AssemblyRole.READ_ONLY, ("view", "create_assembly")),
    # A plain user has exactly the rights their assembly role gives them.
    (GlobalRole.USER, None, ()),
    (
        GlobalRole.USER,
        AssemblyRole.ASSEMBLY_MANAGER,
        ("view", "manage", "edit_respondent", "call_confirmations", "manage_members"),
    ),
    (GlobalRole.USER, AssemblyRole.CONFIRMATION_CALLER, ("view", "edit_respondent", "call_confirmations")),
    (GlobalRole.USER, AssemblyRole.READ_ONLY, ("view",)),
]


def _check(capability: str, user: User, assembly: Assembly) -> bool:
    """Ask one named capability, hiding the difference between the two shapes."""
    if capability in GLOBAL_CAPABILITIES:
        return {
            "create_assembly": can_create_assembly,
            "see_all_assemblies": can_see_all_assemblies,
            "administer_site": can_administer_site,
        }[capability](user)
    return {
        "view": can_view_assembly,
        "manage": can_manage_assembly,
        "edit_respondent": can_edit_respondent,
        "call_confirmations": can_call_confirmations,
        "manage_members": can_manage_assembly_members,
    }[capability](user, assembly)


@pytest.mark.parametrize(("global_role", "assembly_role", "permitted"), PERMISSION_MATRIX)
@pytest.mark.parametrize("capability", list(ALL_CAPABILITIES))
def test_permission_matrix(capability, global_role, assembly_role, permitted):
    """Every capability, for every combination of global role and assembly role."""
    assembly = Assembly(
        title="Matrix",
        question="?",
        first_assembly_date=date.today() + timedelta(days=30),
    )
    user = _user(global_role)
    if assembly_role:
        user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=assembly_role))

    assert _check(capability, user, assembly) is (capability in permitted)


@pytest.mark.parametrize(("global_role", "assembly_role", "permitted"), PERMISSION_MATRIX)
@pytest.mark.parametrize("capability", ["view", "manage", "edit_respondent", "call_confirmations", "manage_members"])
def test_assembly_role_does_not_reach_another_assembly(capability, global_role, assembly_role, permitted):
    """A role on one assembly grants nothing on a different one - only admins see across."""
    other_assembly = Assembly(
        title="Someone else's",
        question="?",
        first_assembly_date=date.today() + timedelta(days=30),
    )
    user = _user(global_role)
    if assembly_role:
        user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=uuid.uuid4(), role=assembly_role))

    assert _check(capability, user, other_assembly) is (global_role == GlobalRole.ADMIN)


class TestRequireProjectPermissionFor:
    """The inline check: load the user and project, and refuse unless the permission is held."""

    def test_returns_the_user_and_assembly_when_permitted(self, uow):
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)
        uow.users.add(user)
        uow.assemblies.add(assembly)

        loaded_user, loaded_assembly = require_project_permission_for(
            uow, user.id, assembly.id, ProjectPermission.EDIT_RESPONDENTS
        )

        assert (loaded_user.id, loaded_assembly.id) == (user.id, assembly.id)

    def test_refuses_with_a_generic_message_when_not_permitted(self, uow):
        """The message names no role or function; the permission is logged instead."""
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)
        uow.users.add(user)
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions) as exc_info:
            require_project_permission_for(uow, user.id, assembly.id, ProjectPermission.DELETE_RESPONDENTS)

        assert str(exc_info.value) == "Insufficient permissions"

    def test_logs_the_refused_permission(self, uow, caplog):
        user, assembly = _user(GlobalRole.USER), _assembly()
        uow.users.add(user)
        uow.assemblies.add(assembly)

        with pytest.raises(InsufficientPermissions):
            require_project_permission_for(uow, user.id, assembly.id, ProjectPermission.RUN_SELECTION)

        assert "run-selection" in caplog.text
        assert str(user.id) in caplog.text

    def test_raises_not_found_for_a_missing_user(self, uow):
        assembly = _assembly()
        uow.assemblies.add(assembly)

        with pytest.raises(UserNotFoundError):
            require_project_permission_for(uow, uuid.uuid4(), assembly.id, ProjectPermission.VIEW_PROJECT)

    def test_raises_not_found_for_a_missing_assembly(self, uow):
        user = _user(GlobalRole.ADMIN)
        uow.users.add(user)

        with pytest.raises(AssemblyNotFoundError):
            require_project_permission_for(uow, user.id, uuid.uuid4(), ProjectPermission.VIEW_PROJECT)


class TestCheckGlobalPermission:
    """The inline check for permissions outside any one project."""

    def test_passes_when_permitted(self):
        check_global_permission(_user(GlobalRole.ORGANISER), GlobalPermission.CREATE_PROJECT)

    def test_refuses_when_not_permitted(self):
        with pytest.raises(InsufficientPermissions):
            check_global_permission(_user(GlobalRole.ORGANISER), GlobalPermission.MANAGE_USERS)


class TestRequireProjectPermissionDecorator:
    """The service decorator, asking a named permission, with arguments bound by name."""

    def test_permitted_call_runs(self, uow):
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)
        uow.users.add(user)
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.VIEW_RESPONDENT_STATISTICS)
        def service(uow, user_id, assembly_id):
            return "ran"

        assert service(uow, user.id, assembly.id) == "ran"

    def test_refused_keyword_call_does_not_run(self, uow):
        user, assembly = _user(GlobalRole.USER), _assembly()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)
        uow.users.add(user)
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.EXPORT_REPORTS)
        def service(uow, user_id, assembly_id):
            return "ran"  # pragma: no cover

        with pytest.raises(InsufficientPermissions):
            service(uow=uow, user_id=user.id, assembly_id=assembly.id)

    def test_decorating_a_function_without_assembly_id_fails_at_once(self):
        def service(uow, user_id):
            return "ran"  # pragma: no cover

        with pytest.raises(TypeError, match="assembly_id"):
            require_project_permission(ProjectPermission.VIEW_PROJECT)(service)
