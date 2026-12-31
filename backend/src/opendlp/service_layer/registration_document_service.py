"""ABOUTME: Service layer for registration document upload, listing, deletion and serving
ABOUTME: Validates and stores PDFs, builds <a> download snippets, resolves documents for the public route"""

import uuid
from collections.abc import Callable

from opendlp.config import get_max_documents_per_assembly, get_max_pdf_upload_bytes
from opendlp.domain import activity_events
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_document import RegistrationDocument, generate_document_html
from opendlp.domain.registration_page import RegistrationPage
from opendlp.domain.uploads import human_size, sanitise_original_filename

from .document_processing import validate_pdf
from .exceptions import (
    DocumentQuotaExceeded,
    RegistrationDocumentNotFoundError,
    RegistrationPageNotFoundError,
)
from .permissions import require_project_permission_for
from .registration_page_service import page_for_assembly
from .unit_of_work import AbstractUnitOfWork


def _load_page(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> RegistrationPage:
    page = page_for_assembly(uow, assembly_id)
    if not page:
        raise RegistrationPageNotFoundError(f"Assembly {assembly_id} does not have a registration page")
    return page


def add_registration_document(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    raw: bytes,
    original_filename: str = "",
    label: str = "",
) -> RegistrationDocument:
    user, _assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)

    validated = validate_pdf(raw, max_bytes=get_max_pdf_upload_bytes())
    clean_filename = sanitise_original_filename(original_filename)
    # Label defaults to the filename; a future editor lets organisers change it.
    effective_label = label or clean_filename
    # Content-addressed dedup: identical bytes on a page collapse to one row.
    # The original filename is kept; the caller's label always wins on re-upload.
    existing = uow.registration_documents.get_by_assembly_and_sha(assembly_id, validated.sha256)
    if existing is not None:
        if existing.label != effective_label:
            uow.record(
                activity_events.RegistrationDocumentRelabelled(
                    assembly_id, document_id=existing.id, label=effective_label, old_label=existing.label
                )
            )
            existing.label = effective_label
            uow.commit()
        return existing.create_detached_copy()

    limit = get_max_documents_per_assembly()
    if uow.registration_documents.count_by_assembly_id(assembly_id) >= limit:
        raise DocumentQuotaExceeded(limit)

    document = RegistrationDocument.from_validated(
        assembly_id,
        validated,
        created_by=user.id,
        label=effective_label,
        original_filename=clean_filename,
    )
    uow.registration_documents.add(document)
    uow.record(activity_events.RegistrationDocumentAdded(assembly_id, document_id=document.id, label=document.label))
    return document.create_detached_copy()


def list_registration_documents(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> list[RegistrationDocument]:
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    return [document.create_detached_copy() for document in uow.registration_documents.list_by_assembly_id(assembly_id)]


def delete_registration_document(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    document = uow.registration_documents.get(document_id)
    if document is None or document.assembly_id != assembly_id:
        raise RegistrationDocumentNotFoundError(f"Document {document_id} not found for this registration page")
    uow.registration_documents.delete(document)
    uow.record(activity_events.RegistrationDocumentDeleted(assembly_id, document_id=document.id, label=document.label))


def set_registration_document_label(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, document_id: uuid.UUID, label: str
) -> RegistrationDocument:
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    document: RegistrationDocument | None = uow.registration_documents.get(document_id)
    if document is None or document.assembly_id != assembly_id:
        raise RegistrationDocumentNotFoundError(f"Document {document_id} not found for this registration page")
    if document.label != label:
        uow.record(
            activity_events.RegistrationDocumentRelabelled(
                assembly_id, document_id=document.id, label=label, old_label=document.label
            )
        )
        document.label = label
    return document.create_detached_copy()


def list_document_snippets(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    url_for_document: Callable[[RegistrationDocument], str],
) -> list[tuple[RegistrationDocument, str]]:
    documents = list_registration_documents(uow, user_id, assembly_id)
    return [
        (document, generate_document_html(url_for_document(document), _snippet_text(document)))
        for document in documents
    ]


def _snippet_text(document: RegistrationDocument) -> str:
    return f"{document.label} (PDF, {human_size(document.byte_size)})"


def get_registration_document_for_serving(
    uow: AbstractUnitOfWork, url_slug: str, document_name: str
) -> RegistrationDocument | None:
    sha256 = document_name.rsplit(".", 1)[0]
    page = uow.registration_pages.get_by_url_slug(url_slug)
    if page is None or not page.is_publicly_loadable():
        return None
    document = uow.registration_documents.get_by_assembly_and_sha(page.assembly_id, sha256)
    return document.create_detached_copy() if document else None
