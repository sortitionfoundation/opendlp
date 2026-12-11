"""ABOUTME: Fine-grained permissions, and the permissions each global and project role grants
ABOUTME: Pure data - the checks that read it live in service_layer/permissions.py"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from opendlp.domain.value_objects import AssemblyRole, GlobalRole, ProjectType


class ProjectPermission(Enum):
    """Something a user may do within one project."""

    VIEW_PROJECT = "view-project"
    VIEW_RESPONDENT_STATISTICS = "view-respondent-statistics"
    EDIT_PROJECT_DETAILS = "edit-project-details"
    ARCHIVE_PROJECT = "archive-project"
    MANAGE_TEAM = "manage-team"
    EDIT_TARGETS = "edit-targets"
    EXPORT_TARGETS = "export-targets"
    EDIT_RESPONDENT_FIELDS = "edit-respondent-fields"
    VIEW_RESPONDENTS = "view-respondents"
    EDIT_RESPONDENTS = "edit-respondents"
    ADD_RESPONDENTS = "add-respondents"
    DELETE_RESPONDENTS = "delete-respondents"
    EXPORT_RESPONDENTS = "export-respondents"
    COMMENT_ON_RESPONDENTS = "comment-on-respondents"
    RECORD_CONFIRMATIONS = "record-confirmations"
    RUN_SELECTION = "run-selection"
    EDIT_SELECTION_SETTINGS = "edit-selection-settings"
    CANCEL_TASK = "cancel-task"
    EXPORT_REPORTS = "export-reports"
    EDIT_REGISTRATION = "edit-registration"
    EDIT_REGISTRATION_URLS = "edit-registration-urls"
    PUBLISH_REGISTRATION = "publish-registration"
    CLOSE_REGISTRATION = "close-registration"


class GlobalPermission(Enum):
    """Something a user may do outside any one project."""

    CREATE_PROJECT = "create-project"
    SEE_ALL_PROJECTS = "see-all-projects"
    CHANGE_PROJECT_TYPE = "change-project-type"
    MANAGE_USERS = "manage-users"
    MANAGE_INVITES = "manage-invites"
    VIEW_SIGNUP_SURVEYS = "view-signup-surveys"
    USE_DEV_TOOLS = "use-dev-tools"


@dataclass(frozen=True)
class GlobalRoleGrants:
    """What a global role grants.

    `project_permissions_everywhere` are held on every project, whether or not
    the user has a role there.
    """

    global_permissions: frozenset[GlobalPermission]
    project_permissions_everywhere: frozenset[ProjectPermission]


P = ProjectPermission

_PROJECT_VIEWING = frozenset({P.VIEW_PROJECT, P.VIEW_RESPONDENT_STATISTICS, P.VIEW_RESPONDENTS})

PROJECT_ROLE_GRANTS: Mapping[AssemblyRole, frozenset[ProjectPermission]] = {
    AssemblyRole.ASSEMBLY_MANAGER: frozenset(ProjectPermission),
    AssemblyRole.CONFIRMATION_CALLER: _PROJECT_VIEWING
    | {P.EDIT_RESPONDENTS, P.RECORD_CONFIRMATIONS, P.COMMENT_ON_RESPONDENTS},
    AssemblyRole.READ_ONLY: _PROJECT_VIEWING,
    AssemblyRole.READ_ONLY_NO_PERSONAL_DATA: frozenset({P.VIEW_PROJECT, P.VIEW_RESPONDENT_STATISTICS}),
}

# What an archived project withholds from everyone, admins included: what
# would change it. What stays is looking (the views and every export), editing
# and deleting respondents (a request to correct or erase someone's details
# must still be honoured), closing registration pages, cancelling a task,
# archiving and unarchiving, and the team. A page's URLs also stay editable
# while archived, so an address can be given up. An action that stays allowed
# has a permission of its own: nothing overrides this set.
WITHHELD_WHILE_ARCHIVED: frozenset[ProjectPermission] = frozenset({
    P.EDIT_PROJECT_DETAILS,
    P.EDIT_TARGETS,
    P.EDIT_RESPONDENT_FIELDS,
    P.ADD_RESPONDENTS,
    P.COMMENT_ON_RESPONDENTS,
    P.RECORD_CONFIRMATIONS,
    P.RUN_SELECTION,
    P.EDIT_SELECTION_SETTINGS,
    P.EDIT_REGISTRATION,
    P.PUBLISH_REGISTRATION,
})

# What a project's type withholds from everyone, admins included. A template
# never holds respondents, so it withholds every way of bringing them in:
# adding or importing them, running a selection, and putting a registration
# page live. Every type has a row, so a new type has to say what it withholds.
WITHHELD_BY_PROJECT_TYPE: Mapping[ProjectType, frozenset[ProjectPermission]] = {
    ProjectType.LIVE: frozenset(),
    ProjectType.TEMPLATE: frozenset({P.ADD_RESPONDENTS, P.RUN_SELECTION, P.PUBLISH_REGISTRATION}),
    ProjectType.DUMMY: frozenset(),
}

GLOBAL_ROLE_GRANTS: Mapping[GlobalRole, GlobalRoleGrants] = {
    GlobalRole.ADMIN: GlobalRoleGrants(
        global_permissions=frozenset(GlobalPermission),
        project_permissions_everywhere=frozenset(ProjectPermission),
    ),
    GlobalRole.ORGANISER: GlobalRoleGrants(
        global_permissions=frozenset({GlobalPermission.CREATE_PROJECT}),
        project_permissions_everywhere=frozenset(),
    ),
    GlobalRole.USER: GlobalRoleGrants(
        global_permissions=frozenset(),
        project_permissions_everywhere=frozenset(),
    ),
}
