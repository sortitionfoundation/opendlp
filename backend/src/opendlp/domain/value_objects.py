"""ABOUTME: Value objects and enums for OpenDLP domain models
ABOUTME: Defines shared enums and validation functions used across domain objects"""

from dataclasses import dataclass
from enum import Enum

from opendlp.translations import lazy_gettext as _l


class GlobalRole(Enum):
    ADMIN = "admin"
    ORGANISER = "organiser"
    USER = "user"


# for forms etc
global_role_options = {
    GlobalRole.USER.name: _l("User — Access to the projects they are added to"),
    GlobalRole.ORGANISER.name: _l("Organiser — Can create projects, and manage the ones they belong to"),
    GlobalRole.ADMIN.name: _l("Admin — Full system access including user management"),
}

# Short labels, for a tag or a badge. Kept next to the role definitions so a
# renamed role cannot leave a stale label behind somewhere.
global_role_labels = {
    GlobalRole.USER: _l("User"),
    GlobalRole.ORGANISER: _l("Organiser"),
    GlobalRole.ADMIN: _l("Admin"),
}

# What the role means, written for the person who holds it. Shown on the
# profile page under the label.
global_role_descriptions = {
    GlobalRole.USER: _l("You can see the projects you have been added to. A Project Manager can add you to one."),
    GlobalRole.ORGANISER: _l(
        "You can create projects. You can see the projects you have been added to, and the ones you create."
    ),
    GlobalRole.ADMIN: _l("You can see and manage every project, and manage users and invites."),
}


class AssemblyRole(Enum):
    ASSEMBLY_MANAGER = "assembly-manager"
    CONFIRMATION_CALLER = "confirmation-caller"
    READ_ONLY = "read-only"
    READ_ONLY_NO_PERSONAL_DATA = "read-only-no-personal-data"


# Each role as a form offers it: its label, then what it may do.
assembly_role_descriptions = {
    AssemblyRole.ASSEMBLY_MANAGER: _l("Project Manager — Can manage the project and add other users"),
    AssemblyRole.CONFIRMATION_CALLER: _l("Confirmation Caller — Can call confirmations for selected participants"),
    AssemblyRole.READ_ONLY: _l(
        "Read Only (all data) — Can view the project and its respondents but cannot make changes"
    ),
    AssemblyRole.READ_ONLY_NO_PERSONAL_DATA: _l(
        "Read Only (no personal data) — Can see the project and counts of respondents, but not their records. "
        "Counts of small groups can still point to a particular person."
    ),
}

# The roles the forms offer, in the order they offer them.
assembly_role_options = {role.name: assembly_role_descriptions[role] for role in AssemblyRole}


# Short labels, for a table cell or a sentence. Kept next to the role
# definitions so a renamed role cannot leave a stale label behind somewhere.
assembly_role_labels = {
    AssemblyRole.ASSEMBLY_MANAGER: _l("Project Manager"),
    AssemblyRole.CONFIRMATION_CALLER: _l("Confirmation Caller"),
    AssemblyRole.READ_ONLY: _l("Read Only (all data)"),
    AssemblyRole.READ_ONLY_NO_PERSONAL_DATA: _l("Read Only (no personal data)"),
}

# What the email sent to someone given a role says that role may do: a heading,
# then a sentence addressed to them.
assembly_role_email_headings = {
    AssemblyRole.ASSEMBLY_MANAGER: _l("Project Manager permissions:"),
    AssemblyRole.CONFIRMATION_CALLER: _l("Confirmation Caller Permissions:"),
    AssemblyRole.READ_ONLY: _l("Read Only (all data) permissions:"),
    AssemblyRole.READ_ONLY_NO_PERSONAL_DATA: _l("Read Only (no personal data) permissions:"),
}

assembly_role_email_summaries = {
    AssemblyRole.ASSEMBLY_MANAGER: _l(
        "As a Project Manager, you can change the project's settings, add other team members, "
        "and run every part of the project."
    ),
    AssemblyRole.CONFIRMATION_CALLER: _l(
        "As a Confirmation Caller, you can call confirmations for selected participants."
    ),
    AssemblyRole.READ_ONLY: _l(
        "As a Read Only (all data) member, you can view the project and its respondents but cannot make changes."
    ),
    AssemblyRole.READ_ONLY_NO_PERSONAL_DATA: _l(
        "As a Read Only (no personal data) member, you can see the project and counts of its respondents, "
        "but not their records, and cannot make changes. Counts of small groups can still point to a "
        "particular person."
    ),
}


class AssemblyStatus(Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"


# Short labels, for a tag or a badge. Kept next to the status definitions so a
# renamed status cannot leave a stale label behind somewhere.
assembly_status_labels = {
    AssemblyStatus.ACTIVE: _l("Active"),
    AssemblyStatus.ARCHIVED: _l("Archived"),
}


class ProjectType(Enum):
    """What a project is for, which decides what it may hold and how it clones.

    LIVE is a real project, with real personal data. TEMPLATE is a starting point
    for live projects and never holds respondents. DUMMY is for demos, trainings
    and trying things out: it may hold made-up respondents, never real personal
    data, and is the only type whose respondents may be cloned.
    """

    LIVE = "live"
    TEMPLATE = "template"
    DUMMY = "dummy"


project_type_labels = {
    ProjectType.LIVE: _l("Live"),
    ProjectType.TEMPLATE: _l("Template"),
    ProjectType.DUMMY: _l("Demo or training"),
}

# For a radio group or a select: the member's name, and its label.
project_type_options = {project_type.name: label for project_type, label in project_type_labels.items()}

project_type_descriptions = {
    ProjectType.LIVE: _l("A real project, with real personal data."),
    ProjectType.TEMPLATE: _l("A starting point for live projects. It never holds respondents."),
    ProjectType.DUMMY: _l("For demos, trainings and trying things out. Never use real personal data in it."),
}


class DataSource(Enum):
    """Where a project's targets and respondents are managed."""

    UNDECIDED = ""
    OPENDLP = "opendlp"
    GSHEET = "gsheet"


data_source_labels = {
    DataSource.OPENDLP: _l("In OpenDLP"),
    DataSource.GSHEET: _l("In Google Sheets"),
}


class TargetsSource(Enum):
    """How an organiser means to get targets into a project held in OpenDLP."""

    UNDECIDED = ""
    MANUAL = "manual"
    CSV = "csv"


targets_source_labels = {
    TargetsSource.UNDECIDED: _l("Decide later"),
    TargetsSource.MANUAL: _l("Create inside OpenDLP"),
    TargetsSource.CSV: _l("Import from CSV"),
}


class RespondentsSource(Enum):
    """How an organiser means to get respondents into a project held in OpenDLP."""

    UNDECIDED = ""
    REGISTRATION = "registration"
    CSV = "csv"


respondents_source_labels = {
    RespondentsSource.UNDECIDED: _l("Decide later"),
    RespondentsSource.REGISTRATION: _l("Through OpenDLP registration"),
    RespondentsSource.CSV: _l("Import from CSV"),
}


class ContentStyle(Enum):
    """How a registration page's intro is styled when it is rendered.

    GOVUK adds a default GOV.UK class to every heading, paragraph, list and
    link the author left without a class; PLAIN renders the HTML as written.
    """

    PLAIN = "plain"
    GOVUK = "govuk"


content_style_labels = {
    ContentStyle.GOVUK: _l("Accessible (recommended)"),
    ContentStyle.PLAIN: _l("Plain — bring your own styles"),
}


class SelectionRunStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ManageOldTabsState(Enum):
    FRESH = "fresh"
    ERROR = "error"
    LIST_RUNNING = "list_running"
    LIST_COMPLETED = "list_completed"
    DELETE_RUNNING = "delete_running"
    DELETE_COMPLETED = "delete_completed"


class ManageOldTabsStatus:
    def __init__(self, state: ManageOldTabsState = ManageOldTabsState.FRESH) -> None:
        self.state = state

    @property
    def is_fresh(self) -> bool:
        return self.state == ManageOldTabsState.FRESH

    @property
    def is_running(self) -> bool:
        return self.state in (ManageOldTabsState.LIST_RUNNING, ManageOldTabsState.DELETE_RUNNING)

    @property
    def is_completed(self) -> bool:
        return self.state in (ManageOldTabsState.LIST_COMPLETED, ManageOldTabsState.DELETE_COMPLETED)

    @property
    def is_error(self) -> bool:
        return self.state == ManageOldTabsState.ERROR

    @property
    def is_list_completed(self) -> bool:
        return self.state == ManageOldTabsState.LIST_COMPLETED


class SelectionTaskType(Enum):
    LOAD_GSHEET = "load_gsheet"
    SELECT_GSHEET = "select_gsheet"
    TEST_SELECT_GSHEET = "test_select_gsheet"
    LOAD_REPLACEMENT_GSHEET = "load_replacement_gsheet"
    SELECT_REPLACEMENT_GSHEET = "select_replacement_gsheet"
    LIST_OLD_TABS = "list_old_tabs"
    DELETE_OLD_TABS = "delete_old_tabs"
    SELECT_FROM_DB = "select_from_db"
    TEST_SELECT_FROM_DB = "test_select_from_db"
    SELECT_REPLACEMENT_FROM_DB = "select_replacement_from_db"
    # Not a background task: records an organiser resetting every respondent to the pool.
    RESET_TO_POOL = "reset_to_pool"


# Labels for the run history table and the "Task:" line of the progress modals.
# Kept next to the task types so a task type added later cannot go unlabelled.
selection_task_type_labels = {
    SelectionTaskType.LOAD_GSHEET: _l("Load from Google Sheets"),
    SelectionTaskType.SELECT_GSHEET: _l("Select from Google Sheets"),
    SelectionTaskType.TEST_SELECT_GSHEET: _l("Test select from Google Sheets"),
    SelectionTaskType.LOAD_REPLACEMENT_GSHEET: _l("Load replacement data from Google Sheets"),
    SelectionTaskType.SELECT_REPLACEMENT_GSHEET: _l("Select replacements from Google Sheets"),
    SelectionTaskType.LIST_OLD_TABS: _l("List old tabs"),
    SelectionTaskType.DELETE_OLD_TABS: _l("Delete old tabs"),
    SelectionTaskType.SELECT_FROM_DB: _l("Select from database"),
    SelectionTaskType.TEST_SELECT_FROM_DB: _l("Test select from database"),
    SelectionTaskType.SELECT_REPLACEMENT_FROM_DB: _l("Select replacements from database"),
    SelectionTaskType.RESET_TO_POOL: _l("Reset all to pool"),
}

# The task types that run the selection algorithm over the database.
DB_SELECTION_TASK_TYPES: frozenset[SelectionTaskType] = frozenset({
    SelectionTaskType.SELECT_FROM_DB,
    SelectionTaskType.TEST_SELECT_FROM_DB,
    SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
})

# The task types that write to an assembly - its respondent rows or its
# spreadsheet - and so must never run at the same time as each other on one
# assembly. A task type that only reads is left out. A task type added later
# must be classified here.
WRITING_TASK_TYPES: frozenset[SelectionTaskType] = frozenset({
    SelectionTaskType.SELECT_GSHEET,
    SelectionTaskType.TEST_SELECT_GSHEET,
    SelectionTaskType.SELECT_REPLACEMENT_GSHEET,
    SelectionTaskType.DELETE_OLD_TABS,
    SelectionTaskType.SELECT_FROM_DB,
    SelectionTaskType.TEST_SELECT_FROM_DB,
    SelectionTaskType.SELECT_REPLACEMENT_FROM_DB,
})


class GSheetExportKind(Enum):
    """What an assembly's saved Google Sheet export target is for.

    Each kind gets its own row, so it can have its own spreadsheet as well as its
    own worksheet - respondent data is personal and its sheet needs tight sharing,
    while the dashboard's is aggregate counts an organiser may want to publish.
    Nothing stops an organiser pointing two kinds at the same spreadsheet; what
    keeps the personal data safe is the sharing on the sheet holding it, not this.
    """

    RESPONDENTS = "RESPONDENTS"
    DASHBOARD = "DASHBOARD"
    TARGETS = "TARGETS"


class RespondentStatus(Enum):
    """Status of a respondent in the selection process.

    TEST_SUBMISSION is for respondents created via a TEST registration page.
    They are quarantined from the selection pool but can be promoted to POOL.
    """

    TEST_SUBMISSION = "TEST_SUBMISSION"
    POOL = "POOL"
    SELECTED = "SELECTED"
    CONFIRMED = "CONFIRMED"
    WITHDRAWN = "WITHDRAWN"
    DELETED = "DELETED"

    @classmethod
    def from_str(cls, value: str) -> RespondentStatus | None:
        """Parse a string to RespondentStatus, returning None for invalid values."""
        if not value:
            return None
        try:
            return cls(value)
        except ValueError:
            return None


# Short labels, for a tag, a badge or a filter. Kept next to the status
# definitions so a renamed status cannot leave a stale label behind somewhere.
# Listed in the order a respondent moves through them, which is the order the
# respondents list offers them as filters.
respondent_status_labels = {
    RespondentStatus.POOL: _l("Pool"),
    RespondentStatus.SELECTED: _l("Selected"),
    RespondentStatus.CONFIRMED: _l("Confirmed"),
    RespondentStatus.WITHDRAWN: _l("Withdrawn"),
    RespondentStatus.TEST_SUBMISSION: _l("Test submission"),
    RespondentStatus.DELETED: _l("Deleted"),
}


@dataclass(frozen=True)
class StatusColour:
    """How a status is coloured on the page: the colour of its tag, and of its dot."""

    tag: str  # a colour the tag component knows: "grey", "blue", "green", "yellow" or "red"
    dot: str  # a CSS colour for the dot before a status (a table cell, a menu item)


# The colour of each status wherever one is shown: the Respondents table, the
# selection progress, a respondent's status badge and its Change status menu.
# Kept beside the labels so a new status gets a colour where it gets a label,
# rather than quietly turning grey in one of those places. A traffic light: in
# the pool grey, selected (waiting to be confirmed) amber, confirmed green,
# withdrawn red.
respondent_status_colours = {
    RespondentStatus.POOL: StatusColour(tag="grey", dot="var(--color-secondary-text)"),
    RespondentStatus.SELECTED: StatusColour(tag="yellow", dot="var(--color-warning-400)"),
    RespondentStatus.CONFIRMED: StatusColour(tag="green", dot="var(--color-success-400)"),
    RespondentStatus.WITHDRAWN: StatusColour(tag="red", dot="var(--color-error-400)"),
    RespondentStatus.TEST_SUBMISSION: StatusColour(tag="blue", dot="var(--color-info-400)"),
    RespondentStatus.DELETED: StatusColour(tag="grey", dot="var(--color-borders-dividers)"),
}

# The statuses that make someone one of the assembly's respondents: in the pool,
# picked from it, or picked and confirmed. A withdrawn person is no longer part
# of the pool a target is measured against, a test submission was never in it,
# and a deleted one has had its details blanked. Written as the statuses that do
# count rather than the ones that do not, so a status added later has to be
# considered rather than quietly counted.
COUNTED_RESPONDENT_STATUSES: list[RespondentStatus] = [
    RespondentStatus.POOL,
    RespondentStatus.SELECTED,
    RespondentStatus.CONFIRMED,
]

# Everyone who ever became one of the assembly's respondents, withdrawals
# included. Wider than COUNTED_RESPONDENT_STATUSES on purpose: a withdrawal is no
# longer part of the pool a target is measured against, but it is still a
# registration that happened, so a headline "how many people registered" figure
# has to count it. Test submissions were never real and deleted details are gone.
HEADLINE_RESPONDENT_STATUSES: list[RespondentStatus] = [
    RespondentStatus.POOL,
    RespondentStatus.SELECTED,
    RespondentStatus.CONFIRMED,
    RespondentStatus.WITHDRAWN,
]


def headline_registration_count(status_counts: dict[RespondentStatus, int]) -> int:
    """How many people registered, from a per-status count such as ``count_by_status``.

    The one definition of the headline figure, so every place that shows it agrees.
    """
    return sum(status_counts.get(status, 0) for status in HEADLINE_RESPONDENT_STATUSES)


# Confirmed is selected and then confirmed, so both count as selected.
SELECTED_RESPONDENT_STATUSES: list[RespondentStatus] = [
    RespondentStatus.SELECTED,
    RespondentStatus.CONFIRMED,
]


# Manual transitions allowed from the backoffice view-respondent page.
# Any move between the four active statuses is permitted; moves to or from
# DELETED are excluded (DELETED is reached only via the GDPR delete form).
# TEST_SUBMISSION moves only to and from POOL, so a real registration marked
# as a test can be promoted, and a test registration left in the pool can be
# marked as a test.
ALLOWED_SELECTION_STATUS_TRANSITIONS: dict[RespondentStatus, list[RespondentStatus]] = {
    RespondentStatus.TEST_SUBMISSION: [RespondentStatus.POOL],
    RespondentStatus.POOL: [
        RespondentStatus.SELECTED,
        RespondentStatus.CONFIRMED,
        RespondentStatus.WITHDRAWN,
        RespondentStatus.TEST_SUBMISSION,
    ],
    RespondentStatus.SELECTED: [RespondentStatus.POOL, RespondentStatus.CONFIRMED, RespondentStatus.WITHDRAWN],
    RespondentStatus.CONFIRMED: [RespondentStatus.POOL, RespondentStatus.SELECTED, RespondentStatus.WITHDRAWN],
    RespondentStatus.WITHDRAWN: [RespondentStatus.POOL, RespondentStatus.SELECTED, RespondentStatus.CONFIRMED],
    RespondentStatus.DELETED: [],
}


class RespondentAction(Enum):
    """Type of action a RespondentComment records.

    NONE is a plain comment with no system action attached.
    CREATE records the initial creation of the respondent.
    EDIT records a change to the respondent's attributes or eligibility flags.
    STATUS_CHANGE records a manual selection-status transition.
    SELECT records inclusion in a selection run.
    RESET records a reset of all respondents back to the pool.
    DELETE records a GDPR personal-data deletion.
    """

    NONE = "NONE"
    CREATE = "CREATE"
    EDIT = "EDIT"
    STATUS_CHANGE = "STATUS_CHANGE"
    SELECT = "SELECT"
    RESET = "RESET"
    DELETE = "DELETE"


# The comment text selection stores on each respondent it picks (with action SELECT and the run's id). Stored in
# English; the respondent page shows the round's name in its place.
GENERATED_SELECTION_COMMENT = "Selected in run"


class RespondentSourceType(Enum):
    """Source of respondent data"""

    REGISTRATION_FORM = "REGISTRATION_FORM"
    CSV_IMPORT = "CSV_IMPORT"
    NATIONBUILDER_SYNC = "NATIONBUILDER_SYNC"
    MANUAL_ENTRY = "MANUAL_ENTRY"


@dataclass(frozen=True)
class ProgressInfo:
    """Generic progress information for display in UI components.

    Consumed by the progress_indicator Jinja macro in modal.html.
    When total is set, the macro renders a determinate progress bar.
    When total is None, it renders a spinner with the label.
    """

    label: str
    current: int | None = None
    total: int | None = None

    @property
    def percent(self) -> float | None:
        """Percentage complete, or None if total is not set or zero."""
        if self.total and self.current is not None:
            return self.current / self.total * 100
        return None
