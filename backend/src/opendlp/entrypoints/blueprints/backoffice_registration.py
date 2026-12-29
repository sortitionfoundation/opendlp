"""ABOUTME: Backoffice registration-page editor routes
ABOUTME: View / save / create / skeleton / QR-download / image upload routes for the assembly registration tab"""

import uuid
from typing import Any, cast

import structlog
from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    render_template_string,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue
from flask_login import current_user, login_required
from werkzeug.exceptions import HTTPException

from opendlp import bootstrap
from opendlp.config import get_max_image_upload_mb, get_max_pdf_upload_mb
from opendlp.domain.email_context import sample_respondent_context
from opendlp.domain.permissions import ProjectPermission
from opendlp.domain.registration_document import (
    PDF_FILE_EXTENSION,
    DocumentValidationError,
    RegistrationDocument,
    generate_document_html,
)
from opendlp.domain.registration_image import (
    ALLOWED_INPUT_FORMATS,
    IMAGE_FILE_EXTENSION,
    ImageValidationError,
    RegistrationImage,
    generate_image_html,
)
from opendlp.domain.registration_page import (
    RegistrationPage,
    RegistrationPageHtml,
    RegistrationPageNotReady,
    RegistrationPageStatus,
)
from opendlp.domain.uploads import human_size
from opendlp.domain.validators import validate_email_field
from opendlp.domain.value_objects import ContentStyle
from opendlp.entrypoints.blueprints.registration import (
    registration_url,
    registration_url_prefix,
    short_url,
    short_url_prefix,
)
from opendlp.entrypoints.extensions import get_locale
from opendlp.entrypoints.htmx import htmx_redirect, is_htmx, render_flashes_oob
from opendlp.entrypoints.registration_hub import (
    editor_url,
    load_registration_page_rows,
    registration_counts_by_page,
    registration_hub_context,
    registration_page_rows,
)
from opendlp.entrypoints.scroll_utils import redirect_preserving_scroll
from opendlp.service_layer.assembly_service import get_assembly_nav_context
from opendlp.service_layer.email_send_service import (
    TestAutoReplySend,
    deliver_test_auto_reply,
    prepare_test_auto_reply,
)
from opendlp.service_layer.email_template_service import (
    assign_auto_reply_template,
    auto_reply_readiness_problems,
    create_email_template,
    get_email_template,
    list_email_templates,
    update_email_template,
)
from opendlp.service_layer.exceptions import (
    DocumentQuotaExceeded,
    EmailTemplateInvalid,
    EmailTemplateNotFoundError,
    EmailTemplateRenderError,
    ImageQuotaExceeded,
    InsufficientPermissions,
    NotFoundError,
    ProjectArchived,
    RegistrationDocumentNotFoundError,
    RegistrationImageNotFoundError,
    RegistrationPageNotFoundError,
)
from opendlp.service_layer.permissions import project_permissions_for
from opendlp.service_layer.qr_codes import generate_qr_code_base64, generate_qr_code_png
from opendlp.service_layer.registration_document_service import (
    add_registration_document,
    delete_registration_document,
    list_registration_documents,
    set_registration_document_label,
)
from opendlp.service_layer.registration_image_service import (
    add_registration_image,
    delete_registration_image,
    list_registration_images,
    set_registration_image_alt,
)
from opendlp.service_layer.registration_page_service import (
    close_registration_page,
    create_registration_page_with_slugs,
    deletable_registration_page_ids,
    delete_registration_page,
    fill_empty_thank_you_html,
    form_generation,
    generate_starter_form_html_variants,
    get_registration_page_by_slug,
    get_registration_page_with_source,
    list_registration_pages,
    publish_registration_page,
    rename_registration_page,
    render_registration_form,
    reopen_registration_page,
    set_allow_multiple_registration_pages,
    set_auto_generate_form,
    set_auto_reply_enabled,
    unpublish_registration_page,
    update_registration_page,
    update_registration_page_html,
    update_registration_page_intro_html,
    update_thank_you_html,
)
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import gettext as _

backoffice_registration_bp = Blueprint("backoffice_registration", __name__)

logger = structlog.get_logger(__name__)


def _first_page(uow: AbstractUnitOfWork, assembly_id: uuid.UUID) -> RegistrationPage | None:
    """The assembly's oldest page — only for serialising assembly-scoped asset URLs."""
    pages = list_registration_pages(uow, current_user.id, assembly_id)
    return pages[0] if pages else None


def _page_by_slug(uow: AbstractUnitOfWork, assembly_id: uuid.UUID, url_slug: str) -> RegistrationPage:
    """The page the slug-addressed routes act on. Raises RegistrationPageNotFoundError."""
    return get_registration_page_by_slug(uow, current_user.id, assembly_id, url_slug)


def _list_url(assembly_id: uuid.UUID) -> str:
    return url_for("backoffice_registration.view_assembly_registration", assembly_id=assembly_id)


# The pages list alone, for an htmx request that redraws only the list. The
# flash message is appended after it, out of band, by render_flashes_oob.
_PAGE_LIST_RESPONSE = (
    '{% from "backoffice/components/registration_page_list.html" import registration_page_list %}'
    "{{ registration_page_list(assembly, page_rows) }}"
)


def _image_to_dict(image: RegistrationImage) -> dict[str, Any]:
    """Serialise an image for the Assets panel.

    ``public_url`` is the slug-free ``/register-assets/images/<id>.png`` route, so
    it exists before the page has a URL and survives a change of URL.
    """
    file_name = f"{image.sha256}.{IMAGE_FILE_EXTENSION}"
    public_url = url_for("registration.serve_registration_image_by_id", image_id=image.id)
    if image.alt and image.alt.strip():
        display_name = image.alt.strip()
    elif image.original_filename:
        display_name = image.original_filename
    else:
        display_name = f"{image.sha256[:8]}.{IMAGE_FILE_EXTENSION}"
    return {
        "id": str(image.id),
        "alt": image.alt,
        "original_filename": image.original_filename,
        "file_name": file_name,
        "display_name": display_name,
        "public_url": public_url,
        "img_snippet": generate_image_html(public_url, alt=image.alt),
        "width": image.width,
        "height": image.height,
        "byte_size": image.byte_size,
        # Pre-computed accessible labels — built server-side with %(name)s placeholders
        # so translators can reorder the parts. Concatenating in the template
        # (e.g. "Delete " + display_name) hard-codes English word order.
        "aria_label_details": _("Details for %(name)s", name=display_name),
        "aria_label_insert": _("Insert %(name)s into the editor", name=display_name),
        "aria_label_copy_snippet": _("Copy <img> snippet for %(name)s", name=display_name),
        "aria_label_delete": _("Delete %(name)s", name=display_name),
    }


def _document_to_dict(document: RegistrationDocument, url_slug: str) -> dict[str, Any]:
    """Serialise a PDF document for the Assets panel.

    ``public_url`` is the public ``/register/<slug>/documents/<sha>.pdf`` route. If the
    page has no slug yet (newly created), we return a placeholder so the front-end
    can still render the row.
    """
    file_name = f"{document.sha256}.{PDF_FILE_EXTENSION}"
    public_url = (
        url_for("registration.serve_registration_document", url_slug=url_slug, document_name=file_name)
        if url_slug
        else ""
    )
    if document.label and document.label.strip():
        display_name = document.label.strip()
    elif document.original_filename:
        display_name = document.original_filename
    else:
        display_name = f"{document.sha256[:8]}.{PDF_FILE_EXTENSION}"
    snippet_text = f"{display_name} (PDF, {human_size(document.byte_size)})"
    return {
        "id": str(document.id),
        "label": document.label,
        "original_filename": document.original_filename,
        "file_name": file_name,
        "display_name": display_name,
        "public_url": public_url,
        "a_snippet": generate_document_html(public_url, snippet_text) if public_url else "",
        "byte_size": document.byte_size,
        "aria_label_details": _("Details for %(name)s", name=display_name),
        "aria_label_copy_snippet": _("Copy download link snippet for %(name)s", name=display_name),
        "aria_label_delete": _("Delete %(name)s", name=display_name),
    }


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration")
@login_required
def view_assembly_registration(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """List the assembly's registration pages with per-page status and actions."""
    try:
        # One UnitOfWork per request: nav context and page data come from the
        # same snapshot rather than two sequential read-only transactions.
        uow = bootstrap.get_flask_uow()
        with uow:
            nav = get_assembly_nav_context(uow, current_user.id, assembly_id)
            project_perms = project_permissions_for(current_user, nav.assembly)
            hub_context = registration_hub_context(uow, assembly_id, nav.data_source, nav.gsheet, project_perms)

        return render_template(
            "backoffice/assembly_registration_list.html",
            assembly=nav.assembly,
            data_source=nav.data_source,
            gsheet=nav.gsheet,
            targets_enabled=nav.targets_enabled,
            respondents_enabled=nav.respondents_enabled,
            selection_enabled=nav.selection_enabled,
            project_perms=project_perms,
            **hub_context,
        ), 200
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to view this project"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError as e:
        logger.warning(
            "Assembly not found for user", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "View assembly registration error", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("An error occurred while loading registration settings"), "error")
        return redirect(url_for("backoffice.dashboard"))


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/<url_slug>")
@login_required
def view_registration_page(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Backoffice registration form configuration page for one registration page."""
    try:
        # One UnitOfWork per request: nav context, page data and the auto-reply
        # context all come from the same snapshot rather than a run of
        # sequential read-only transactions.
        uow = bootstrap.get_flask_uow()
        with uow:
            nav = get_assembly_nav_context(uow, current_user.id, assembly_id)

            # Get registration page and HTML source from service layer
            page = _page_by_slug(uow, assembly_id, url_slug)
            registration_page, html_source = get_registration_page_with_source(uow, current_user.id, page.id)
            html = cast("RegistrationPageHtml", html_source)
            html_content = html.form_html
            intro_content = html.intro_html
            content_style = html.content_style
            thank_you_html = registration_page.thank_you_html
            thank_you_use_default = registration_page.thank_you_use_default
            registration_status = registration_page.status.value  # "TEST", "PUBLISHED", or "CLOSED"

            # Build registration URLs and a QR code for the short URL, when configured
            registration_page_url = registration_url(registration_page.url_slug)
            registration_short_url = None
            qr_code_data_url = None
            if registration_page.short_url_slug:
                registration_short_url = short_url(registration_page.short_url_slug)
                qr_code_data_url = generate_qr_code_base64(registration_short_url)

            # Load registration images and PDF documents for the Assets panel.
            # Assets are assembly-scoped and shared by every page of the assembly.
            stored_images = list_registration_images(uow, current_user.id, assembly_id)
            images = [_image_to_dict(image) for image in stored_images]
            stored_documents = list_registration_documents(uow, current_user.id, assembly_id)
            documents = [_document_to_dict(document, registration_page.url_slug) for document in stored_documents]

            # Auto-reply email data — the template (if assigned) plus readiness problems.
            email_template, email_readiness_problems = _load_auto_reply_context(uow, registration_page, assembly_id)
            # The made-up respondent a test send is filled in with. Blank when the form asks for no name.
            sample_respondent = sample_respondent_context(
                uow.respondent_field_definitions.list_by_assembly(assembly_id)
            )

            # The test-send card is a manage-only action; the page itself renders for
            # anyone who can view, so gate the card on EDIT_REGISTRATION.
            project_perms = project_permissions_for(current_user, nav.assembly)

            # The editor renders as a modal over the pages list, so the list rows are
            # needed here too — they form the (inert) backdrop behind the dialog.
            all_pages = list_registration_pages(uow, current_user.id, assembly_id)
            deletable_ids = deletable_registration_page_ids(uow, current_user.id, assembly_id)
            counts_by_page = registration_counts_by_page(uow, assembly_id, project_perms)

            # The authored HTML doesn't follow the questions automatically, so warn
            # when they, or the headings and text among them, changed after this
            # HTML was last saved - a removal included, which leaves no row behind.
            questions_updated_at = nav.assembly.questions_updated_at if nav.assembly else None
            fields_changed_after_save = questions_updated_at is not None and questions_updated_at > html.form_updated_at
            generation = form_generation(uow, current_user.id, page.id)
        page_rows = registration_page_rows(all_pages, assembly_id, deletable_ids, counts_by_page, project_perms)

        # Sub-section within the Registration tab (stepper). Default to step 1, the name and URLs.
        active_section = request.args.get("section", "page")
        if active_section not in _SECTIONS:
            active_section = "page"

        # The HTML editor is read-only by default; ?edit=1 unlocks it. CLOSED pages
        # have no save path so we always keep them read-only regardless of the param -
        # except for their URLs while the project is archived, the one change an
        # archived project allows (see update_registration_page).
        urls_only = nav.assembly is not None and not nav.assembly.is_active()
        edit_mode = request.args.get("edit") == "1" and (
            (registration_status != "CLOSED" and not urls_only)
            or (urls_only and active_section == "page" and ProjectPermission.EDIT_REGISTRATION_URLS in project_perms)
        )

        return render_template(
            "backoffice/assembly_registration.html",
            assembly=nav.assembly,
            data_source=nav.data_source,
            gsheet=nav.gsheet,
            targets_enabled=nav.targets_enabled,
            respondents_enabled=nav.respondents_enabled,
            selection_enabled=nav.selection_enabled,
            registration_page=registration_page,
            registration_url=registration_page_url,
            short_url=registration_short_url,
            qr_code_data_url=qr_code_data_url,
            registration_status=registration_status,
            html_content=html_content,
            intro_content=intro_content,
            content_style=content_style,
            thank_you_html=thank_you_html,
            thank_you_use_default=thank_you_use_default,
            has_registration_page=True,
            images=images,
            documents=documents,
            max_image_upload_mb=get_max_image_upload_mb(),
            max_pdf_upload_mb=get_max_pdf_upload_mb(),
            image_width_min=IMAGE_WIDTH_MIN,
            image_width_max=IMAGE_WIDTH_MAX,
            allowed_image_formats=sorted(ALLOWED_INPUT_FORMATS),
            edit_mode=edit_mode,
            urls_only=urls_only,
            active_section=active_section,
            email_template=email_template,
            email_readiness_problems=email_readiness_problems,
            sample_respondent_name=sample_respondent.full_name,
            project_perms=project_perms,
            registration_url_prefix=registration_url_prefix(),
            short_url_prefix=short_url_prefix(),
            page_rows=page_rows,
            page_takeover=True,
            fields_changed_after_save=fields_changed_after_save,
            auto_generate_form=generation.auto_generate_form,
            form_has_edits=generation.has_edits,
            form_has_questions=generation.has_questions,
        ), 200
    except RegistrationPageNotFoundError:
        # An edited or removed slug: land the user on the list to pick a page.
        flash(_("That registration page could not be found"), "warning")
        return redirect(_list_url(assembly_id))
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to view this project"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError as e:
        logger.warning(
            "Assembly not found for user", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "View registration page error",
            assembly_id=str(assembly_id),
            url_slug=url_slug,
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while loading registration settings"), "error")
        return redirect(url_for("backoffice.dashboard"))


def _handle_registration_action(
    uow: AbstractUnitOfWork, action: str, user_id: uuid.UUID, page: RegistrationPage
) -> str:
    """Handle publish/unpublish/close/reopen/save action for registration page. Returns flash message.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if action == "publish":
        if page.status == RegistrationPageStatus.TEST:
            publish_registration_page(uow, user_id, page.id)
            return _("Registration page published successfully")
        return _("Registration page HTML updated successfully")
    if action == "unpublish":
        unpublish_registration_page(uow, user_id, page.id)
        return _("Registration page unpublished")
    if action == "close":
        close_registration_page(uow, user_id, page.id)
        return _("Registration page closed")
    if action == "reopen":
        reopen_registration_page(uow, user_id, page.id)
        return _("Registration page reopened")
    if page.status == RegistrationPageStatus.PUBLISHED:
        return _("Registration page saved and republished")
    return _("Registration page saved")


# The widths, in pixels, an image in the visual editor can be given - by the Image
# size dialog or by dragging its corner. Passed to the page so the dialog, the
# editor and the message stating the limits all read them from here.
IMAGE_WIDTH_MIN = 20
IMAGE_WIDTH_MAX = 2000

_SECTIONS = ("page", "intro", "form", "thank-you", "email", "preview")
_SAVE_ACTIONS = frozenset({"save", "save_and_next"})
_LIFECYCLE_ACTIONS = frozenset({"publish", "unpublish", "close", "reopen"})


def _save_origin() -> str:
    """Which editor step a save was posted from, named by its hidden ``step`` field.

    A post without a known step, such as a lifecycle post, is treated as the
    form step, which only matters for the error redirect."""
    step = request.form.get("step", "")
    return step if step in _SECTIONS else "form"


def _post_action_section(action: str, origin: str) -> str:
    """Where to land after a successful action that stays in the editor:
    save_and_next advances to the next step (page → intro → form → thank-you → email),
    unpublish/reopen return to the preview step (where their buttons live), and
    plain save returns to the step it came from, as does save_and_next from the
    last step, which has nowhere to advance to. Publish and close never reach
    this — they leave the editor entirely."""
    if action == "save_and_next" and origin != _SECTIONS[-1]:
        return _SECTIONS[_SECTIONS.index(origin) + 1]
    if action in _LIFECYCLE_ACTIONS:
        return "preview"
    return origin


def _posted_content_style() -> ContentStyle | None:
    """The intro step's content style radio, or None to leave the style as it is."""
    try:
        return ContentStyle(request.form.get("content_style", ""))
    except ValueError:
        return None


def _apply_posted_html(uow: AbstractUnitOfWork, page: RegistrationPage) -> None:
    """Persist whichever HTML the post carries: the intro step's, the form step's or
    the thank-you step's.

    Only save-family actions carry HTML content. Publish/close/etc post from
    buttons that don't render the editor, so guard against blanking the HTML.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    if "intro_content" in request.form:
        update_registration_page_intro_html(
            uow, current_user.id, page.id, request.form["intro_content"], content_style=_posted_content_style()
        )
    if "html_content" in request.form:
        update_registration_page_html(uow, current_user.id, page.id, request.form["html_content"])
    if request.form.get("fill_thank_you"):
        fill_empty_thank_you_html(uow, current_user.id, page.id)
    elif "thank_you_page" in request.form:
        update_thank_you_html(
            uow,
            current_user.id,
            page.id,
            request.form.get("thank_you_html", page.thank_you_html),
            use_default=request.form["thank_you_page"] == "standard",
        )


def _apply_page_settings(uow: AbstractUnitOfWork, page: RegistrationPage) -> RegistrationPage:
    """Persist the name and slug edits posted alongside the HTML.

    Lifecycle posts don't carry these fields, so absent fields mean "leave
    alone". Returns the freshest copy of the page — the slug may have changed,
    and the caller's redirect must use the new one.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    page_name = request.form.get("page_name")
    if page_name is not None and page_name.strip() != page.name:
        page = rename_registration_page(uow, current_user.id, page.id, name=page_name)
    url_slug = request.form.get("url_slug")
    short_url_slug = request.form.get("short_url_slug")
    if url_slug is not None or short_url_slug is not None:
        page = update_registration_page(
            uow,
            current_user.id,
            page.id,
            url_slug=url_slug,
            short_url_slug=short_url_slug,
        )
    return page


def _post_save_redirect(assembly_id: uuid.UUID, url_slug: str, action: str, origin: str) -> str:
    """Where a successful save lands. The editor is a modal over the pages list,
    so the actions that finish the flow — publish and close — dismiss it by
    landing on the list. Unpublish stays in the editor (the user unpublished in
    order to edit), as do the save actions. ``return_to=list`` (posted by the
    list's row menu, and by the editor's "Save and close") also lands on the list.
    save_and_next lands on the next step still in edit mode, since edit mode
    carries on from step to step."""
    if action in ("publish", "close") or request.form.get("return_to") == "list":
        return _list_url(assembly_id)
    section = _post_action_section(action, origin)
    if action == "save_and_next" and section != origin:
        return editor_url(assembly_id, url_slug, section=section, edit="1")
    return editor_url(assembly_id, url_slug, section=section)


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/<url_slug>/save", methods=["POST"])
@login_required
def save_assembly_registration(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Save the registration HTML and/or trigger a lifecycle transition.

    Actions:
      - save            → update the name and URLs, the intro, the form HTML or
                          the thank-you page;
                          land back in read-only on the step it was posted from.
      - save_and_next   → as save, then advance to the next step, still in edit mode (page → intro
                          → form → thank-you page → auto-reply email).
      - publish         → transition TEST → PUBLISHED. No HTML update. Lands on
                          the pages list — the editor modal is done.
      - unpublish       → transition PUBLISHED → TEST (back to test mode); stays
                          in the editor on the preview step.
      - close           → transition PUBLISHED → CLOSED; lands on the pages list.
      - reopen          → transition CLOSED → PUBLISHED, offered on the preview
                          step; stays in the editor on the preview step.

    A ``return_to=list`` form field sends the user back to the page list after a
    successful lifecycle action — the list's row menu posts it.
    """
    action = request.form.get("action", "save")
    origin = _save_origin()
    # On failure of a save action, land back in edit mode of the step it came
    # from so the user can fix and retry. Lifecycle actions come from the
    # read-only preview step, so failure just lands them back on the preview step.
    error_kwargs: dict[str, Any] = {"section": origin}
    if action in _SAVE_ACTIONS:
        error_kwargs["edit"] = "1"
    elif action in _LIFECYCLE_ACTIONS:
        error_kwargs["section"] = "preview"
    error_redirect_url = editor_url(assembly_id, url_slug, **error_kwargs)
    try:
        # Verify user has permission to access this assembly (side effect: raises if unauthorized)
        nav_uow = bootstrap.get_flask_uow()
        with nav_uow:
            get_assembly_nav_context(nav_uow, current_user.id, assembly_id)

        uow = bootstrap.get_flask_uow()
        with uow:
            page = _page_by_slug(uow, assembly_id, url_slug)

            _apply_posted_html(uow, page)
            page = _apply_page_settings(uow, page)

            flash_message = _handle_registration_action(uow, action, current_user.id, page)

        flash(flash_message, "success")
        return redirect_preserving_scroll(_post_save_redirect(assembly_id, page.url_slug, action, origin))
    except RegistrationPageNotReady as e:
        # Show specific validation errors for publishing
        error_message = "; ".join(e.problems)
        logger.warning(
            "Registration page not ready for assembly", assembly_id=str(assembly_id), error_message=error_message
        )
        flash(error_message, "error")
        return redirect_preserving_scroll(error_redirect_url)
    except ProjectArchived as e:
        logger.info("Refused to change a registration page in an archived project", assembly_id=str(assembly_id))
        flash(e.user_msg(), "error")
        return redirect_preserving_scroll(error_redirect_url)
    except RegistrationPageNotFoundError:
        flash(_("That registration page could not be found"), "warning")
        return redirect(_list_url(assembly_id))
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(e.user_msg(), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError as e:
        logger.warning(
            "Assembly not found for user", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except ValueError as e:
        logger.warning("Validation error for assembly", assembly_id=str(assembly_id), error=str(e))
        flash(str(e), "error")
        return redirect_preserving_scroll(error_redirect_url)
    except Exception as e:
        logger.exception(
            "Save assembly registration error", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("An error occurred while saving registration settings"), "error")
        return redirect_preserving_scroll(error_redirect_url)


def _load_auto_reply_context(
    uow: AbstractUnitOfWork, registration_page: Any, assembly_id: uuid.UUID
) -> tuple[Any, list[dict[str, str]]]:
    """Load the auto-reply template and readiness problems for the view route.

    Prefers the template currently assigned to the page. When nothing is assigned
    (a legacy state from before new pages had a template assigned) falls back to the
    first template stored for the assembly, so the editor still shows the
    pre-created copy for the manager to work on.

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    email_template = None
    email_readiness_problems: list[dict[str, str]] = []
    if registration_page is None:
        return email_template, email_readiness_problems

    template_id = registration_page.auto_reply_email_template_id
    if template_id is not None:
        try:
            email_template = get_email_template(uow, current_user.id, template_id)
        except EmailTemplateNotFoundError:
            logger.debug(
                "auto_reply_template_load_failed",
                assembly_id=str(assembly_id),
                template_id=str(template_id),
                reason="not_found",
            )
            email_template = None
        except InsufficientPermissions:
            logger.debug(
                "auto_reply_template_load_failed",
                assembly_id=str(assembly_id),
                template_id=str(template_id),
                user_id=str(current_user.id),
                reason="forbidden",
            )
            email_template = None

    if email_template is None:
        try:
            templates = list_email_templates(uow, current_user.id, assembly_id)
            if templates:
                email_template = templates[0]
        except InsufficientPermissions:
            logger.debug(
                "auto_reply_template_list_failed",
                assembly_id=str(assembly_id),
                user_id=str(current_user.id),
                reason="forbidden",
            )
            email_template = None

    problems = auto_reply_readiness_problems(uow, assembly_id, registration_page.id)
    email_readiness_problems = [{"severity": p.severity.value, "message": p.message} for p in problems]
    return email_template, email_readiness_problems


def _default_email_template_content() -> dict[str, str]:
    """Sensible starter values for a freshly-created auto-reply template.

    The name is not shown to respondents; it's a manager-facing label. When we
    later support multiple templates per assembly we'll expose it in the UI —
    for now it's a stable default so the domain-level requirement is satisfied
    without any manager input.
    """
    return {
        "name": _("Registration auto-reply"),
        "subject": _("Thanks for registering for {{ project.title }}"),
        "body_html": _(
            "<p>Hi {{ respondent.first_name_or_friend }},</p>\n"
            "<p>Thanks for registering for <strong>{{ project.title }}</strong>.</p>\n"
            "<p>We'll be in touch about the assembly on {{ project.first_event_date_text }}.</p>\n"
            "<p>Best wishes,<br>The team</p>"
        ),
    }


def _email_section_url(assembly_id: uuid.UUID, url_slug: str, edit: bool = False) -> str:
    kwargs: dict[str, Any] = {"section": "email"}
    if edit:
        kwargs["edit"] = "1"
    return editor_url(assembly_id, url_slug, **kwargs)


def _create_and_assign_default_template(assembly_id: uuid.UUID, page_id: uuid.UUID) -> None:
    """Create the default auto-reply template and assign it to the given page.

    Whether the auto-reply is sent is the page's on/off setting, not whether it has a
    template: a created template is an assigned template, and this helper is the
    single place that enforces that invariant.
    """
    defaults = _default_email_template_content()
    uow = bootstrap.get_flask_uow()
    with uow:
        template = create_email_template(
            uow,
            current_user.id,
            assembly_id,
            name=defaults["name"],
            subject=defaults["subject"],
            body_html=defaults["body_html"],
        )
        assign_auto_reply_template(uow, current_user.id, assembly_id, template.id, page_id=page_id)


def _handle_email_action_create(assembly_id: uuid.UUID, page: RegistrationPage) -> str:
    """Create a stub auto-reply template, assign it, and return the redirect URL (edit mode)."""
    _create_and_assign_default_template(assembly_id, page.id)
    flash(_("Auto-reply email created. Edit it below and click Save."), "success")
    return _email_section_url(assembly_id, page.url_slug, edit=True)


def _handle_email_action_save(
    assembly_id: uuid.UUID,
    page: RegistrationPage,
    *,
    advance: bool = False,
) -> str:
    # Save always targets the page's assigned template. The form does not choose a
    # template, so a posted template_id is deliberately ignored — trusting it would
    # let a request update a template belonging to a different assembly.
    url_slug = page.url_slug
    template_id = page.auto_reply_email_template_id
    if template_id is None:
        flash(_("There is no auto-reply email to save yet — set one up first"), "warning")
        return _email_section_url(assembly_id, url_slug)
    # Name is intentionally not overwritten here — the UI doesn't expose it yet,
    # so we keep the value that was set at auto-creation time. Once multi-template
    # support ships we'll add name to the form and pass it here.
    uow = bootstrap.get_flask_uow()
    with uow:
        update_email_template(
            uow,
            current_user.id,
            template_id,
            subject=request.form.get("template_subject", "").strip(),
            body_html=request.form.get("template_body_html", ""),
            reply_to_name=request.form.get("template_reply_to_name", "").strip(),
            reply_to_email=request.form.get("template_reply_to_email", "").strip(),
        )
        if request.form.get("auto_reply_enabled_shown"):
            set_auto_reply_enabled(uow, current_user.id, page.id, bool(request.form.get("auto_reply_enabled")))
    flash(_("Auto-reply email saved"), "success")
    if request.form.get("return_to") == "list":
        return _list_url(assembly_id)
    if advance:
        return editor_url(assembly_id, url_slug, section="preview", edit="1")
    return _email_section_url(assembly_id, url_slug)


def _dispatch_email_action(action: str, assembly_id: uuid.UUID, url_slug: str) -> str:
    """Run the requested action and return the URL to redirect to.

    Raises the service-layer exceptions the caller handles centrally.
    """
    nav_uow = bootstrap.get_flask_uow()
    with nav_uow:
        get_assembly_nav_context(nav_uow, current_user.id, assembly_id)
        page = _page_by_slug(nav_uow, assembly_id, url_slug)

    if action == "create":
        return _handle_email_action_create(assembly_id, page)
    if action not in ("save", "save_and_next"):
        flash(_("Unknown action — nothing was changed"), "warning")
        return _email_section_url(assembly_id, url_slug)
    return _handle_email_action_save(assembly_id, page, advance=(action == "save_and_next"))


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/<url_slug>/email/save", methods=["POST"])
@login_required
def save_assembly_registration_email(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Create or update the auto-reply email template.

    Action-based POST endpoint:

    - create   → create a template with default copy and assign it as the auto-reply.
                 Lands the user in edit mode so they can immediately customise it.
    - save     → update subject / body_html / reply-to on the page's assigned template,
                 and turn the auto-reply on or off when the form carried its checkbox.
                 ``return_to=list`` ("Save and close") then lands on the pages list.
    - save_and_next → as save, then on to the preview step, still in edit mode.
    """
    action = request.form.get("action", "save")
    try:
        return redirect_preserving_scroll(_dispatch_email_action(action, assembly_id, url_slug))
    except EmailTemplateInvalid as e:
        for problem in e.problems:
            flash(problem, "error")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug, edit=True))
    except EmailTemplateNotFoundError:
        flash(_("The auto-reply email could not be found"), "error")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))
    except RegistrationPageNotFoundError:
        flash(_("That registration page could not be found"), "warning")
        return redirect(_list_url(assembly_id))
    except InsufficientPermissions as e:
        flash(e.user_msg(), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Save assembly registration email error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while saving the auto-reply email"), "error")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))


def _flash_test_send_result(result: TestAutoReplySend, to_email: str) -> None:
    """Say whether the test email went, and which template variables rendered blank."""
    if result.sent:
        flash(_("Test email sent to %(email)s", email=to_email), "success")
    else:
        flash(_("The test email could not be sent — check the email configuration and try again"), "error")
    if result.missing_variables:
        flash(
            _(
                "Some template variables had no value and rendered blank: %(names)s",
                names=", ".join(result.missing_variables),
            ),
            "warning",
        )


@backoffice_registration_bp.route(
    "/project/<uuid:assembly_id>/registration/<url_slug>/email/send-test", methods=["POST"]
)
@login_required
def send_assembly_registration_test_email(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Send the page's auto-reply to a chosen address, filled with sample respondent data.

    No registration (and no respondent) is involved: the service synthesises a
    test respondent from the assembly's field schema, so a manager can check the
    email in a real inbox straight after editing the template.
    """
    to_email, email_error = validate_email_field(request.form.get("test_email_to", "").strip())
    if email_error or to_email is None:
        flash(_("Enter a valid email address to send the test email to"), "error")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))
    try:
        email_adapter = bootstrap.get_email_adapter()
        uow = bootstrap.get_flask_uow()
        with uow:
            page = _page_by_slug(uow, assembly_id, url_slug)
            if page.status == RegistrationPageStatus.CLOSED:
                flash(_("This registration page is closed, so test emails can't be sent"), "warning")
                return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))
            # Render inside the uow, then release the DB connection before the SMTP
            # round trip — the test send writes no record, so it need not hold it.
            prepared = prepare_test_auto_reply(
                uow,
                user_id=current_user.id,
                page_id=page.id,
                to_email=to_email,
                locale=get_locale(),
                sender_email=email_adapter.sender_email(),
            )
        _flash_test_send_result(deliver_test_auto_reply(email_adapter, prepared), to_email)
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))
    except EmailTemplateNotFoundError:
        flash(_("There is no auto-reply email to test yet — set one up first"), "warning")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))
    except EmailTemplateRenderError as e:
        # The organiser's template, not OpenDLP, is at fault: say what, so they can fix it.
        flash(e.user_msg(), "error")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))
    except RegistrationPageNotFoundError:
        flash(_("That registration page could not be found"), "warning")
        return redirect(_list_url(assembly_id))
    except InsufficientPermissions as e:
        flash(e.user_msg(), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Send registration test email error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while sending the test email"), "error")
        return redirect_preserving_scroll(_email_section_url(assembly_id, url_slug))


def _create_default_auto_reply_template(assembly_id: uuid.UUID, page_id: uuid.UUID) -> None:
    """Best-effort: seed a default auto-reply email template for a new page.

    Not fatal — if this fails (validation, race, etc.) we log and let the manager
    hit the "Set up auto-reply" fallback in the UI. The template is assigned
    straight away, so a new page sends it unless the auto-reply is turned off.
    """
    try:
        _create_and_assign_default_template(assembly_id, page_id)
    except Exception as e:
        # Non-fatal: log with traceback per code_quality_rules for catch-all blocks.
        logger.exception(
            "Failed to seed default auto-reply email template",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )


def _default_page_name(existing_names: set[str]) -> str:
    """A page name that is unique within the assembly, since names must be distinct."""
    base = _("Registration page")
    if base not in existing_names:
        return base
    counter = 2
    while f"{base} {counter}" in existing_names:
        counter += 1
    return f"{base} {counter}"


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/create", methods=["POST"])
@login_required
def create_assembly_registration_page(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Create a registration page with auto-generated slugs from the assembly name."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            existing_names = {p.name for p in list_registration_pages(uow, current_user.id, assembly_id)}
            page = create_registration_page_with_slugs(
                uow, current_user.id, assembly_id, name=_default_page_name(existing_names)
            )
        # After the block: the assign below runs in its own transaction and can only
        # see the page once it is committed.
        _create_default_auto_reply_template(assembly_id, page.id)
        flash(
            _("Registration page created. URLs have been generated automatically and can be edited below."),
            "success",
        )
        return redirect(editor_url(assembly_id, page.url_slug))
    except InsufficientPermissions as e:
        flash(e.user_msg(), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except ValueError as e:
        logger.warning("Cannot create registration page for assembly", assembly_id=str(assembly_id), error=str(e))
        flash(str(e), "error")
        return redirect(_list_url(assembly_id))
    except Exception as e:
        logger.exception("Error creating registration page for assembly", assembly_id=str(assembly_id), error=str(e))
        flash(_("An error occurred while creating the registration page"), "error")
        return redirect(_list_url(assembly_id))


@backoffice_registration_bp.route(
    "/project/<uuid:assembly_id>/registration/<url_slug>/form-auto-generate", methods=["POST"]
)
@login_required
def set_registration_form_auto_generate(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Turn generating the page's form from the questions on or off, landing on the Form step.

    A switch that is off is not submitted, so its absence means off. The switch
    posts ``edit=1`` when it was changed in edit mode, which carries on.
    """
    on = request.form.get("auto_generate_form") == "1"
    edit_kwargs = {"edit": "1"} if request.form.get("edit") == "1" else {}
    form_step_url = editor_url(assembly_id, url_slug, section="form", **edit_kwargs)
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            page = _page_by_slug(uow, assembly_id, url_slug)
            set_auto_generate_form(uow, current_user.id, page.id, on)
        if on:
            flash(_("The form is now generated from the questions."), "success")
        else:
            flash(_("The form is no longer generated from the questions. You can now edit its HTML."), "success")
        return redirect_preserving_scroll(form_step_url)
    except RegistrationPageNotFoundError:
        flash(_("That registration page could not be found"), "warning")
        return redirect(_list_url(assembly_id))
    except InsufficientPermissions as e:
        flash(e.user_msg(), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.exception(
            "Error changing whether a registration form is generated",
            assembly_id=str(assembly_id),
            url_slug=url_slug,
            error=str(e),
        )
        flash(_("An error occurred while saving the form setting"), "error")
        return redirect_preserving_scroll(form_step_url)


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/allow-multiple", methods=["POST"])
@login_required
def set_assembly_allow_multiple_registration_pages(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Turn on or off whether the project may have more than one registration page.

    A switch that is off is not submitted, so its absence means off.

    Over htmx the response is the redrawn pages list, so toggling the switch
    changes the list in place - the create button comes or goes - without a
    reload that would lose the reader's scroll position and focus. Anything
    unexpected sends htmx to load the whole page instead.
    """
    allow = request.form.get("allow_multiple_registration_pages") == "1"
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            assembly = set_allow_multiple_registration_pages(uow, current_user.id, assembly_id, allow)
            page_rows = load_registration_page_rows(uow, assembly_id, project_permissions_for(current_user, assembly))
        if allow:
            flash(_("This project can now have more than one registration page."), "success")
        else:
            flash(_("This project is now limited to one registration page."), "success")
        if is_htmx():
            return (
                render_template_string(_PAGE_LIST_RESPONSE, assembly=assembly, page_rows=page_rows)
                + render_flashes_oob()
            ), 200
        return redirect(_list_url(assembly_id))
    except InsufficientPermissions as e:
        flash(e.user_msg(), "error")
        return htmx_redirect(url_for("backoffice.dashboard"))
    except NotFoundError:
        flash(_("Project not found"), "error")
        return htmx_redirect(url_for("backoffice.dashboard"))
    except ValueError as e:
        logger.warning(
            "Cannot change whether assembly allows multiple registration pages",
            assembly_id=str(assembly_id),
            error=str(e),
        )
        flash(str(e), "error")
        return htmx_redirect(_list_url(assembly_id))
    except Exception as e:
        logger.exception(
            "Error changing whether assembly allows multiple registration pages",
            assembly_id=str(assembly_id),
            error=str(e),
        )
        flash(_("An error occurred while saving the registration page setting"), "error")
        return htmx_redirect(_list_url(assembly_id))


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/<url_slug>/delete", methods=["POST"])
@login_required
def delete_assembly_registration_page(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Delete a registration page outright — no archive, no undo.

    The service refuses a page that has been published or that has collected
    registrations, so the list only offers this where it will succeed; a refusal
    reaching here (a page published in another tab, say) becomes a flash and
    lands back on the list with the page intact.
    """
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            page = _page_by_slug(uow, assembly_id, url_slug)
            page_name = page.name
            delete_registration_page(uow, current_user.id, page.id)
        flash(_("Registration page '%(name)s' deleted", name=page_name), "success")
    except RegistrationPageNotFoundError:
        flash(_("That registration page could not be found"), "warning")
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(e.user_msg(), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError as e:
        logger.warning(
            "Assembly not found for user", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except ValueError as e:
        # The service's refusals are written for an organiser to read.
        logger.warning("Cannot delete registration page", assembly_id=str(assembly_id), error=str(e))
        flash(str(e), "error")
    except Exception as e:
        logger.exception(
            "Delete registration page error",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("An error occurred while deleting the registration page"), "error")
    return redirect(_list_url(assembly_id))


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/skeleton")
@login_required
def get_registration_skeleton(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Generate starter HTML form skeleton based on assembly's field definitions."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            variants = generate_starter_form_html_variants(uow, current_user.id, assembly_id)
        return jsonify({"html": variants.plain, "html_govuk": variants.govuk})
    except InsufficientPermissions:
        return jsonify({"error": _("You don't have permission to access this project")}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.error("Generate skeleton error for assembly", assembly_id=str(assembly_id), error=str(e))
        return jsonify({"error": _("An error occurred while generating the form skeleton")}), 500


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/<url_slug>/form-preview")
@login_required
def preview_registration_form(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Read-only render of the saved registration form, embedded in the preview step.

    Renders the last saved HTML through the same pipeline as the public route, so
    organisers see exactly what visitors will see without opening the public URL.
    Submission is neutralised twice over: the empty form action posts back to this
    GET-only route (405), and the preview template's script blocks submit events so
    interactions (dropdowns etc.) remain testable without ever leaving the page.
    The security form elements (CSRF/timing/honeypot) are deliberately omitted —
    they only exist to protect real submissions. The endpoint is exempted from the
    global frame-ancestors 'none' policy (see SAME_ORIGIN_FRAMEABLE_ENDPOINTS) so
    the backoffice can iframe it same-origin.
    """
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            page = _page_by_slug(uow, assembly_id, url_slug)
            rendered_form = render_registration_form(
                uow,
                page,
                csrf_form_element="<!-- preview: submission disabled, security fields omitted -->",
                form_action="",
            )
        return render_template(
            "register/form_preview.html",
            rendered_form=rendered_form,
            is_test=page.status == RegistrationPageStatus.TEST,
        )
    except HTTPException:
        raise
    except InsufficientPermissions:
        abort(403)
    except NotFoundError:
        abort(404)
    except Exception:
        logger.exception("Registration form preview error", assembly_id=str(assembly_id))
        abort(500)


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/<url_slug>/qr-code.png")
@login_required
def download_registration_qr_code(assembly_id: uuid.UUID, url_slug: str) -> ResponseReturnValue:
    """Download registration QR code as PNG image."""
    try:
        # Verify user has permission to access this assembly
        nav_uow = bootstrap.get_flask_uow()
        with nav_uow:
            get_assembly_nav_context(nav_uow, current_user.id, assembly_id)

        # The QR code encodes the short URL, so a short slug must be configured
        uow = bootstrap.get_flask_uow()
        with uow:
            registration_page = _page_by_slug(uow, assembly_id, url_slug)
        if not registration_page.short_url_slug:
            abort(404)

        qr_png = generate_qr_code_png(short_url(registration_page.short_url_slug))

        return Response(
            qr_png,
            mimetype="image/png",
            headers={
                "Content-Disposition": f'attachment; filename="registration-qr-{str(assembly_id)[:8]}.png"',
                "Cache-Control": "no-cache",
            },
        )
    except HTTPException:
        # abort(404) for a missing short URL should surface as a real 404, not a redirect
        raise
    except RegistrationPageNotFoundError:
        # An image URL should 404 for an unknown page rather than redirect
        abort(404)
    except InsufficientPermissions as e:
        logger.warning(
            "Insufficient permissions for assembly",
            assembly_id=str(assembly_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        flash(_("You don't have permission to access this project"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except NotFoundError as e:
        logger.warning(
            "Assembly not found for user", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e)
        )
        flash(_("Project not found"), "error")
        return redirect(url_for("backoffice.dashboard"))
    except Exception as e:
        logger.error("Download QR code error", assembly_id=str(assembly_id), user_id=str(current_user.id), error=str(e))
        flash(_("An error occurred while generating QR code"), "error")
        return redirect(url_for("backoffice_registration.view_assembly_registration", assembly_id=assembly_id))


def _resolve_page_url_slug(assembly_id: uuid.UUID) -> str:
    """Look up a registration page url_slug for serialising asset URLs.

    Assets are assembly-scoped, so any page's slug serves them; we use the oldest
    page's. Returns an empty string when the assembly has no page yet — the
    caller can decide whether to omit the public URL.
    """
    uow = bootstrap.get_flask_uow()
    with uow:
        page = _first_page(uow, assembly_id)
    return page.url_slug if page else ""


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/images", methods=["POST"])
@login_required
def upload_registration_image(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Accept a multipart image upload and return the stored image metadata as JSON.

    The Assets panel calls this from the registration tab so uploads don't disturb
    the HTML editor's unsaved state — no full-page reload is required.
    """
    upload = request.files.get("image")
    if upload is None or not upload.filename:
        return jsonify({"error": _("No file was selected")}), 400

    try:
        raw = upload.read()
    except Exception as e:
        logger.warning("Failed to read uploaded image for assembly", assembly_id=str(assembly_id), error=str(e))
        return jsonify({"error": _("Failed to read the uploaded file")}), 400

    alt = (request.form.get("alt") or "").strip()
    if not alt:
        return jsonify({"error": _("Alt text is required for accessibility")}), 400

    uow = bootstrap.get_flask_uow()
    try:
        with uow:
            image = add_registration_image(
                uow,
                current_user.id,
                assembly_id,
                raw,
                alt=alt,
                original_filename=upload.filename or "",
            )
    except ImageValidationError as e:
        return jsonify({"error": e.message, "reason": e.reason}), 400
    except ImageQuotaExceeded as e:
        return jsonify({"error": e.user_msg()}), 400
    except RegistrationPageNotFoundError:
        return jsonify({"error": _("Please create a registration page first from the Details tab.")}), 400
    except InsufficientPermissions as e:
        return jsonify({"error": e.user_msg()}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.exception("Image upload error for assembly", assembly_id=str(assembly_id), error=str(e))
        return jsonify({"error": _("An error occurred while uploading the image")}), 500

    return jsonify({"image": _image_to_dict(image)}), 201


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/images/<uuid:image_id>", methods=["PATCH"])
@login_required
def update_assembly_registration_image(assembly_id: uuid.UUID, image_id: uuid.UUID) -> ResponseReturnValue:
    """Update an image's alt text. Returns the updated image metadata as JSON."""
    data = request.get_json(silent=True) or {}
    alt = (data.get("alt") or "").strip()
    if not alt:
        return jsonify({"error": _("Alt text is required for accessibility")}), 400

    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            image = set_registration_image_alt(uow, current_user.id, assembly_id, image_id, alt=alt)
    except RegistrationImageNotFoundError:
        return jsonify({"error": _("Image not found")}), 404
    except RegistrationPageNotFoundError:
        return jsonify({"error": _("Registration page not found")}), 404
    except InsufficientPermissions as e:
        return jsonify({"error": e.user_msg()}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.error("Update image alt error", assembly_id=str(assembly_id), image_id=str(image_id), error=str(e))
        return jsonify({"error": _("An error occurred while updating the image")}), 500

    return jsonify({"image": _image_to_dict(image)}), 200


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/images/<uuid:image_id>", methods=["DELETE"])
@login_required
def delete_assembly_registration_image(assembly_id: uuid.UUID, image_id: uuid.UUID) -> ResponseReturnValue:
    """Delete a registration image. Returns 204 on success."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            delete_registration_image(uow, current_user.id, assembly_id, image_id)
    except RegistrationImageNotFoundError:
        return jsonify({"error": _("Image not found")}), 404
    except RegistrationPageNotFoundError:
        return jsonify({"error": _("Registration page not found")}), 404
    except InsufficientPermissions as e:
        return jsonify({"error": e.user_msg()}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.error("Delete image error", assembly_id=str(assembly_id), image_id=str(image_id), error=str(e))
        return jsonify({"error": _("An error occurred while deleting the image")}), 500

    return "", 204


@backoffice_registration_bp.route("/project/<uuid:assembly_id>/registration/documents", methods=["POST"])
@login_required
def upload_registration_document(assembly_id: uuid.UUID) -> ResponseReturnValue:
    """Accept a multipart PDF upload and return the stored document metadata as JSON.

    The Assets panel calls this from the registration tab so uploads don't disturb
    the HTML editor's unsaved state — no full-page reload is required.
    """
    upload = request.files.get("document")
    if upload is None or not upload.filename:
        return jsonify({"error": _("No file was selected")}), 400

    try:
        raw = upload.read()
    except Exception as e:
        logger.warning("Failed to read uploaded document for assembly", assembly_id=str(assembly_id), error=str(e))
        return jsonify({"error": _("Failed to read the uploaded file")}), 400

    label = (request.form.get("label") or "").strip()

    uow = bootstrap.get_flask_uow()
    try:
        with uow:
            document = add_registration_document(
                uow,
                current_user.id,
                assembly_id,
                raw,
                original_filename=upload.filename or "",
                label=label,
            )
    except DocumentValidationError as e:
        return jsonify({"error": e.message, "reason": e.reason}), 400
    except DocumentQuotaExceeded as e:
        return jsonify({"error": e.user_msg()}), 400
    except RegistrationPageNotFoundError:
        return jsonify({"error": _("Please create a registration page first from the Details tab.")}), 400
    except InsufficientPermissions as e:
        return jsonify({"error": e.user_msg()}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.exception("Document upload error for assembly", assembly_id=str(assembly_id), error=str(e))
        return jsonify({"error": _("An error occurred while uploading the document")}), 500

    return jsonify({"document": _document_to_dict(document, _resolve_page_url_slug(assembly_id))}), 201


@backoffice_registration_bp.route(
    "/project/<uuid:assembly_id>/registration/documents/<uuid:document_id>", methods=["PATCH"]
)
@login_required
def update_assembly_registration_document(assembly_id: uuid.UUID, document_id: uuid.UUID) -> ResponseReturnValue:
    """Update a document's label. Returns the updated document metadata as JSON."""
    data = request.get_json(silent=True) or {}
    label = (data.get("label") or "").strip()
    if not label:
        return jsonify({"error": _("Label is required")}), 400

    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            document = set_registration_document_label(uow, current_user.id, assembly_id, document_id, label=label)
    except RegistrationDocumentNotFoundError:
        return jsonify({"error": _("Document not found")}), 404
    except RegistrationPageNotFoundError:
        return jsonify({"error": _("Registration page not found")}), 404
    except InsufficientPermissions as e:
        return jsonify({"error": e.user_msg()}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.error(
            "Update document label error", assembly_id=str(assembly_id), document_id=str(document_id), error=str(e)
        )
        return jsonify({"error": _("An error occurred while updating the document")}), 500

    return jsonify({"document": _document_to_dict(document, _resolve_page_url_slug(assembly_id))}), 200


@backoffice_registration_bp.route(
    "/project/<uuid:assembly_id>/registration/documents/<uuid:document_id>", methods=["DELETE"]
)
@login_required
def delete_assembly_registration_document(assembly_id: uuid.UUID, document_id: uuid.UUID) -> ResponseReturnValue:
    """Delete a registration document. Returns 204 on success."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            delete_registration_document(uow, current_user.id, assembly_id, document_id)
    except RegistrationDocumentNotFoundError:
        return jsonify({"error": _("Document not found")}), 404
    except RegistrationPageNotFoundError:
        return jsonify({"error": _("Registration page not found")}), 404
    except InsufficientPermissions as e:
        return jsonify({"error": e.user_msg()}), 403
    except NotFoundError:
        return jsonify({"error": _("Project not found")}), 404
    except Exception as e:
        logger.error("Delete document error", assembly_id=str(assembly_id), document_id=str(document_id), error=str(e))
        return jsonify({"error": _("An error occurred while deleting the document")}), 500

    return "", 204
