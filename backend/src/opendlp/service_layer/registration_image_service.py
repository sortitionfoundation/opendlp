"""ABOUTME: Service layer for registration image upload, listing, deletion and serving
ABOUTME: Validates and stores images, builds <img> snippets, resolves images for the public route"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from opendlp.config import (
    get_max_image_upload_bytes,
    get_max_images_per_assembly,
    get_registration_image_max_edge_px,
)
from opendlp.domain import activity_events
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_image import (
    RegistrationImage,
    generate_image_html,
    sanitise_original_filename,
)
from opendlp.domain.registration_page import RegistrationPage

from .exceptions import (
    ImageQuotaExceeded,
    RegistrationImageNotFoundError,
    RegistrationPageNotFoundError,
)
from .image_processing import process_image
from .permissions import has_project_permission, require_project_permission_for
from .registration_page_service import page_for_assembly
from .unit_of_work import AbstractUnitOfWork


def _load_page(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> RegistrationPage:
    page = page_for_assembly(uow, assembly_id)
    if not page:
        raise RegistrationPageNotFoundError(f"Assembly {assembly_id} does not have a registration page")
    return page


def add_registration_image(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    raw: bytes,
    alt: str = "",
    original_filename: str = "",
) -> RegistrationImage:
    user, _assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)

    processed = process_image(
        raw,
        max_bytes=get_max_image_upload_bytes(),
        max_edge_px=get_registration_image_max_edge_px(),
    )
    # Content-addressed dedup: identical bytes on a page collapse to one row.
    # The original filename is kept; the caller's alt always wins on re-upload.
    existing = uow.registration_images.get_by_assembly_and_sha(assembly_id, processed.sha256)
    if existing is not None:
        if existing.alt != alt:
            existing.alt = alt
            uow.record(activity_events.RegistrationImageAltTextChanged(assembly_id, image_id=existing.id))
            uow.commit()
        return existing.create_detached_copy()

    limit = get_max_images_per_assembly()
    if uow.registration_images.count_by_assembly_id(assembly_id) >= limit:
        raise ImageQuotaExceeded(limit)

    image = RegistrationImage.from_processed(
        assembly_id,
        processed,
        created_by=user.id,
        alt=alt,
        original_filename=sanitise_original_filename(original_filename),
    )
    uow.registration_images.add(image)
    uow.record(activity_events.RegistrationImageAdded(assembly_id, image_id=image.id))
    return image.create_detached_copy()


def list_registration_images(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> list[RegistrationImage]:
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    return [image.create_detached_copy() for image in uow.registration_images.list_by_assembly_id(assembly_id)]


def delete_registration_image(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, image_id: uuid.UUID
) -> None:
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    image = uow.registration_images.get(image_id)
    if image is None or image.assembly_id != assembly_id:
        raise RegistrationImageNotFoundError(f"Image {image_id} not found for this registration page")
    uow.registration_images.delete(image)
    uow.record(activity_events.RegistrationImageDeleted(assembly_id, image_id=image.id))


def set_registration_image_alt(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, image_id: uuid.UUID, alt: str
) -> RegistrationImage:
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    image: RegistrationImage | None = uow.registration_images.get(image_id)
    if image is None or image.assembly_id != assembly_id:
        raise RegistrationImageNotFoundError(f"Image {image_id} not found for this registration page")
    if image.alt != alt:
        image.alt = alt
        uow.record(activity_events.RegistrationImageAltTextChanged(assembly_id, image_id=image.id))
    return image.create_detached_copy()


def list_image_snippets(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    url_for_image: Callable[[RegistrationImage], str],
) -> list[tuple[RegistrationImage, str]]:
    images = list_registration_images(uow, user_id, assembly_id)
    return [(image, generate_image_html(url_for_image(image), alt=image.alt)) for image in images]


def get_registration_image_for_serving(
    uow: AbstractUnitOfWork, url_slug: str, image_name: str
) -> RegistrationImage | None:
    sha256 = image_name.rsplit(".", 1)[0]
    page = uow.registration_pages.get_by_url_slug(url_slug)
    if page is None or not page.is_publicly_loadable():
        return None
    image = uow.registration_images.get_by_assembly_and_sha(page.assembly_id, sha256)
    return image.create_detached_copy() if image else None


@dataclass(frozen=True)
class ServedRegistrationImage:
    """An image to serve, and whether anyone may see it or only a signed-in viewer."""

    image: RegistrationImage
    public: bool


def get_registration_image_for_serving_by_id(
    uow: AbstractUnitOfWork, image_id: uuid.UUID, user_id: uuid.UUID | None
) -> ServedRegistrationImage | None:
    """Resolve an image by its id for the slug-free public URL.

    Public when any of the image's assembly's registration pages loads publicly;
    otherwise only a user who can view the assembly gets it - which is what lets
    the editor and preview show images before a page has a URL. None means 404.
    """
    image = uow.registration_images.get(image_id)
    if image is None:
        return None
    pages = uow.registration_pages.list_by_assembly_id(image.assembly_id)
    if any(page.is_publicly_loadable() for page in pages):
        return ServedRegistrationImage(image=image.create_detached_copy(), public=True)
    if user_id is None:
        return None
    user = uow.users.get(user_id)
    assembly = uow.assemblies.get(image.assembly_id)
    if user is None or assembly is None or not has_project_permission(user, assembly, ProjectPermission.VIEW_PROJECT):
        return None
    return ServedRegistrationImage(image=image.create_detached_copy(), public=False)
