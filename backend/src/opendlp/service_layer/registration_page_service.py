"""ABOUTME: Service layer for registration page management and public lookup
ABOUTME: Create/edit/publish the page in the backoffice, and resolve it for the public route"""

import random
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any

from opendlp.config import (
    get_registration_form_html_max_bytes,
    get_registration_intro_html_max_bytes,
    get_registration_thank_you_html_max_bytes,
)
from opendlp.domain.activity_events import (
    AutoReplyTemplateChanged,
    AutoReplyTurnedOff,
    AutoReplyTurnedOn,
    FormGenerationTurnedOff,
    FormGenerationTurnedOn,
    MultiplePagesAllowed,
    MultiplePagesDisallowed,
    PageStatusCause,
    RegistrationPageClosed,
    RegistrationPageCreated,
    RegistrationPageDeleted,
    RegistrationPageDuplicated,
    RegistrationPageEdited,
    RegistrationPagePublished,
    RegistrationPageReopened,
    RegistrationPageUnpublished,
)
from opendlp.domain.activity_log import changed_values, length_change, value_change
from opendlp.domain.assembly import Assembly
from opendlp.domain.email_template import EmailTemplate
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_page import (
    STARTER_THANK_YOU_HTML,
    HtmlSource,
    RegistrationPage,
    RegistrationPageHtml,
    RegistrationPageSource,
    RegistrationPageStatus,
    RenderContext,
    ThankYouContext,
    find_thank_you_problems,
    form_has_questions,
    generate_form_html,
    generate_initial_intro_html,
)
from opendlp.domain.registration_page import generate_starter_form_html as _build_starter_html
from opendlp.domain.users import User
from opendlp.domain.value_objects import ContentStyle
from opendlp.translations import gettext as _

from .exceptions import (
    AssemblyNotFoundError,
    RegistrationPageNotFoundError,
    SlugError,
    UserNotFoundError,
)
from .permissions import (
    check_project_permission,
    has_project_permission,
    load_user_and_assembly,
    require_project_permission_for,
)
from .registration_form_sync import regenerate_form
from .unit_of_work import AbstractUnitOfWork

# Activity entries are stored in English, like "Updated intro HTML".
_CONTENT_STYLE_CHANGES = {
    ContentStyle.GOVUK: "Changed the intro style to GOV.UK",
    ContentStyle.PLAIN: "Changed the intro style to plain",
}


def page_for_assembly(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> RegistrationPage | None:
    """The assembly's oldest registration page, or None when it has none.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    pages = uow.registration_pages.list_by_assembly_id(assembly_id)
    return pages[0] if pages else None


def _load_html_source(uow: AbstractUnitOfWork, page: RegistrationPage) -> RegistrationPageHtml:
    source = uow.registration_page_html_sources.get_by_page_id(page.id)
    if source is None:
        raise RegistrationPageNotFoundError(f"Registration page {page.id} has no HTML source")
    return source


def _check_size(html: str, max_bytes: int, label: str) -> None:
    """``label`` is a translated fragment - the call sites wrap it in ``_()``."""
    size = len(html.encode("utf-8"))
    if size > max_bytes:
        raise ValueError(
            _(
                "The %(label)s must be at most %(max_bytes)s bytes; got %(size)s",
                label=label,
                max_bytes=max_bytes,
                size=size,
            )
        )


# --- Slug generation utilities ---


def _slugify(text: str) -> str:
    """Convert text to a URL-safe slug: lowercase, hyphens, no special chars."""
    # Lowercase and replace spaces/underscores with hyphens
    text = text.lower().strip()
    text = re.sub(r"[\s_]+", "-", text)
    # Remove apostrophes and similar characters completely
    text = re.sub(r"['`]", "", text)
    # Remove any character that isn't alphanumeric or hyphen
    text = re.sub(r"[^a-z0-9-]", "", text)
    # Collapse multiple hyphens
    text = re.sub(r"-+", "-", text)
    # Strip leading/trailing hyphens
    return text.strip("-")


def generate_url_slug_from_name(name: str, max_length: int = 25) -> str:
    """Generate a URL slug from assembly name.

    Takes first N words that fit within max_length characters.
    Returns empty string if name produces no valid slug chars.
    """
    slug = _slugify(name)
    if not slug:
        return ""

    # Split into words by hyphen
    words = slug.split("-")
    result_words: list[str] = []
    current_length = 0

    for word in words:
        # Account for hyphen separator (except first word)
        separator_len = 1 if result_words else 0
        new_length = current_length + separator_len + len(word)

        if new_length > max_length:
            # If we have no words yet and first word is too long, truncate it
            if not result_words:
                result_words.append(word[:max_length])
            break

        result_words.append(word)
        current_length = new_length

    return "-".join(result_words)


def generate_unique_url_slug(uow: AbstractUnitOfWork, base_slug: str) -> str:
    """Ensure slug is unique, appending -2, -3, etc. if needed.

    If base_slug is empty, generates a random fallback slug.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if not base_slug:
        base_slug = f"assembly-{random.randint(100000, 999999)}"  # noqa: S311

    # Check if base slug is available
    if uow.registration_pages.get_by_url_slug(base_slug) is None:
        return base_slug

    # Try with numeric suffix
    for i in range(2, 100):
        candidate = f"{base_slug}-{i}"
        if uow.registration_pages.get_by_url_slug(candidate) is None:
            return candidate

    # Fallback: append random suffix
    return f"{base_slug}-{random.randint(1000, 9999)}"  # noqa: S311


def generate_short_url_slug() -> str:
    """Generate a random 6-digit numeric string."""
    return str(random.randint(100000, 999999))  # noqa: S311


def generate_unique_short_url_slug(uow: AbstractUnitOfWork, max_attempts: int = 10) -> str:
    """Generate unique 6-digit short slug, retrying on collision.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    for _attempt in range(max_attempts):
        candidate = generate_short_url_slug()
        if uow.registration_pages.get_by_short_url_slug(candidate) is None:
            return candidate

    # Very unlikely to reach here, but handle it
    raise ValueError(_("Failed to generate unique short URL slug after multiple attempts"))


def _load_manageable_page(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    permission: ProjectPermission = ProjectPermission.EDIT_REGISTRATION,
) -> tuple[User, RegistrationPage]:
    """Load a page the user may change, holding `permission` on its assembly.

    A permission the assembly withholds while archived is refused with
    ProjectArchived (see check_project_permission()).

    A user who cannot even view the assembly gets the same
    RegistrationPageNotFoundError as an unknown id, so page ids cannot be probed
    to discover which assemblies exist. A user who can view the assembly already
    knows it exists, so they get the more useful InsufficientPermissions.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    page = uow.registration_pages.get(page_id)
    if page is None:
        raise RegistrationPageNotFoundError(f"Registration page {page_id} not found")
    assembly = uow.assemblies.get(page.assembly_id)
    if assembly is None or not has_project_permission(user, assembly, ProjectPermission.VIEW_PROJECT):
        raise RegistrationPageNotFoundError(f"Registration page {page_id} not found")
    check_project_permission(user, assembly, permission)
    return user, page


def _load_viewable_page(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID
) -> tuple[User, RegistrationPage]:
    """Load a page the user may view, or raise as though it did not exist.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    if not user:
        raise UserNotFoundError(f"User {user_id} not found")
    page = uow.registration_pages.get(page_id)
    if page is None:
        raise RegistrationPageNotFoundError(f"Registration page {page_id} not found")
    assembly = uow.assemblies.get(page.assembly_id)
    if assembly is None or not has_project_permission(user, assembly, ProjectPermission.VIEW_PROJECT):
        raise RegistrationPageNotFoundError(f"Registration page {page_id} not found")
    return user, page


def _validated_name(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, name: str) -> str:
    """Names label pages in the backoffice, so they must be present and distinct.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    cleaned = name.strip()
    if not cleaned:
        raise ValueError(_("The registration page name is required"))
    for existing in uow.registration_pages.list_by_assembly_id(assembly_id):
        if existing.name == cleaned:
            raise ValueError(_("This project already has a registration page named '%(name)s'", name=cleaned))
    return cleaned


def _refuse_unless_another_page_is_allowed(uow: AbstractUnitOfWork, assembly: Assembly) -> None:
    """Refuse a second registration page unless the project allows more than one.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    has_page = bool(uow.registration_pages.list_by_assembly_id(assembly.id))
    if has_page and not assembly.allow_multiple_registration_pages:
        raise ValueError(
            _(
                "This project already has a registration page. "
                "Allow more than one registration page on the Registration tab to create another."
            )
        )


def set_allow_multiple_registration_pages(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, allow: bool
) -> Assembly:
    """Say whether the project may have more than one registration page.

    It cannot be turned off while the project has more than one page: the
    extra pages would be left in a state the setting says cannot exist.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    if not allow and len(uow.registration_pages.list_by_assembly_id(assembly_id)) > 1:
        raise ValueError(
            _("This project has more than one registration page. Delete the extra pages before turning this off.")
        )
    if assembly.allow_multiple_registration_pages != allow:
        assembly.allow_multiple_registration_pages = allow
        uow.record(MultiplePagesAllowed(assembly_id) if allow else MultiplePagesDisallowed(assembly_id))
    return assembly.create_detached_copy()


def _starting_html_source(uow: AbstractUnitOfWork, assembly: Assembly, page: RegistrationPage) -> RegistrationPageHtml:
    """A new page's HTML: the starter intro, and a form generated from the questions that follows them."""
    source = RegistrationPageHtml(
        registration_page_id=page.id,
        intro_html=generate_initial_intro_html(assembly.title, assembly.question),
        auto_generate_form=True,
    )
    regenerate_form(uow, assembly.id, source)
    return source


def create_registration_page(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    *,
    name: str,
    language: str = "",
    source_type: RegistrationPageSource = RegistrationPageSource.HTML,
) -> RegistrationPage:
    """Create a registration page and its HTML source for an assembly.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    _refuse_unless_another_page_is_allowed(uow, assembly)

    page = RegistrationPage(
        assembly_id=assembly_id,
        source_type=source_type,
        name=_validated_name(uow, assembly_id, name),
        language=language,
    )
    page.record_create(user.id)
    uow.registration_pages.add(page)
    uow.registration_page_html_sources.add(_starting_html_source(uow, assembly, page))
    uow.record(RegistrationPageCreated(assembly_id, page_id=page.id, page_name=page.name))
    return page.create_detached_copy()


def generate_page_url_slug(
    uow: AbstractUnitOfWork, assembly_id: uuid.UUID, assembly_title: str, name: str, language: str
) -> str:
    """Build a unique slug from the assembly title plus a suffix identifying the page.

    A language code always earns its place in the URL, and is preferred over the
    page name because _slugify strips non-ASCII - "Cestina" survives, "Čeština"
    becomes "etina". Without a language, an assembly's first page takes the base
    slug bare so a lone page keeps a clean URL; later pages are variants, so
    their name becomes the suffix, which reads far better than the numeric
    fallback. A clash with a different assembly still falls back to the number -
    that assembly's page names mean nothing here.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    base = generate_url_slug_from_name(assembly_title)
    suffix = _slugify(language)
    if not suffix and uow.registration_pages.list_by_assembly_id(assembly_id):
        suffix = _slugify(name)
    if suffix:
        base = f"{base}-{suffix}" if base else suffix
    return generate_unique_url_slug(uow, base)


def create_registration_page_with_slugs(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    *,
    name: str,
    language: str = "",
) -> RegistrationPage:
    """Create a registration page with slugs generated from the assembly and page names.

    The url_slug combines the assembly title with a suffix identifying the page,
    then gains a numeric suffix if that is taken. The short_url_slug is a random
    6-digit number.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    _refuse_unless_another_page_is_allowed(uow, assembly)
    validated_name = _validated_name(uow, assembly_id, name)

    url_slug = generate_page_url_slug(uow, assembly.id, assembly.title, validated_name, language)
    short_url_slug = generate_unique_short_url_slug(uow)

    page = RegistrationPage(
        assembly_id=assembly_id,
        source_type=RegistrationPageSource.HTML,
        url_slug=url_slug,
        short_url_slug=short_url_slug,
        name=validated_name,
        language=language,
    )
    page.record_create(user.id)
    uow.registration_pages.add(page)
    uow.registration_page_html_sources.add(_starting_html_source(uow, assembly, page))
    uow.record(RegistrationPageCreated(assembly_id, page_id=page.id, page_name=page.name))
    return page.create_detached_copy()


def duplicate_registration_page(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    source_page_id: uuid.UUID,
    *,
    name: str,
    language: str = "",
) -> RegistrationPage:
    """Copy a page's content into a fresh TEST page with its own slugs.

    The auto-reply email template is deep-copied rather than shared, so editing
    one variant's auto-reply can never rewrite another's.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, source = _load_manageable_page(uow, user_id, source_page_id)
    assembly = uow.assemblies.get(source.assembly_id)
    if assembly is None:
        raise AssemblyNotFoundError(f"Assembly {source.assembly_id} not found")
    _refuse_unless_another_page_is_allowed(uow, assembly)
    validated_name = _validated_name(uow, source.assembly_id, name)

    page = RegistrationPage(
        assembly_id=source.assembly_id,
        source_type=source.source_type,
        thank_you_html=source.thank_you_html,
        thank_you_use_default=source.thank_you_use_default,
        url_slug=generate_page_url_slug(uow, assembly.id, assembly.title, validated_name, language),
        short_url_slug=generate_unique_short_url_slug(uow),
        name=validated_name,
        language=language,
        auto_reply_email_template_id=_copy_auto_reply_template(uow, source, validated_name),
        auto_reply_enabled=source.auto_reply_enabled,
    )
    page.record_create(user.id)
    page.activity[-1] = replace(page.activity[-1], text=f"Registration page copied from '{source.name}'")
    uow.registration_pages.add(page)
    source_html = _load_html_source(uow, source)
    uow.registration_page_html_sources.add(
        RegistrationPageHtml(
            registration_page_id=page.id,
            form_html=source_html.form_html,
            intro_html=source_html.intro_html,
            content_style=source_html.content_style,
            auto_generate_form=source_html.auto_generate_form,
        )
    )
    uow.record(
        RegistrationPageDuplicated(
            page.assembly_id,
            page_id=page.id,
            page_name=page.name,
            source_page_id=source.id,
            source_page_name=source.name,
        )
    )
    return page.create_detached_copy()


def _copy_auto_reply_template(uow: AbstractUnitOfWork, source: RegistrationPage, page_name: str) -> uuid.UUID | None:
    """Give the copy its own template row, so the two never share mutable content.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if source.auto_reply_email_template_id is None:
        return None
    original = uow.email_templates.get(source.auto_reply_email_template_id)
    if original is None:
        return None
    copy = EmailTemplate(
        assembly_id=original.assembly_id,
        name=f"{original.name} ({page_name})",
        subject=original.subject,
        body_html=original.body_html,
        reply_to_name=original.reply_to_name,
        reply_to_email=original.reply_to_email,
    )
    uow.email_templates.add(copy)
    return copy.id


def _delete_blocker(page: RegistrationPage, registration_count: int) -> str:
    """Why this page may not be deleted, or the empty string when it may.

    A published page keeps its row so the slugs on invites and QR codes still
    resolve; close it instead. A page in TEST can still have collected test
    submissions, which are equally worth keeping the row for.
    """
    if not page.can_be_deleted():
        return _("A registration page that has been published cannot be deleted; close it instead")
    if registration_count:
        return _("This registration page has registrations, so it cannot be deleted")
    return ""


def deletable_registration_page_ids(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> set[uuid.UUID]:
    """The assembly's pages that ``delete_registration_page`` would accept.

    Lets the list view offer delete only where it would succeed. A user who may
    view the assembly but not manage it gets the empty set rather than an error,
    so the list still renders for them - without a destructive action they
    cannot perform.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, assembly = load_user_and_assembly(uow, user_id, assembly_id)
    if not has_project_permission(user, assembly, ProjectPermission.EDIT_REGISTRATION):
        return set()
    counts = uow.respondents.count_by_registration_page(assembly_id)
    return {
        page.id
        for page in uow.registration_pages.list_by_assembly_id(assembly_id)
        if not _delete_blocker(page, counts.get(page.id, 0))
    }


def delete_registration_page(uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID) -> None:
    """Delete a page that was never published and has no registrations.

    The page and its HTML source go for good - there is no archive and no undo.
    See ``_delete_blocker`` for the two cases this refuses.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, page = _load_manageable_page(uow, user_id, page_id)
    blocker = _delete_blocker(page, uow.respondents.count_by_registration_page(page.assembly_id).get(page.id, 0))
    if blocker:
        raise ValueError(blocker)

    source = uow.registration_page_html_sources.get_by_page_id(page.id)
    if source is not None:
        uow.registration_page_html_sources.delete(source)
        # The mapping has no relationship between the two, so SQLAlchemy could
        # delete the page first - and the FK cascade would remove the source
        # under it. Flushing here makes the order explicit.
        uow.flush()
    uow.registration_pages.delete(page)
    uow.record(RegistrationPageDeleted(page.assembly_id, page_id=page.id, page_name=page.name))


def list_registration_pages(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> list[RegistrationPage]:
    """Return every registration page for an assembly, oldest first.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    return [page.create_detached_copy() for page in uow.registration_pages.list_by_assembly_id(assembly_id)]


@dataclass(frozen=True)
class FormGeneration:
    """What the Form step needs to know about whether the page's form is generated from the questions.

    ``has_edits`` is whether the form HTML differs from the form the questions
    would generate now - so whether turning generation on would lose anything.
    ``has_questions`` is whether any question is asked on the registration page.
    """

    auto_generate_form: bool
    has_edits: bool
    has_questions: bool


def form_generation(uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID) -> FormGeneration:
    """Describe how the page's form relates to the questions.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, page = _load_viewable_page(uow, user_id, page_id)
    source = _load_html_source(uow, page)
    fields = uow.respondent_field_definitions.list_by_assembly(page.assembly_id)
    blocks = uow.registration_content_blocks.list_by_assembly(page.assembly_id)
    return FormGeneration(
        auto_generate_form=source.auto_generate_form,
        has_edits=source.form_differs_from_generated(fields, blocks),
        has_questions=form_has_questions(fields),
    )


@dataclass(frozen=True)
class GeneratedFormPages:
    """How a project's registration pages relate to its questions, for the questions list.

    ``pages_total`` counts every registration page of the project,
    ``following`` those whose form is generated from the questions, and
    ``published_following`` those of them that are published.
    """

    pages_total: int
    following: int
    published_following: int


def generated_form_pages(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> GeneratedFormPages:
    """Count the registration pages whose form changes when the questions do.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.VIEW_PROJECT)
    pages = uow.registration_pages.list_by_assembly_id(assembly_id)
    following = [
        page
        for page in pages
        if (source := uow.registration_page_html_sources.get_by_page_id(page.id)) is not None
        and source.auto_generate_form
    ]
    return GeneratedFormPages(
        pages_total=len(pages),
        following=len(following),
        published_following=sum(page.status is RegistrationPageStatus.PUBLISHED for page in following),
    )


def get_registration_page(uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID) -> RegistrationPage:
    """Return one registration page by its id.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, page = _load_viewable_page(uow, user_id, page_id)
    return page.create_detached_copy()


def get_registration_page_by_slug(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID, url_slug: str
) -> RegistrationPage:
    """Return the assembly's registration page with that url_slug.

    Slugs are globally unique, so the assembly check stops a slug from another
    assembly resolving under this assembly's URLs.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    found = uow.registration_pages.get_by_url_slug(url_slug)
    if found is None or found.assembly_id != assembly_id:
        raise RegistrationPageNotFoundError(f"No registration page '{url_slug}' for assembly {assembly_id}")
    _user, page = _load_viewable_page(uow, user_id, found.id)
    return page.create_detached_copy()


def get_registration_page_with_source(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID
) -> tuple[RegistrationPage, HtmlSource]:
    """Return one page and its active HTML source.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, page = _load_viewable_page(uow, user_id, page_id)
    source = _load_html_source(uow, page)
    return page.create_detached_copy(), source.create_detached_copy()


def _record_edited(uow: AbstractUnitOfWork, page: RegistrationPage, changes: Mapping[str, Any]) -> None:
    if changes:
        uow.record(RegistrationPageEdited(page.assembly_id, page_id=page.id, page_name=page.name, changes=changes))


def _describe_slug_change(field: str, before: str, after: str) -> str:
    if after == "":
        return f"Cleared {field} (was '{before}')"
    if before == "":
        return f"Set {field} to '{after}'"
    return f"Changed {field} from '{before}' to '{after}'"


def _raise_if_slug_taken(
    uow: AbstractUnitOfWork,
    page_id: uuid.UUID,
    *,
    url_slug: str | None,
    short_url_slug: str | None,
) -> None:
    if url_slug:
        clash = uow.registration_pages.get_by_url_slug(url_slug)
        if clash and clash.id != page_id:
            raise SlugError(
                field="url_slug",
                reason="taken",
                message=_("The slug '%(slug)s' is already in use by another registration page", slug=url_slug),
            )
    if short_url_slug:
        clash = uow.registration_pages.get_by_short_url_slug(short_url_slug)
        if clash and clash.id != page_id:
            raise SlugError(
                field="short_url_slug",
                reason="taken",
                message=_("The slug '%(slug)s' is already in use by another registration page", slug=short_url_slug),
            )


def update_registration_page(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    *,
    url_slug: str | None = None,
    short_url_slug: str | None = None,
) -> RegistrationPage:
    """Update the page's URL slugs. Raises if a slug is taken or the page has been published.

    Asks EDIT_REGISTRATION_URLS, which an archived project does not withhold,
    and there the URLs may change on a published page too: archiving closes
    every page, and an organiser may then want to give an address up, or move
    it out of the way of one another project has taken in the meantime, before
    unarchiving.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    url_slug = url_slug.strip() if url_slug is not None else None
    short_url_slug = short_url_slug.strip() if short_url_slug is not None else None
    user, page = _load_manageable_page(uow, user_id, page_id, ProjectPermission.EDIT_REGISTRATION_URLS)
    assembly = uow.assemblies.get(page.assembly_id)
    project_archived = assembly is not None and not assembly.is_active()

    _raise_if_slug_taken(uow, page.id, url_slug=url_slug, short_url_slug=short_url_slug)

    # Treat "value matches what's already stored" as a no-op so that callers
    # who resubmit the current slugs alongside other edits don't get an error
    # when slugs are frozen.
    url_slug_changed = url_slug is not None and url_slug != page.url_slug
    short_changed = short_url_slug is not None and short_url_slug != page.short_url_slug
    if url_slug_changed or short_changed:
        before_url = page.url_slug
        before_short = page.short_url_slug
        page.update_slugs(
            url_slug=url_slug if url_slug_changed else None,
            short_url_slug=short_url_slug if short_changed else None,
            project_archived=project_archived,
        )

        changes: list[str] = []
        if url_slug_changed:
            changes.append(_describe_slug_change("url_slug", before_url, page.url_slug))
        if short_changed:
            changes.append(_describe_slug_change("short_url_slug", before_short, page.short_url_slug))
        if changes:
            page.record_edit(user.id, "; ".join(changes))
        _record_edited(
            uow,
            page,
            changed_values(
                {"url_slug": before_url, "short_url_slug": before_short},
                {"url_slug": page.url_slug, "short_url_slug": page.short_url_slug},
            ),
        )

    return page.create_detached_copy()


def rename_registration_page(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    *,
    name: str | None = None,
    language: str | None = None,
) -> RegistrationPage:
    """Update the page's backoffice label and language.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id)
    before = {"name": page.name, "language": page.language}
    changes: list[str] = []
    if name is not None and name.strip() != page.name:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError(_("The registration page name is required"))
        for existing in uow.registration_pages.list_by_assembly_id(page.assembly_id):
            if existing.id != page.id and existing.name == cleaned:
                raise ValueError(_("This project already has a registration page named '%(name)s'", name=cleaned))
        changes.append(f"Renamed from '{page.name}' to '{cleaned}'")
        page.rename(cleaned)
    if language is not None and language.strip() != page.language:
        changes.append(f"Set language to '{language.strip()}'")
        page.set_language(language)
    if changes:
        page.record_edit(user.id, "; ".join(changes))
    _record_edited(uow, page, changed_values(before, {"name": page.name, "language": page.language}))
    return page.create_detached_copy()


def change_auto_reply_template(uow: AbstractUnitOfWork, page: RegistrationPage, template_id: uuid.UUID | None) -> None:
    """Set the email the page sends as its auto-reply, and record it if it is another one.

    No permission check: the caller has already made one.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if page.auto_reply_email_template_id == template_id:
        return
    page.set_auto_reply_template(template_id)
    uow.record(
        AutoReplyTemplateChanged(page.assembly_id, page_id=page.id, page_name=page.name, template_id=template_id)
    )


def set_auto_reply_template(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, template_id: uuid.UUID | None
) -> RegistrationPage:
    """Assign (or clear, with None) the page's auto-reply email template.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, page = _load_manageable_page(uow, user_id, page_id)
    change_auto_reply_template(uow, page, template_id)
    return page.create_detached_copy()


def set_auto_reply_enabled(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, enabled: bool
) -> RegistrationPage:
    """Turn the page's auto-reply on or off, keeping its template either way.

    Records the change in the page's activity; setting the value it already has
    changes nothing.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id)
    if page.auto_reply_enabled != enabled:
        page.set_auto_reply_enabled(enabled)
        page.record_edit(user.id, "Turned the auto-reply on" if enabled else "Turned the auto-reply off")
        turned = AutoReplyTurnedOn if enabled else AutoReplyTurnedOff
        uow.record(turned(page.assembly_id, page_id=page.id, page_name=page.name))
    return page.create_detached_copy()


def update_thank_you_html(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    thank_you_html: str,
    *,
    use_default: bool = False,
) -> RegistrationPage:
    """Update the page's thank-you HTML, and whether the standard page is shown instead.

    Raises ValueError if the HTML exceeds the size limit, or - when the page is to
    show it - has a template syntax error or a variable it does not offer. HTML
    kept behind the standard page is not checked, so an author can always switch
    to a working thank-you page.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id)

    _check_size(thank_you_html, get_registration_thank_you_html_max_bytes(), _("thank-you HTML"))
    problems = [] if use_default else find_thank_you_problems(thank_you_html)
    if problems:
        raise ValueError("; ".join(problems))
    changes: dict[str, Any] = {}
    if page.thank_you_html != thank_you_html:
        changes["thank_you_html"] = length_change(page.thank_you_html, thank_you_html)
        page.update_thank_you_html(thank_you_html)
        page.record_edit(user.id, "Updated thank-you HTML")
    if page.thank_you_use_default != use_default:
        changes["thank_you_use_default"] = value_change(page.thank_you_use_default, use_default)
        page.set_thank_you_use_default(use_default)
        page.record_edit(
            user.id,
            "Switched to the standard thank-you page" if use_default else "Switched to its own thank-you page",
        )
    _record_edited(uow, page, changes)
    return page.create_detached_copy()


def fill_empty_thank_you_html(uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID) -> RegistrationPage:
    """Write the starter thank-you HTML into a page whose thank-you HTML is blank, and show it.

    A page that has HTML is left alone: the button that asks for this only shows
    while the HTML is blank, so HTML here means the request is stale and a fill
    would lose someone's work.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    _user, page = _load_manageable_page(uow, user_id, page_id)
    if page.thank_you_html.strip():
        raise ValueError(_("The thank-you page already has HTML, so it was left as it is"))
    return update_thank_you_html(uow, user_id, page_id, STARTER_THANK_YOU_HTML, use_default=False)


def update_registration_page_html(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, form_html: str
) -> RegistrationPageHtml:
    """Update the page's form HTML. Raises ValueError if it exceeds the size limit,
    or while the form is generated from the questions - the next change to them
    would silently replace whatever was saved.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id)

    _check_size(form_html, get_registration_form_html_max_bytes(), _("form HTML"))
    source = _load_html_source(uow, page)
    if source.auto_generate_form:
        raise ValueError(_("Turn off automatic generation to edit the form HTML"))
    if source.form_html != form_html:
        changes = {"form_html": length_change(source.form_html, form_html)}
        source.update_html(form_html)
        page.record_edit(user.id, "Updated form HTML")
        _record_edited(uow, page, changes)
    return source.create_detached_copy()


def set_auto_generate_form(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, on: bool
) -> RegistrationPageHtml:
    """Turn generating the page's form from the questions on or off.

    Turning it on rebuilds the form at once, discarding any edits made by
    hand. Turning it off leaves the generated HTML in place, as the starting
    point for editing.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id)
    source = _load_html_source(uow, page)
    if source.auto_generate_form == on:
        return source.create_detached_copy()
    source.set_auto_generate_form(on)
    if on:
        regenerate_form(uow, page.assembly_id, source)
        page.record_edit(user.id, "Form now generated from the questions")
    else:
        page.record_edit(user.id, "Form now edited by hand")
    turned = FormGenerationTurnedOn if on else FormGenerationTurnedOff
    uow.record(turned(page.assembly_id, page_id=page.id, page_name=page.name))
    return source.create_detached_copy()


def update_registration_page_intro_html(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    intro_html: str,
    content_style: ContentStyle | None = None,
) -> RegistrationPageHtml:
    """Update the page's intro HTML, and its content style when one is given.

    Raises ValueError if the HTML exceeds the size limit.
    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id)

    _check_size(intro_html, get_registration_intro_html_max_bytes(), _("intro HTML"))
    source = _load_html_source(uow, page)
    changes: dict[str, Any] = {}
    if source.intro_html != intro_html:
        changes["intro_html"] = length_change(source.intro_html, intro_html)
        source.update_intro_html(intro_html)
        page.record_edit(user.id, "Updated intro HTML")
    if content_style is not None and source.content_style != content_style:
        changes["content_style"] = value_change(source.content_style, content_style)
        source.update_content_style(content_style)
        page.record_edit(user.id, _CONTENT_STYLE_CHANGES[content_style])
        if source.auto_generate_form:
            regenerate_form(uow, page.assembly_id, source)
    _record_edited(uow, page, changes)
    return source.create_detached_copy()


def _source_ready_to_go_live(uow: AbstractUnitOfWork, page: RegistrationPage) -> RegistrationPageHtml:
    """The page's HTML source, with a generated form rebuilt from the questions as they now stand.

    So a page never goes live with a generated form that missed a change to
    the questions, whether through two edits racing or a write that did not
    record RegistrationQuestionsChanged.
    """
    source = _load_html_source(uow, page)
    if source.auto_generate_form:
        regenerate_form(uow, page.assembly_id, source)
    return source


def publish_registration_page(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, text: str = ""
) -> RegistrationPage:
    """Publish the page. Raises RegistrationPageNotReady if it is not ready,
    and ProjectArchived while its project is archived.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id, ProjectPermission.PUBLISH_REGISTRATION)
    page.publish(_source_ready_to_go_live(uow, page), author_id=user.id, text=text)
    uow.record(RegistrationPagePublished(page.assembly_id, page_id=page.id, page_name=page.name))
    return page.create_detached_copy()


def unpublish_registration_page(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, text: str = ""
) -> RegistrationPage:
    """Move the page back to draft. Used for 'I made a mistake, want to fix and republish'.

    Refused with ProjectArchived while its project is archived: a page in
    test mode takes test submissions.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id, ProjectPermission.PUBLISH_REGISTRATION)
    page.unpublish(author_id=user.id, text=text)
    uow.record(RegistrationPageUnpublished(page.assembly_id, page_id=page.id, page_name=page.name))
    return page.create_detached_copy()


def close_registration_page(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    text: str = "",
    *,
    from_test: bool = False,
    cause: PageStatusCause = PageStatusCause.THIS_PAGE,
) -> RegistrationPage:
    """Close the page (registration period over). `from_test` also closes a
    test page, as archiving does (see RegistrationPage.close()).

    Allowed on an archived project too, so a page that is somehow still
    taking registrations there can be shut.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id, ProjectPermission.CLOSE_REGISTRATION)
    page.close(author_id=user.id, text=text, from_test=from_test)
    uow.record(RegistrationPageClosed(page.assembly_id, page_id=page.id, page_name=page.name, cause=cause))
    return page.create_detached_copy()


def reopen_registration_page(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, page_id: uuid.UUID, text: str = ""
) -> RegistrationPage:
    """Reopen a closed page. Runs the same readiness check as publish, and is
    refused with ProjectArchived while its project is archived.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, page = _load_manageable_page(uow, user_id, page_id, ProjectPermission.PUBLISH_REGISTRATION)
    page.reopen(_source_ready_to_go_live(uow, page), author_id=user.id, text=text)
    uow.record(
        RegistrationPageReopened(
            page.assembly_id, page_id=page.id, page_name=page.name, to_test=page.status is RegistrationPageStatus.TEST
        )
    )
    return page.create_detached_copy()


class BulkStatusOutcome(Enum):
    """What a bulk status change did to one page.

    MOVED transitioned. SKIPPED was already in the target state, or was not in a
    state the transition applies from. FAILED tried and was refused, carrying the
    readiness problems that explain why.
    """

    MOVED = "MOVED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class BulkStatusResult:
    """One page's outcome from a bulk status change.

    ``page_name`` travels with the result so callers can name the pages that did
    not move without a second lookup.
    """

    page_id: uuid.UUID
    page_name: str
    outcome: BulkStatusOutcome
    problems: list[str] = field(default_factory=list)


_BULK_TEXT = "Changed as part of a bulk status update"


def _bulk_publish_one(uow: AbstractUnitOfWork, page: RegistrationPage, user_id: uuid.UUID) -> BulkStatusResult:
    if page.status is RegistrationPageStatus.PUBLISHED:
        return BulkStatusResult(page.id, page.name, BulkStatusOutcome.SKIPPED)
    source = _source_ready_to_go_live(uow, page)
    problems = page.readiness_problems(source)
    if problems:
        return BulkStatusResult(page.id, page.name, BulkStatusOutcome.FAILED, problems)
    if page.status is RegistrationPageStatus.CLOSED:
        page.reopen(source, author_id=user_id, text=_BULK_TEXT)
        uow.record(
            RegistrationPageReopened(
                page.assembly_id,
                page_id=page.id,
                page_name=page.name,
                to_test=page.status is RegistrationPageStatus.TEST,
                cause=PageStatusCause.ALL_PAGES,
            )
        )
    else:
        page.publish(source, author_id=user_id, text=_BULK_TEXT)
        uow.record(
            RegistrationPagePublished(
                page.assembly_id, page_id=page.id, page_name=page.name, cause=PageStatusCause.ALL_PAGES
            )
        )
    return BulkStatusResult(page.id, page.name, BulkStatusOutcome.MOVED)


def _bulk_unpublish_one(uow: AbstractUnitOfWork, page: RegistrationPage, user_id: uuid.UUID) -> BulkStatusResult:
    if page.status is not RegistrationPageStatus.PUBLISHED:
        return BulkStatusResult(page.id, page.name, BulkStatusOutcome.SKIPPED)
    page.unpublish(author_id=user_id, text=_BULK_TEXT)
    uow.record(
        RegistrationPageUnpublished(
            page.assembly_id, page_id=page.id, page_name=page.name, cause=PageStatusCause.ALL_PAGES
        )
    )
    return BulkStatusResult(page.id, page.name, BulkStatusOutcome.MOVED)


def _bulk_close_one(uow: AbstractUnitOfWork, page: RegistrationPage, user_id: uuid.UUID) -> BulkStatusResult:
    if page.status is not RegistrationPageStatus.PUBLISHED:
        return BulkStatusResult(page.id, page.name, BulkStatusOutcome.SKIPPED)
    page.close(author_id=user_id, text=_BULK_TEXT)
    uow.record(
        RegistrationPageClosed(page.assembly_id, page_id=page.id, page_name=page.name, cause=PageStatusCause.ALL_PAGES)
    )
    return BulkStatusResult(page.id, page.name, BulkStatusOutcome.MOVED)


def _bulk_status_change(
    uow: AbstractUnitOfWork,
    user_id: uuid.UUID,
    assembly_id: uuid.UUID,
    transition: Callable[[AbstractUnitOfWork, RegistrationPage, uuid.UUID], BulkStatusResult],
    permission: ProjectPermission,
) -> list[BulkStatusResult]:
    """Apply a transition to every page of an assembly, best effort.

    Pages that cannot make the transition are reported rather than raised, so one
    unfinished page never stops its siblings moving. Whatever moved is committed.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user, _assembly = require_project_permission_for(uow, user_id, assembly_id, permission)

    return [transition(uow, page, user.id) for page in uow.registration_pages.list_by_assembly_id(assembly_id)]


def publish_all_registration_pages(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> list[BulkStatusResult]:
    """Publish every page of an assembly that is ready to go live.

    Refused as a whole with ProjectArchived while the assembly is archived.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return _bulk_status_change(uow, user_id, assembly_id, _bulk_publish_one, ProjectPermission.PUBLISH_REGISTRATION)


def unpublish_all_registration_pages(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> list[BulkStatusResult]:
    """Return every published page of an assembly to TEST.

    Refused as a whole with ProjectArchived while the assembly is archived.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return _bulk_status_change(uow, user_id, assembly_id, _bulk_unpublish_one, ProjectPermission.PUBLISH_REGISTRATION)


def close_all_registration_pages(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> list[BulkStatusResult]:
    """Close every published page of an assembly. Allowed on an archived one too.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    return _bulk_status_change(uow, user_id, assembly_id, _bulk_close_one, ProjectPermission.CLOSE_REGISTRATION)


def find_registration_page_by_url_slug(uow: AbstractUnitOfWork, url_slug: str) -> RegistrationPage | None:
    """Public lookup for the canonical /register/<url_slug> route. No auth.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    page = uow.registration_pages.get_by_url_slug(url_slug)
    return page.create_detached_copy() if page else None


def find_registration_page_by_short_url_slug(uow: AbstractUnitOfWork, short_url_slug: str) -> RegistrationPage | None:
    """Public lookup for the /r/<short_url_slug> route. No auth.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    page = uow.registration_pages.get_by_short_url_slug(short_url_slug)
    return page.create_detached_copy() if page else None


class RegistrationPageVisibilityState(Enum):
    """Public-route response classification.

    LIVE        — render the form (status PUBLISHED); submissions go to the pool.
    TEST        — render the form with a test-page banner (status TEST);
                  submissions are recorded as test submissions.
    CLOSED      — 302 to /registration-closed.
    NOT_FOUND   — 404 (page absent).
    """

    LIVE = "LIVE"
    TEST = "TEST"
    CLOSED = "CLOSED"
    NOT_FOUND = "NOT_FOUND"


@dataclass(frozen=True)
class RegistrationPageVisibility:
    """The outcome of resolving whether a page should be shown to a public visitor."""

    page: RegistrationPage | None
    state: RegistrationPageVisibilityState

    @property
    def is_visible(self) -> bool:
        return self.state in (RegistrationPageVisibilityState.LIVE, RegistrationPageVisibilityState.TEST)

    @property
    def is_test(self) -> bool:
        return self.state == RegistrationPageVisibilityState.TEST


def resolve_visibility(page: RegistrationPage | None) -> RegistrationPageVisibility:
    """Pure decision: which public-route response does this page deserve?"""
    if page is None:
        return RegistrationPageVisibility(page=None, state=RegistrationPageVisibilityState.NOT_FOUND)
    if not page.url_slug:
        # A page with no canonical slug cannot be rendered at /register/<slug>;
        # treat it as not found regardless of status (a freshly created page is
        # TEST with an empty slug until a manager sets one).
        return RegistrationPageVisibility(page=page, state=RegistrationPageVisibilityState.NOT_FOUND)
    if page.status == RegistrationPageStatus.PUBLISHED:
        return RegistrationPageVisibility(page=page, state=RegistrationPageVisibilityState.LIVE)
    if page.status == RegistrationPageStatus.TEST:
        return RegistrationPageVisibility(page=page, state=RegistrationPageVisibilityState.TEST)
    return RegistrationPageVisibility(page=page, state=RegistrationPageVisibilityState.CLOSED)


def render_registration_form(
    uow: AbstractUnitOfWork,
    page: RegistrationPage,
    csrf_form_element: str,
    form_action: str,
    values: dict[str, str] | None = None,
    errors: dict[str, list[str]] | None = None,
    form_level_errors: list[str] | None = None,
) -> str:
    """Render the public form HTML for a page already resolved as visible.

    Loads the active HTML source and the assembly in a single transaction and
    renders the author HTML against a RenderContext. Keeping the render inside
    the ``with uow:`` block means a failed render (the sandbox raises on bad
    author HTML) still rolls back and closes the session rather than leaking an
    open transaction.

    The request CSP nonce is deliberately absent from the RenderContext: author
    HTML must not be able to reference ``{{ csp_nonce }}`` to whitelist its own
    inline JavaScript past the Content-Security-Policy.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    source = _load_html_source(uow, page)
    assembly = uow.assemblies.get(page.assembly_id)
    ctx = RenderContext(
        csrf_form_element=csrf_form_element,
        form_action=form_action,
        assembly_title=assembly.title if assembly else "",
        assembly_question=assembly.question if assembly else "",
        values=values or {},
        errors=errors or {},
        form_level_errors=form_level_errors or [],
    )
    return source.render(ctx)


def render_thank_you_html(
    uow: AbstractUnitOfWork,
    page: RegistrationPage,
    restart_url: str,
    *,
    use_default: bool | None = None,
    viewer_id: uuid.UUID | None = None,
) -> str:
    """The page's own thank-you HTML, rendered in its intro's style, or "" when the
    standard page should be shown. Raises what the template raises - a page saved
    before its HTML was checked can still be broken.

    `use_default` overrides the page's choice, so an author can look at either page.
    It counts only when `viewer_id` is someone who can view the assembly: own HTML
    kept behind the standard page may be an unfinished draft, and it is not checked
    when saved. Otherwise the page's choice stands.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    assembly = uow.assemblies.get(page.assembly_id)
    viewer = uow.users.get(viewer_id) if viewer_id else None
    if not (viewer and assembly and has_project_permission(viewer, assembly, ProjectPermission.VIEW_PROJECT)):
        use_default = None
    if page.thank_you_use_default if use_default is None else use_default:
        return ""
    if not page.thank_you_html.strip():
        return ""
    source = _load_html_source(uow, page)
    ctx = ThankYouContext(
        assembly_title=assembly.title if assembly else "",
        assembly_question=assembly.question if assembly else "",
        restart_url=restart_url,
    )
    return page.render_thank_you(ctx, source.content_style, use_default=use_default)


def generate_starter_form_html(uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID) -> str:
    """Generate an unstyled starter HTML form from the assembly's respondent field schema.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    fields = uow.respondent_field_definitions.list_by_assembly(assembly_id)
    blocks = uow.registration_content_blocks.list_by_assembly(assembly_id)
    return _build_starter_html(list(fields), blocks)


@dataclass(frozen=True)
class StarterFormHtmlVariants:
    """The starter form HTML, in an unstyled and a GOV.UK-styled flavour."""

    plain: str
    govuk: str


def generate_starter_form_html_variants(
    uow: AbstractUnitOfWork, user_id: uuid.UUID, assembly_id: uuid.UUID
) -> StarterFormHtmlVariants:
    """Generate the unstyled and GOV.UK-styled starter form HTML.

    The form comes from the assembly's respondent field schema and the
    headings and text placed among its questions.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_REGISTRATION)
    fields = list(uow.respondent_field_definitions.list_by_assembly(assembly_id))
    blocks = uow.registration_content_blocks.list_by_assembly(assembly_id)
    return StarterFormHtmlVariants(
        plain=generate_form_html(ContentStyle.PLAIN, fields, blocks),
        govuk=generate_form_html(ContentStyle.GOVUK, fields, blocks),
    )
