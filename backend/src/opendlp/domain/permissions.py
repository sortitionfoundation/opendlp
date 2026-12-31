"""ABOUTME: Fine-grained permissions, and the permissions each global and project role grants
ABOUTME: Pure data - the checks that read it live in service_layer/permissions.py"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from opendlp.domain.value_objects import AssemblyRole, GlobalRole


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
    CANCEL_TASK = "cancel-task"
    EXPORT_REPORTS = "export-reports"
    EDIT_REGISTRATION = "edit-registration"
    EDIT_REGISTRATION_URLS = "edit-registration-urls"
    PUBLISH_REGISTRATION = "publish-registration"
    CLOSE_REGISTRATION = "close-registration"
    MANAGE_ADDRESS_CHECK = "manage-address-check"
    REVIEW_ADDRESS_CHECK = "review-address-check"
    EXPORT_INVITED_ADDRESSES = "export-invited-addresses"
    DELETE_INVITED_ADDRESSES = "delete-invited-addresses"
    COMMENT_ON_PROJECT = "comment-on-project"
    REDACT_PROJECT_COMMENTS = "redact-project-comments"


class GlobalPermission(Enum):
    """Something a user may do outside any one project."""

    CREATE_PROJECT = "create-project"
    SEE_ALL_PROJECTS = "see-all-projects"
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
    | {P.EDIT_RESPONDENTS, P.RECORD_CONFIRMATIONS, P.COMMENT_ON_RESPONDENTS, P.COMMENT_ON_PROJECT},
    AssemblyRole.READ_ONLY: _PROJECT_VIEWING,
    AssemblyRole.READ_ONLY_NO_PERSONAL_DATA: frozenset({P.VIEW_PROJECT, P.VIEW_RESPONDENT_STATISTICS}),
}

# What an archived project withholds from everyone, admins included: what
# would change it. What stays is looking (the views and every export), editing
# and deleting respondents (a request to correct or erase someone's details
# must still be honoured), closing registration pages, cancelling a task,
# archiving and unarchiving, and the team. A page's URLs also stay editable
# while archived, so an address can be given up. The invited addresses can
# still be downloaded and deleted - they are personal data to tidy away - but
# setting up the address check and reviewing addresses change who can be
# selected. Comments on the project stop, but the text of one can still be
# removed, as it may name someone. An action that stays allowed has a permission of its own: nothing
# overrides this set.
WITHHELD_WHILE_ARCHIVED: frozenset[ProjectPermission] = frozenset({
    P.EDIT_PROJECT_DETAILS,
    P.EDIT_TARGETS,
    P.EDIT_RESPONDENT_FIELDS,
    P.ADD_RESPONDENTS,
    P.COMMENT_ON_RESPONDENTS,
    P.RECORD_CONFIRMATIONS,
    P.RUN_SELECTION,
    P.EDIT_REGISTRATION,
    P.PUBLISH_REGISTRATION,
    P.MANAGE_ADDRESS_CHECK,
    P.REVIEW_ADDRESS_CHECK,
    P.COMMENT_ON_PROJECT,
})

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
