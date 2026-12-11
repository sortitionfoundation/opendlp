"""ABOUTME: The registration hub's context - its set-up steps and its list of registration pages
ABOUTME: Shared by the hub view and the set-up step views that paint the hub behind their takeover dialog"""

import uuid
from typing import Any

from flask import url_for
from flask_login import current_user

from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.respondent_field_schema import FieldOnRegistrationPage
from opendlp.domain.value_objects import RespondentStatus, headline_registration_count
from opendlp.entrypoints.blueprints.registration import registration_url, short_url
from opendlp.service_layer.qr_codes import generate_qr_code_base64
from opendlp.service_layer.registration_page_service import deletable_registration_page_ids, list_registration_pages
from opendlp.service_layer.target_source_service import TargetSourceState, target_source_status
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork


def editor_url(assembly_id: uuid.UUID, url_slug: str, **kwargs: Any) -> str:
    return url_for(
        "backoffice_registration.view_registration_page", assembly_id=assembly_id, url_slug=url_slug, **kwargs
    )


def _page_row(
    page: RegistrationPage,
    assembly_id: uuid.UUID,
    deletable_ids: set[uuid.UUID],
    status_counts: dict[RespondentStatus, int],
    project_perms: frozenset[ProjectPermission],
) -> dict[str, Any]:
    """One row of the registration pages list.

    A page created outside the backoffice can lack a slug; it has no public URL
    and cannot be opened here until one is set, so it renders without links. The
    QR code encodes the short URL, matching the editor's sharing panel, so it
    only exists once a short slug does.

    ``status_counts`` is this page's respondents by status. The registration
    count is the headline figure; test submissions are counted separately.

    Closing is offered only on a published page, to someone who may close it.
    """
    page_short_url = short_url(page.short_url_slug) if page.short_url_slug else ""
    return {
        "page": page,
        "editor_url": editor_url(assembly_id, page.url_slug) if page.url_slug else "",
        "close_url": url_for(
            "backoffice_registration.save_assembly_registration",
            assembly_id=assembly_id,
            url_slug=page.url_slug,
        )
        if page.url_slug
        and page.status == RegistrationPageStatus.PUBLISHED
        and ProjectPermission.CLOSE_REGISTRATION in project_perms
        else "",
        "delete_url": url_for(
            "backoffice_registration.delete_assembly_registration_page",
            assembly_id=assembly_id,
            url_slug=page.url_slug,
        )
        if page.url_slug and page.id in deletable_ids
        else "",
        "registration_url": registration_url(page.url_slug) if page.url_slug else "",
        "short_url": page_short_url,
        "qr_code_data_url": generate_qr_code_base64(page_short_url) if page_short_url else "",
        "qr_code_url": url_for(
            "backoffice_registration.download_registration_qr_code",
            assembly_id=assembly_id,
            url_slug=page.url_slug,
        )
        if page_short_url and page.url_slug
        else "",
        "registration_count": headline_registration_count(status_counts),
        "test_submission_count": status_counts.get(RespondentStatus.TEST_SUBMISSION, 0),
    }


def registration_page_rows(
    pages: list[RegistrationPage],
    assembly_id: uuid.UUID,
    deletable_ids: set[uuid.UUID],
    counts_by_page: dict[uuid.UUID | None, dict[RespondentStatus, int]],
    project_perms: frozenset[ProjectPermission],
) -> list[dict[str, Any]]:
    """Rows for the registration pages list — also rendered behind the editor's modal.

    ``counts_by_page`` is ``count_by_registration_page_and_status``.
    """
    return [
        _page_row(page, assembly_id, deletable_ids, counts_by_page.get(page.id, {}), project_perms) for page in pages
    ]


def _setup_summary(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, data_source: str, gsheet: Any
) -> dict[str, Any] | None:
    """Status lines for the registration set-up task list, or None for gsheet assemblies.

    A gsheet assembly's fields are its spreadsheet columns, so the two field
    set-up steps don't apply and the template shows a one-liner instead.
    """
    if data_source == "gsheet" and gsheet:
        return None
    statuses = target_source_status(uow, current_user.id, assembly_id)
    fields = uow.respondent_field_definitions.list_by_assembly(assembly_id)
    on_form = sum(1 for f in fields if not f.is_derived and f.on_registration_page != FieldOnRegistrationPage.NO)
    return {
        "targets_total": len(statuses),
        "targets_covered": sum(1 for s in statuses if s.state != TargetSourceState.NONE),
        "targets_stale": sum(1 for s in statuses if s.stale),
        "fields_on_form": on_form,
    }


def registration_counts_by_page(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, project_perms: frozenset[ProjectPermission]
) -> dict[uuid.UUID | None, dict[RespondentStatus, int]]:
    """Respondents per registration page and status, or none for whoever may not see statistics."""
    if ProjectPermission.VIEW_RESPONDENT_STATISTICS not in project_perms:
        return {}
    return uow.respondents.count_by_registration_page_and_status(assembly_id)


def load_registration_page_rows(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, project_perms: frozenset[ProjectPermission]
) -> list[dict[str, Any]]:
    """Load the pages list rows on their own, for a response that redraws only the list."""
    pages = list_registration_pages(uow, current_user.id, assembly_id)
    deletable_ids = deletable_registration_page_ids(uow, current_user.id, assembly_id)
    counts_by_page = registration_counts_by_page(uow, assembly_id, project_perms)
    return registration_page_rows(pages, assembly_id, deletable_ids, counts_by_page, project_perms)


def registration_hub_context(
    uow: AbstractUnitOfWork,
    assembly_id: uuid.UUID,
    data_source: str,
    gsheet: Any,
    project_perms: frozenset[ProjectPermission],
) -> dict[str, Any]:
    """What the registration hub template needs: the set-up steps and the pages list.

    Shared with the set-up step views, which paint the hub behind their takeover dialog.
    """
    pages = list_registration_pages(uow, current_user.id, assembly_id)
    deletable_ids = deletable_registration_page_ids(uow, current_user.id, assembly_id)
    counts_by_page = registration_counts_by_page(uow, assembly_id, project_perms)
    page_rows = registration_page_rows(pages, assembly_id, deletable_ids, counts_by_page, project_perms)
    return {
        "page_rows": page_rows,
        "registration_totals": _registration_totals(page_rows, counts_by_page),
        "setup_summary": _setup_summary(uow, assembly_id, data_source, gsheet),
    }


def _registration_totals(
    page_rows: list[dict[str, Any]], counts_by_page: dict[uuid.UUID | None, dict[RespondentStatus, int]]
) -> dict[str, int]:
    """The tab's headline numbers: how many respondents came from where.

    The registration and test submission counts are the sums of the pages list,
    so the tiles always add up to the table. ``non_registration_count`` is every
    headline-status respondent who did not come through a registration page, so
    it plus ``registration_count`` equals the dashboard's "Number of respondents".
    """
    return {
        "registration_count": sum(row["registration_count"] for row in page_rows),
        "test_submission_count": sum(row["test_submission_count"] for row in page_rows),
        "non_registration_count": headline_registration_count(counts_by_page.get(None, {})),
    }
