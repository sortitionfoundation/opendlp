"""ABOUTME: The project lists: the cards of Your projects, and the admins' All projects table, each with its facts
ABOUTME: Fetches each fact for the whole list in one query, so a page costs the same however many projects it shows"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from opendlp.domain.assembly import Assembly
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.domain.registration_page import RegistrationPageStatus, RegistrationSummary, summarise_registration
from opendlp.domain.value_objects import AssemblyStatus, DataSource

from .assembly_service import GSHEET_SOURCE, OPENDLP_SOURCE, CSVUploadStatus, determine_data_source
from .exceptions import UserNotFoundError
from .permissions import check_global_permission, has_project_permission
from .repositories import AssemblyListQuery
from .unit_of_work import AbstractUnitOfWork
from .user_service import get_user_member_assemblies

DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 100


@dataclass(frozen=True)
class ProjectRow:
    """One row of the All projects table: what is shown, and what the row actions need."""

    assembly_id: uuid.UUID
    title: str
    status: AssemblyStatus
    created_at: datetime
    updated_at: datetime
    # "gsheet", or "csv" for a project held in OpenDLP, as determine_data_source says.
    data_source: str
    respondents_count: int
    registration: RegistrationSummary
    # How many registration pages archiving would close; the archive dialog says so.
    published_pages_count: int
    # Whether the viewer holds a role on the project.
    is_member: bool

    @property
    def is_archived(self) -> bool:
        return self.status == AssemblyStatus.ARCHIVED


@dataclass(frozen=True)
class ProjectCard:
    """One card of Your projects: the project, the facts the card shows, and what its menu needs."""

    assembly: Assembly
    # Whether the viewer may archive and unarchive it, and so gets the card's menu.
    can_archive: bool
    # How many registration pages archiving would close; the archive dialog says so.
    published_pages_count: int
    registration: RegistrationSummary = RegistrationSummary.NONE
    # "gsheet", or "csv" for a project held in OpenDLP, as on the All projects table.
    data_source: str = OPENDLP_SOURCE

    @property
    def uses_google_sheets(self) -> bool:
        return self.data_source == GSHEET_SOURCE


@dataclass(frozen=True)
class _ListFacts:
    """The facts the project lists show beside each project, fetched for the whole list at once."""

    data_sources: dict[uuid.UUID, str]
    respondents: dict[uuid.UUID, int]
    page_statuses: dict[uuid.UUID, list[RegistrationPageStatus]]


def _list_facts(uow: AbstractUnitOfWork, ids: list[uuid.UUID], stored: dict[uuid.UUID, DataSource]) -> _ListFacts:
    """Each project's data source, respondent count and registration page statuses: four queries for any number.

    The data source follows determine_data_source, as the project's own page
    does: a Google Sheet, or data held in OpenDLP, decides; before either, what
    the organiser chose (`stored`).
    """
    gsheets = uow.assembly_gsheets.get_by_assembly_ids(ids)
    targets = uow.target_categories.count_by_assembly_ids(ids)
    respondents = uow.respondents.count_by_assembly_ids(ids)
    page_statuses = uow.registration_pages.statuses_by_assembly_ids(ids)
    data_sources = {}
    for assembly_id in ids:
        csv_status = CSVUploadStatus(
            targets_count=targets.get(assembly_id, 0),
            respondents_count=respondents.get(assembly_id, 0),
            csv_config=None,
        )
        # Whether the source is locked does not matter to a list, only which it is.
        data_sources[assembly_id] = determine_data_source(gsheets.get(assembly_id), csv_status, stored[assembly_id])[0]
    return _ListFacts(data_sources=data_sources, respondents=respondents, page_statuses=page_statuses)


def list_your_projects(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, status: AssemblyStatus = AssemblyStatus.ACTIVE
) -> list[ProjectCard]:
    """The cards of Your projects: the projects with this status the user holds a role on, newest first.

    Admins too see only their own here, as get_user_member_assemblies says.
    Each card's registration and data source are fetched for every card at
    once, so the page costs the same queries however many cards it shows.

    Raises:
        UserNotFoundError: If the user does not exist

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    assemblies = get_user_member_assemblies(uow, user_id, status=status)
    facts = _list_facts(uow, [a.id for a in assemblies], {a.id: a.data_source for a in assemblies})
    cards = []
    for assembly in assemblies:
        statuses = facts.page_statuses.get(assembly.id, [])
        cards.append(
            ProjectCard(
                assembly=assembly,
                can_archive=has_project_permission(user, assembly, ProjectPermission.ARCHIVE_PROJECT),
                published_pages_count=statuses.count(RegistrationPageStatus.PUBLISHED),
                registration=summarise_registration(statuses),
                data_source=facts.data_sources[assembly.id],
            )
        )
    return cards


@dataclass(frozen=True)
class ProjectPage:
    rows: list[ProjectRow]
    total_count: int
    total_pages: int
    page: int
    per_page: int


def list_all_projects(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    query: AssemblyListQuery,
    page: int = 1,
    per_page: int = DEFAULT_PER_PAGE,
) -> ProjectPage:
    """One page of every project matching `query`, for someone who may see every project.

    A page number past the end gives an empty page; a page below 1 or a
    per_page outside 1..MAX_PER_PAGE falls back to the first page and the
    default size, as the admin users list does.

    The facts beside each project - its data source, respondents and
    registration - are fetched for the whole page at once: four queries
    however many rows the page holds.

    Raises:
        UserNotFoundError: If the user does not exist
        InsufficientPermissions: If the user may not see every project

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    check_global_permission(user, GlobalPermission.SEE_ALL_PROJECTS)

    page = max(page, 1)
    if per_page < 1 or per_page > MAX_PER_PAGE:
        per_page = DEFAULT_PER_PAGE

    assemblies, total_count = uow.assemblies.list_page(query, limit=per_page, offset=(page - 1) * per_page)
    facts = _list_facts(uow, [a.id for a in assemblies], {a.id: a.data_source for a in assemblies})
    member_of = {role.assembly_id for role in user.assembly_roles}

    rows = []
    for assembly in assemblies:
        statuses = facts.page_statuses.get(assembly.id, [])
        rows.append(
            ProjectRow(
                assembly_id=assembly.id,
                title=assembly.title,
                status=assembly.status,
                created_at=assembly.created_at,
                updated_at=assembly.updated_at,
                data_source=facts.data_sources[assembly.id],
                respondents_count=facts.respondents.get(assembly.id, 0),
                registration=summarise_registration(statuses),
                published_pages_count=statuses.count(RegistrationPageStatus.PUBLISHED),
                is_member=assembly.id in member_of,
            )
        )

    total_pages = (total_count + per_page - 1) // per_page
    return ProjectPage(rows=rows, total_count=total_count, total_pages=total_pages, page=page, per_page=per_page)
