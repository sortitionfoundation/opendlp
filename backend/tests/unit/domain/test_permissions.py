"""ABOUTME: Unit tests for the permission enums and the permissions each role grants
ABOUTME: The role x permission tables here are the specification of who may do what"""

import pytest

from opendlp.domain.permissions import (
    GLOBAL_ROLE_GRANTS,
    PROJECT_ROLE_GRANTS,
    GlobalPermission,
    ProjectPermission,
)
from opendlp.domain.value_objects import AssemblyRole, GlobalRole

P = ProjectPermission
G = GlobalPermission

# Every project permission, and the project roles that hold it. A role missing
# from a row does not hold that permission.
PROJECT_GRANTS_TABLE = {
    P.VIEW_PROJECT: {
        AssemblyRole.ASSEMBLY_MANAGER,
        AssemblyRole.CONFIRMATION_CALLER,
        AssemblyRole.READ_ONLY,
        AssemblyRole.READ_ONLY_NO_PERSONAL_DATA,
    },
    P.VIEW_RESPONDENT_STATISTICS: {
        AssemblyRole.ASSEMBLY_MANAGER,
        AssemblyRole.CONFIRMATION_CALLER,
        AssemblyRole.READ_ONLY,
        AssemblyRole.READ_ONLY_NO_PERSONAL_DATA,
    },
    P.EDIT_PROJECT_DETAILS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.ARCHIVE_PROJECT: {AssemblyRole.ASSEMBLY_MANAGER},
    P.MANAGE_TEAM: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EDIT_TARGETS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EXPORT_TARGETS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EDIT_RESPONDENT_FIELDS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.VIEW_RESPONDENTS: {
        AssemblyRole.ASSEMBLY_MANAGER,
        AssemblyRole.CONFIRMATION_CALLER,
        AssemblyRole.READ_ONLY,
    },
    P.EDIT_RESPONDENTS: {AssemblyRole.ASSEMBLY_MANAGER, AssemblyRole.CONFIRMATION_CALLER},
    P.ADD_RESPONDENTS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.DELETE_RESPONDENTS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EXPORT_RESPONDENTS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.COMMENT_ON_RESPONDENTS: {AssemblyRole.ASSEMBLY_MANAGER, AssemblyRole.CONFIRMATION_CALLER},
    P.RECORD_CONFIRMATIONS: {AssemblyRole.ASSEMBLY_MANAGER, AssemblyRole.CONFIRMATION_CALLER},
    P.RUN_SELECTION: {AssemblyRole.ASSEMBLY_MANAGER},
    P.CANCEL_TASK: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EXPORT_REPORTS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EDIT_REGISTRATION: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EDIT_REGISTRATION_URLS: {AssemblyRole.ASSEMBLY_MANAGER},
    P.PUBLISH_REGISTRATION: {AssemblyRole.ASSEMBLY_MANAGER},
    P.CLOSE_REGISTRATION: {AssemblyRole.ASSEMBLY_MANAGER},
    P.MANAGE_ADDRESS_CHECK: {AssemblyRole.ASSEMBLY_MANAGER},
    P.REVIEW_ADDRESS_CHECK: {AssemblyRole.ASSEMBLY_MANAGER},
    P.EXPORT_INVITED_ADDRESSES: {AssemblyRole.ASSEMBLY_MANAGER},
    P.DELETE_INVITED_ADDRESSES: {AssemblyRole.ASSEMBLY_MANAGER},
    P.COMMENT_ON_PROJECT: {AssemblyRole.ASSEMBLY_MANAGER, AssemblyRole.CONFIRMATION_CALLER},
    P.REDACT_PROJECT_COMMENTS: {AssemblyRole.ASSEMBLY_MANAGER},
}

# Every global permission, and the global roles that hold it.
GLOBAL_GRANTS_TABLE = {
    G.CREATE_PROJECT: {GlobalRole.ADMIN, GlobalRole.ORGANISER},
    G.SEE_ALL_PROJECTS: {GlobalRole.ADMIN},
    G.MANAGE_USERS: {GlobalRole.ADMIN},
    G.MANAGE_INVITES: {GlobalRole.ADMIN},
    G.VIEW_SIGNUP_SURVEYS: {GlobalRole.ADMIN},
    G.USE_DEV_TOOLS: {GlobalRole.ADMIN},
}


def test_the_project_table_lists_every_project_permission():
    """A new permission must be added to the table, so its grants are decided on purpose."""
    assert set(PROJECT_GRANTS_TABLE) == set(ProjectPermission)


def test_the_global_table_lists_every_global_permission():
    assert set(GLOBAL_GRANTS_TABLE) == set(GlobalPermission)


def test_every_project_role_has_grants():
    assert set(PROJECT_ROLE_GRANTS) == set(AssemblyRole)


def test_every_global_role_has_grants():
    assert set(GLOBAL_ROLE_GRANTS) == set(GlobalRole)


@pytest.mark.parametrize("permission", list(ProjectPermission))
@pytest.mark.parametrize("role", list(AssemblyRole))
def test_project_role_grants(role, permission):
    """Each project role holds exactly the permissions the table gives it."""
    assert (permission in PROJECT_ROLE_GRANTS[role]) is (role in PROJECT_GRANTS_TABLE[permission])


@pytest.mark.parametrize("permission", list(GlobalPermission))
@pytest.mark.parametrize("role", list(GlobalRole))
def test_global_role_grants(role, permission):
    """Each global role holds exactly the global permissions the table gives it."""
    assert (permission in GLOBAL_ROLE_GRANTS[role].global_permissions) is (role in GLOBAL_GRANTS_TABLE[permission])


def test_an_assembly_manager_holds_every_project_permission():
    """A permission a manager lacks would be a decision; this test is where it gets made."""
    assert PROJECT_ROLE_GRANTS[AssemblyRole.ASSEMBLY_MANAGER] == frozenset(ProjectPermission)


def test_an_admin_holds_every_global_permission():
    assert GLOBAL_ROLE_GRANTS[GlobalRole.ADMIN].global_permissions == frozenset(GlobalPermission)


def test_an_admin_holds_every_project_permission_on_every_project():
    assert GLOBAL_ROLE_GRANTS[GlobalRole.ADMIN].project_permissions_everywhere == frozenset(ProjectPermission)


@pytest.mark.parametrize("role", [GlobalRole.ORGANISER, GlobalRole.USER])
def test_no_other_global_role_holds_project_permissions_everywhere(role):
    assert GLOBAL_ROLE_GRANTS[role].project_permissions_everywhere == frozenset()


@pytest.mark.parametrize("role", list(AssemblyRole))
def test_whoever_can_see_respondents_can_see_their_statistics(role):
    """Seeing individual respondents implies seeing the counts of them."""
    if P.VIEW_RESPONDENTS in PROJECT_ROLE_GRANTS[role]:
        assert P.VIEW_RESPONDENT_STATISTICS in PROJECT_ROLE_GRANTS[role]


def test_read_only_without_personal_data_sees_no_respondent():
    """The point of the role: the project and its counts, never an individual respondent."""
    grants = PROJECT_ROLE_GRANTS[AssemblyRole.READ_ONLY_NO_PERSONAL_DATA]

    assert grants == {P.VIEW_PROJECT, P.VIEW_RESPONDENT_STATISTICS}
    assert P.VIEW_RESPONDENTS not in grants


def test_admin_project_grants_also_satisfy_the_statistics_rule():
    everywhere = GLOBAL_ROLE_GRANTS[GlobalRole.ADMIN].project_permissions_everywhere
    assert P.VIEW_RESPONDENT_STATISTICS in everywhere


def test_permission_values_are_kebab_case_and_unique():
    """String values, so a later version could store them; kebab-case like AssemblyRole values."""
    values = [p.value for p in ProjectPermission] + [p.value for p in GlobalPermission]
    assert len(values) == len(set(values))
    for value in values:
        assert value == value.lower()
        assert "_" not in value
