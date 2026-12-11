"""ABOUTME: Unit tests for permission checking utilities
ABOUTME: Tests role-based access control functions and decorators with various user roles"""

import uuid
from datetime import date, timedelta

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import (
    WITHHELD_BY_PROJECT_TYPE,
    WITHHELD_WHILE_ARCHIVED,
    GlobalPermission,
    ProjectPermission,
)
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, AssemblyStatus, GlobalRole, ProjectType
from opendlp.service_layer.exceptions import (
    AssemblyNotFoundError,
    InsufficientPermissions,
    ProjectArchived,
    ProjectIsTemplate,
    UserNotFoundError,
)
from opendlp.service_layer.permissions import (
    check_global_permission,
    check_project_permission,
    global_permissions_for,
    has_global_permission,
    has_project_permission,
    holds_everywhere,
    project_permissions_for,
    require_project_permission,
    require_project_permission_for,
    withheld_by_archiving,
    withheld_by_project_type,
    withheld_refusal,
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


def _template() -> Assembly:
    assembly = _assembly()
    assembly.project_type = ProjectType.TEMPLATE
    return assembly


class TestAProjectsType:
    """A project's type withholds permissions from everyone, as archiving does: a template, every way
    respondents arrive."""

    WITHHELD_FROM_A_TEMPLATE = frozenset({
        ProjectPermission.ADD_RESPONDENTS,
        ProjectPermission.RUN_SELECTION,
        ProjectPermission.PUBLISH_REGISTRATION,
    })

    def test_every_type_says_what_it_withholds(self):
        assert set(WITHHELD_BY_PROJECT_TYPE) == set(ProjectType)

    def test_a_template_withholds_every_way_respondents_arrive(self):
        assert WITHHELD_BY_PROJECT_TYPE[ProjectType.TEMPLATE] == self.WITHHELD_FROM_A_TEMPLATE

    @pytest.mark.parametrize("project_type", [ProjectType.LIVE, ProjectType.DUMMY])
    def test_the_other_types_withhold_nothing(self, project_type):
        assembly = _assembly()
        assembly.project_type = project_type

        assert project_permissions_for(_user(GlobalRole.ADMIN), assembly) == frozenset(ProjectPermission)

    def test_an_admin_holds_everything_else_on_a_template(self):
        assert (
            project_permissions_for(_user(GlobalRole.ADMIN), _template())
            == frozenset(ProjectPermission) - self.WITHHELD_FROM_A_TEMPLATE
        )

    def test_a_template_keeps_its_selection_settings_editable(self):
        """They are copied into every project cloned from it."""
        user, assembly = _user(GlobalRole.USER), _template()
        _give_role(user, assembly.id, AssemblyRole.ASSEMBLY_MANAGER)

        assert has_project_permission(user, assembly, ProjectPermission.EDIT_SELECTION_SETTINGS)

    @pytest.mark.parametrize("permission", sorted(WITHHELD_FROM_A_TEMPLATE, key=lambda p: p.value))
    def test_a_withheld_permission_is_refused_saying_the_project_is_a_template(self, permission):
        with pytest.raises(ProjectIsTemplate) as exc_info:
            check_project_permission(_user(GlobalRole.ADMIN), _template(), permission)

        assert exc_info.value.user_msg().startswith("This project is a template")
        assert isinstance(exc_info.value, InsufficientPermissions)

    def test_someone_who_never_held_it_gets_the_plain_refusal(self):
        user, assembly = _user(GlobalRole.USER), _template()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)

        with pytest.raises(InsufficientPermissions) as exc_info:
            check_project_permission(user, assembly, ProjectPermission.RUN_SELECTION)

        assert not isinstance(exc_info.value, ProjectIsTemplate)
        assert not withheld_by_project_type(user, assembly, ProjectPermission.RUN_SELECTION)

    def test_what_a_template_keeps_is_not_withheld(self):
        assert not withheld_by_project_type(_user(GlobalRole.ADMIN), _template(), ProjectPermission.EDIT_TARGETS)
        assert withheld_refusal(_user(GlobalRole.ADMIN), _template(), ProjectPermission.EDIT_TARGETS) is None

    def test_an_archived_template_says_it_is_archived_first(self):
        """Unarchiving is the first thing the user would have to do."""
        assembly = _template()
        assembly.archive()

        with pytest.raises(ProjectArchived):
            check_project_permission(_user(GlobalRole.ADMIN), assembly, ProjectPermission.RUN_SELECTION)

    def test_the_decorator_refuses_what_a_template_withholds(self, uow):
        user, assembly = _user(GlobalRole.ADMIN), _template()
        uow.users.add(user)
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.RUN_SELECTION)
        def start(uow, user_id, assembly_id):
            return "ran"  # pragma: no cover

        with pytest.raises(ProjectIsTemplate):
            start(uow, user.id, assembly.id)


def _archived_assembly() -> Assembly:
    assembly = _assembly()
    assembly.archive()
    return assembly


class TestAnArchivedProject:
    """An archived project withholds what would change it, from everyone; looking, exporting, editing and
    deleting respondents, closing pages, cancelling a task, page URLs, the team and unarchiving stay."""

    # What stays on an archived project. Listed rather than derived, so a new
    # permission has to be placed on one side or the other on purpose.
    STILL_HELD = frozenset({
        ProjectPermission.VIEW_PROJECT,
        ProjectPermission.VIEW_RESPONDENT_STATISTICS,
        ProjectPermission.VIEW_RESPONDENTS,
        ProjectPermission.ARCHIVE_PROJECT,
        ProjectPermission.MANAGE_TEAM,
        ProjectPermission.EXPORT_TARGETS,
        ProjectPermission.EXPORT_RESPONDENTS,
        ProjectPermission.EXPORT_REPORTS,
        ProjectPermission.DELETE_RESPONDENTS,
        ProjectPermission.CLOSE_REGISTRATION,
        ProjectPermission.CANCEL_TASK,
        ProjectPermission.EDIT_REGISTRATION_URLS,
        ProjectPermission.EDIT_RESPONDENTS,
    })

    def test_every_permission_is_either_withheld_or_still_held(self):
        assert frozenset(ProjectPermission) == self.STILL_HELD | WITHHELD_WHILE_ARCHIVED
        assert not self.STILL_HELD & WITHHELD_WHILE_ARCHIVED

    def test_an_admin_keeps_only_what_does_not_change_it(self):
        assert project_permissions_for(_user(GlobalRole.ADMIN), _archived_assembly()) == self.STILL_HELD

    def test_a_manager_keeps_only_what_does_not_change_it(self):
        user, assembly = _user(GlobalRole.USER), _archived_assembly()
        _give_role(user, assembly.id, AssemblyRole.ASSEMBLY_MANAGER)

        assert project_permissions_for(user, assembly) == self.STILL_HELD

    def test_a_confirmation_caller_keeps_editing_respondents_and_nothing_else_that_changes_it(self):
        user, assembly = _user(GlobalRole.USER), _archived_assembly()
        _give_role(user, assembly.id, AssemblyRole.CONFIRMATION_CALLER)

        assert project_permissions_for(user, assembly) == {
            ProjectPermission.VIEW_PROJECT,
            ProjectPermission.VIEW_RESPONDENT_STATISTICS,
            ProjectPermission.VIEW_RESPONDENTS,
            ProjectPermission.EDIT_RESPONDENTS,
        }

    def test_an_active_project_withholds_nothing(self):
        assembly = _archived_assembly()
        assembly.reactivate()

        assert project_permissions_for(_user(GlobalRole.ADMIN), assembly) == frozenset(ProjectPermission)

    @pytest.mark.parametrize("permission", sorted(WITHHELD_WHILE_ARCHIVED, key=lambda p: p.value))
    def test_a_withheld_permission_is_refused_saying_the_project_is_archived(self, permission):
        with pytest.raises(ProjectArchived) as exc_info:
            check_project_permission(_user(GlobalRole.ADMIN), _archived_assembly(), permission)

        assert exc_info.value.user_msg() == "This project is archived, so it can't be changed. Unarchive it first."
        assert isinstance(exc_info.value, InsufficientPermissions)

    def test_someone_who_never_held_it_gets_the_plain_refusal(self):
        user, assembly = _user(GlobalRole.USER), _archived_assembly()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)

        with pytest.raises(InsufficientPermissions) as exc_info:
            check_project_permission(user, assembly, ProjectPermission.EDIT_RESPONDENTS)

        assert not isinstance(exc_info.value, ProjectArchived)

    @pytest.mark.parametrize("permission", sorted(WITHHELD_WHILE_ARCHIVED, key=lambda p: p.value))
    def test_what_the_roles_grant_is_withheld_by_the_archiving(self, permission):
        assert withheld_by_archiving(_user(GlobalRole.ADMIN), _archived_assembly(), permission)

    def test_what_the_roles_never_granted_is_not_withheld_by_the_archiving(self):
        user, assembly = _user(GlobalRole.USER), _archived_assembly()
        _give_role(user, assembly.id, AssemblyRole.READ_ONLY)

        assert not withheld_by_archiving(user, assembly, ProjectPermission.EDIT_TARGETS)

    def test_what_an_archived_project_keeps_is_not_withheld(self):
        assert not withheld_by_archiving(_user(GlobalRole.ADMIN), _archived_assembly(), ProjectPermission.CANCEL_TASK)

    def test_nothing_is_withheld_from_an_active_project(self):
        assert not withheld_by_archiving(_user(GlobalRole.ADMIN), _assembly(), ProjectPermission.EDIT_TARGETS)

    def test_the_decorator_refuses_what_is_withheld_and_allows_what_is_kept(self, uow):
        user, assembly = _user(GlobalRole.ADMIN), _archived_assembly()
        uow.users.add(user)
        uow.assemblies.add(assembly)

        @require_project_permission(ProjectPermission.RUN_SELECTION)
        def start(uow, user_id, assembly_id):
            return "ran"  # pragma: no cover

        @require_project_permission(ProjectPermission.CANCEL_TASK)
        def cancel(uow, user_id, assembly_id):
            return "ran"

        with pytest.raises(ProjectArchived):
            start(uow, user.id, assembly.id)
        assert cancel(uow, user.id, assembly.id) == "ran"
        assert assembly.status == AssemblyStatus.ARCHIVED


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
# holding no role at all), for the permissions the app asked as capabilities
# before there were permissions - it ran unchanged against both implementations -
# and VIEW_RESPONDENTS, which tells the two read-only roles apart.
#
# Each row is (global role, assembly role or None, the permissions held).
# Anything not listed for a row must not be held.
P = ProjectPermission
G = GlobalPermission

ALL_CAPABILITIES = (
    P.VIEW_PROJECT,
    P.VIEW_RESPONDENTS,
    P.EDIT_PROJECT_DETAILS,
    P.EDIT_RESPONDENTS,
    P.RECORD_CONFIRMATIONS,
    P.MANAGE_TEAM,
    G.CREATE_PROJECT,
    G.SEE_ALL_PROJECTS,
    G.MANAGE_USERS,
)

PROJECT_CAPABILITIES = [c for c in ALL_CAPABILITIES if isinstance(c, ProjectPermission)]

PERMISSION_MATRIX = [
    # An admin may do everything, whatever assembly role they also hold.
    (GlobalRole.ADMIN, None, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.ASSEMBLY_MANAGER, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.CONFIRMATION_CALLER, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.READ_ONLY, ALL_CAPABILITIES),
    (GlobalRole.ADMIN, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA, ALL_CAPABILITIES),
    # An organiser may create assemblies, and holds nothing over an assembly
    # until they are given a role on it.
    (GlobalRole.ORGANISER, None, (G.CREATE_PROJECT,)),
    (
        GlobalRole.ORGANISER,
        AssemblyRole.ASSEMBLY_MANAGER,
        (
            P.VIEW_PROJECT,
            P.VIEW_RESPONDENTS,
            P.EDIT_PROJECT_DETAILS,
            P.EDIT_RESPONDENTS,
            P.RECORD_CONFIRMATIONS,
            P.MANAGE_TEAM,
            G.CREATE_PROJECT,
        ),
    ),
    (
        GlobalRole.ORGANISER,
        AssemblyRole.CONFIRMATION_CALLER,
        (P.VIEW_PROJECT, P.VIEW_RESPONDENTS, P.EDIT_RESPONDENTS, P.RECORD_CONFIRMATIONS, G.CREATE_PROJECT),
    ),
    (GlobalRole.ORGANISER, AssemblyRole.READ_ONLY, (P.VIEW_PROJECT, P.VIEW_RESPONDENTS, G.CREATE_PROJECT)),
    (GlobalRole.ORGANISER, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA, (P.VIEW_PROJECT, G.CREATE_PROJECT)),
    # A plain user has exactly the rights their assembly role gives them.
    (GlobalRole.USER, None, ()),
    (
        GlobalRole.USER,
        AssemblyRole.ASSEMBLY_MANAGER,
        (
            P.VIEW_PROJECT,
            P.VIEW_RESPONDENTS,
            P.EDIT_PROJECT_DETAILS,
            P.EDIT_RESPONDENTS,
            P.RECORD_CONFIRMATIONS,
            P.MANAGE_TEAM,
        ),
    ),
    (
        GlobalRole.USER,
        AssemblyRole.CONFIRMATION_CALLER,
        (P.VIEW_PROJECT, P.VIEW_RESPONDENTS, P.EDIT_RESPONDENTS, P.RECORD_CONFIRMATIONS),
    ),
    (GlobalRole.USER, AssemblyRole.READ_ONLY, (P.VIEW_PROJECT, P.VIEW_RESPONDENTS)),
    (GlobalRole.USER, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA, (P.VIEW_PROJECT,)),
]


def _check(permission: ProjectPermission | GlobalPermission, user: User, assembly: Assembly) -> bool:
    """Ask one permission, hiding the difference between project and global ones."""
    if isinstance(permission, GlobalPermission):
        return has_global_permission(user, permission)
    return has_project_permission(user, assembly, permission)


@pytest.mark.parametrize(("global_role", "assembly_role", "permitted"), PERMISSION_MATRIX)
@pytest.mark.parametrize("capability", list(ALL_CAPABILITIES))
def test_permission_matrix(capability, global_role, assembly_role, permitted):
    """Every permission in the table, for every combination of global role and assembly role."""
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
@pytest.mark.parametrize("capability", PROJECT_CAPABILITIES)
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

        assert exc_info.value.user_msg() == "You don't have permission to do this."
        assert exc_info.value.permission is ProjectPermission.DELETE_RESPONDENTS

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
