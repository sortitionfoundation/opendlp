"""ABOUTME: Reads the All projects page's filters and sort from its query string, and writes them back
ABOUTME: Unknown or stale values fall back to the defaults, so a shared or bookmarked URL never fails"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl

from opendlp.domain.value_objects import AssemblyStatus, ProjectType
from opendlp.service_layer.project_listing import DEFAULT_PER_PAGE, MAX_PER_PAGE
from opendlp.service_layer.repositories import AssemblyListQuery, AssemblySort

STATUS_CHOICES = {
    "active": AssemblyStatus.ACTIVE,
    "archived": AssemblyStatus.ARCHIVED,
    "all": None,
}
REGISTRATION_CHOICES = {
    "": None,
    "published": True,
    "unpublished": False,
}
# "" for every type, else a type's value: live, template, dummy.
PROJECT_TYPE_CHOICES: dict[str, ProjectType | None] = {"": None, **{t.value: t for t in ProjectType}}
SORT_CHOICES = {sort.value: sort for sort in AssemblySort}
DIRECTIONS = ("asc", "desc")
# Newest first for the dates, A to Z for the title, unless the URL says otherwise.
_DEFAULT_DIRECTION = {AssemblySort.CREATED: "desc", AssemblySort.UPDATED: "desc", AssemblySort.TITLE: "asc"}


@dataclass(frozen=True)
class AllProjectsParams:
    """The All projects page's state, every value already checked."""

    status: str = "active"
    registration: str = ""
    # The id of the user whose projects these are, as the URL carries it; empty for no such filter.
    member: str = ""
    project_type: str = ""
    sort: str = AssemblySort.CREATED.value
    direction: str = "desc"
    page: int = 1
    per_page: int = DEFAULT_PER_PAGE

    @classmethod
    def from_args(cls, args: Mapping[str, str]) -> AllProjectsParams:
        status = args.get("status", "active")
        registration = args.get("registration", "")
        project_type = args.get("type", "")
        sort = args.get("sort", AssemblySort.CREATED.value)
        if sort not in SORT_CHOICES:
            sort = AssemblySort.CREATED.value
        direction = args.get("dir", "")
        if direction not in DIRECTIONS:
            direction = _DEFAULT_DIRECTION[SORT_CHOICES[sort]]
        return cls(
            status=status if status in STATUS_CHOICES else "active",
            registration=registration if registration in REGISTRATION_CHOICES else "",
            member=_user_id(args.get("member")),
            project_type=project_type if project_type in PROJECT_TYPE_CHOICES else "",
            sort=sort,
            direction=direction,
            page=_positive_int(args.get("page"), 1),
            per_page=_per_page(args.get("per_page")),
        )

    @classmethod
    def from_query_string(cls, query_string: str) -> AllProjectsParams:
        """From a raw query string, such as a row action posts to come back to the same view."""
        return cls.from_args(dict(parse_qsl(query_string)))

    @property
    def is_filtered(self) -> bool:
        return self.status != "active" or bool(self.registration) or bool(self.member) or bool(self.project_type)

    def list_query(self) -> AssemblyListQuery:
        return AssemblyListQuery(
            status=STATUS_CHOICES[self.status],
            registration_published=REGISTRATION_CHOICES[self.registration],
            member_user_id=uuid.UUID(self.member) if self.member else None,
            project_type=PROJECT_TYPE_CHOICES[self.project_type],
            sort=SORT_CHOICES[self.sort],
            descending=self.direction == "desc",
        )

    def url_args(self, with_page: bool = True) -> dict[str, Any]:
        """The query string arguments that rebuild this view, leaving out the defaults."""
        url_args: dict[str, Any] = {}
        if self.status != "active":
            url_args["status"] = self.status
        if self.registration:
            url_args["registration"] = self.registration
        if self.member:
            url_args["member"] = self.member
        if self.project_type:
            url_args["type"] = self.project_type
        if self.sort != AssemblySort.CREATED.value or self.direction != "desc":
            url_args["sort"] = self.sort
            url_args["dir"] = self.direction
        if self.per_page != DEFAULT_PER_PAGE:
            url_args["per_page"] = self.per_page
        if with_page and self.page != 1:
            url_args["page"] = self.page
        return url_args


def _user_id(value: str | None) -> str:
    """The user id in its canonical form, or empty if it is not one - an email from an old link, say."""
    try:
        return str(uuid.UUID((value or "").strip()))
    except ValueError:
        return ""


def _positive_int(value: str | None, default: int) -> int:
    try:
        number = int(value) if value is not None else default
    except ValueError:
        return default
    return number if number >= 1 else default


def _per_page(value: str | None) -> int:
    number = _positive_int(value, DEFAULT_PER_PAGE)
    return number if number <= MAX_PER_PAGE else DEFAULT_PER_PAGE
