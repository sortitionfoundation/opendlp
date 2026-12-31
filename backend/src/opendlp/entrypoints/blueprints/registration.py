"""ABOUTME: Public registration page routes for assembly registration forms
ABOUTME: Handles form rendering, submission, and URL resolution without login"""

import uuid
from datetime import UTC, datetime
from io import BytesIO

import structlog
from flask import Blueprint, Response, abort, current_app, g, redirect, render_template, request, send_file, url_for
from flask.typing import ResponseReturnValue
from flask_login import current_user
from flask_wtf.csrf import generate_csrf, validate_csrf
from itsdangerous import BadSignature, SignatureExpired, TimestampSigner
from jinja2 import TemplateError
from wtforms import ValidationError

from opendlp import bootstrap
from opendlp.domain.activity_log import Actor
from opendlp.domain.registration_document import PDF_CONTENT_TYPE, PDF_FILE_EXTENSION, RegistrationDocument
from opendlp.domain.registration_image import IMAGE_CONTENT_TYPE
from opendlp.entrypoints.decorators import require_feature
from opendlp.entrypoints.extensions import csrf, get_locale
from opendlp.service_layer.email_send_service import send_registration_auto_reply
from opendlp.service_layer.exceptions import RateLimitExceeded
from opendlp.service_layer.registration_bot_protection_service import (
    check_registration_rate_limit,
    record_registration_submission,
)
from opendlp.service_layer.registration_document_service import get_registration_document_for_serving
from opendlp.service_layer.registration_image_service import (
    get_registration_image_for_serving,
    get_registration_image_for_serving_by_id,
)
from opendlp.service_layer.registration_page_service import (
    RegistrationPageVisibilityState,
    find_registration_page_by_short_url_slug,
    find_registration_page_by_url_slug,
    render_registration_form,
    render_thank_you_html,
    resolve_visibility,
)
from opendlp.service_layer.registration_submission_service import (
    RegistrationClosedError,
    RegistrationNotFoundError,
    registration_page_is_in_test,
    submit_registration,
    submitted_email_address,
)
from opendlp.service_layer.unit_of_work import AbstractUnitOfWork
from opendlp.translations import gettext as _

logger = structlog.get_logger(__name__)


_TIMING_TOKEN_SALT = "reg-timing"  # noqa: S105 - this is a signer salt, not a password
_TIMING_TOKEN_MAX_AGE_SECONDS = 7 * 24 * 3600  # 7 days, matches session lifetime


class TimingTooFastError(ValueError):
    """Raised when a form was submitted faster than a human plausibly could.

    Carries the measured age so the route can log it for false-positive
    diagnosis. Subclasses ValueError for backwards-compatible handling.
    """

    def __init__(self, age_seconds: float) -> None:
        self.age_seconds = age_seconds
        super().__init__(f"too fast: {age_seconds:.1f}s")


def _generate_timing_token(secret_key: str) -> str:
    signer = TimestampSigner(secret_key, salt=_TIMING_TOKEN_SALT)
    return signer.sign("t").decode()


def _validate_timing_token(token: str, secret_key: str, min_fill_seconds: int, max_age_seconds: int) -> None:
    signer = TimestampSigner(secret_key, salt=_TIMING_TOKEN_SALT)
    _unsigned, timestamp = signer.unsign(token, max_age=max_age_seconds, return_timestamp=True)
    age_seconds = (datetime.now(UTC) - timestamp.replace(tzinfo=UTC)).total_seconds()
    if age_seconds < min_fill_seconds:
        raise TimingTooFastError(age_seconds)


def _secret_key() -> str:
    """Return the application secret key as a plain string."""
    key = current_app.secret_key
    if isinstance(key, bytes):
        return key.decode()
    return key or ""


def _build_security_form_elements() -> str:
    """Build the hidden security elements injected into every registration form."""
    csrf_input = f'<input type="hidden" name="csrf_token" value="{generate_csrf()}">'
    timing_input = f'<input type="hidden" name="_timing_token" value="{_generate_timing_token(_secret_key())}">'
    # _opendlp_ttoken_ is a honeypot field — see docs/bot-protection.md
    i18n_label = _("Leave this blank")
    honeypot = (
        f'<div aria-hidden="true" style="position:absolute;left:-9999px;'
        f'width:1px;height:1px;overflow:hidden">'
        f'<label for="_opendlp_ttoken_">{i18n_label}</label>'
        f'<input type="text" id="_opendlp_ttoken_" name="_opendlp_ttoken_" '
        f'tabindex="-1" autocomplete="off" value="">'
        f"</div>"
    )
    return csrf_input + timing_input + honeypot


registration_bp = Blueprint("registration", __name__)

# The paths the public registration pages are served under: the form and its
# thank-you page, images and documents, and the short URLs.
REGISTRATION_PATH_PREFIXES = ("/register/", "/r/")


def registration_url(url_slug: str) -> str:
    """External URL of the public registration form for a slug."""
    return url_for("registration.show_registration_form", url_slug=url_slug, _external=True)


def short_url(short_url_slug: str) -> str:
    """External short URL that redirects to the registration form."""
    return url_for("registration.short_url_redirect", short_url_slug=short_url_slug, _external=True)


def is_registration_path(path: str) -> bool:
    """Whether a request path is one of the registration pages' addresses.

    A missing page there gets the registration pages' own 404 page, in their
    GOV.UK look, from the app's 404 handler - see register/not_found.html.
    """
    return path.startswith(REGISTRATION_PATH_PREFIXES)


def registration_url_prefix() -> str:
    """External URL up to but not including the slug, for prefixed inputs."""
    return registration_url("")


def short_url_prefix() -> str:
    """External short URL up to but not including the slug, for prefixed inputs."""
    return short_url("")


@registration_bp.route("/register/<url_slug>", methods=["GET"])
@require_feature("registration_page")
def show_registration_form(url_slug: str) -> ResponseReturnValue:
    """Render the public registration form for the given URL slug."""
    uow = bootstrap.get_flask_uow()

    with uow:
        page = find_registration_page_by_url_slug(uow, url_slug)
        visibility = resolve_visibility(page)

        if visibility.state == RegistrationPageVisibilityState.NOT_FOUND:
            abort(404)

        if visibility.state == RegistrationPageVisibilityState.CLOSED:
            return redirect(url_for("registration.registration_closed"), 302)

        # LIVE or TEST - render the form
        assert page is not None  # Guaranteed by visibility state
        rendered_form = render_registration_form(
            uow,
            page,
            csrf_form_element=_build_security_form_elements(),
            form_action=url_for("registration.submit_registration_form", url_slug=url_slug),
        )

    return render_template(
        "register/form.html",
        rendered_form=rendered_form,
        is_test=visibility.is_test,
    )


def _rerender_form_with_values(
    uow: AbstractUnitOfWork,
    url_slug: str,
    *,
    values: dict[str, str],
    field_errors: dict[str, list[str]] | None = None,
    form_errors: list[str] | None = None,
) -> ResponseReturnValue:
    """Re-render the registration form with the submitted values and any errors.

    Shared by the validation-failure and expired-CSRF-token paths so a user
    never loses what they typed. A fresh CSRF token is issued each time.
    """
    page = find_registration_page_by_url_slug(uow, url_slug)
    if page is None:
        abort(404)

    visibility = resolve_visibility(page)

    rendered_form = render_registration_form(
        uow,
        page,
        csrf_form_element=_build_security_form_elements(),
        form_action=url_for("registration.submit_registration_form", url_slug=url_slug),
        values=values,
        errors=field_errors,
        form_level_errors=form_errors,
    )

    return render_template(
        "register/form.html",
        rendered_form=rendered_form,
        is_test=visibility.is_test,
    )


_FORM_EXPIRED_ERROR = (
    "Your form had been open too long and couldn't be submitted securely. Please check your answers and submit again."
)


def _check_form_tokens(
    uow: AbstractUnitOfWork, url_slug: str, ip_address: str, email: str, is_test_page: bool
) -> ResponseReturnValue | None:
    """Validate CSRF and timing tokens from the submitted form.

    Returns None when both tokens are acceptable. Returns a response (redirect
    or re-rendered form) when a problem is detected. The two checks are gated
    independently: CSRF on WTF_CSRF_ENABLED, timing on
    REGISTRATION_TIMING_CHECK_ENABLED. Both are disabled in the test config so
    happy-path tests need not mint tokens; timing tests re-enable just the
    timing gate without needing a CSRF round-trip.

    A too-fast timing rejection is a bot signal, so it is recorded against the
    rate-limit counters. A missing/forged/expired token re-renders the form and
    is not recorded, because a slow genuine user trips the same path.
    """
    if current_app.config.get("WTF_CSRF_ENABLED", True):
        try:
            validate_csrf(request.form.get("csrf_token"))
        except ValidationError:
            return _rerender_form_with_values(
                uow,
                url_slug,
                values=dict(request.form),
                form_errors=[_(_FORM_EXPIRED_ERROR)],
            )

    if current_app.config.get("REGISTRATION_TIMING_CHECK_ENABLED", True):
        timing_token = request.form.get("_timing_token", "")
        try:
            _validate_timing_token(
                timing_token,
                _secret_key(),
                min_fill_seconds=current_app.config["REGISTRATION_MIN_FILL_SECONDS"],
                max_age_seconds=_TIMING_TOKEN_MAX_AGE_SECONDS,
            )
        except TimingTooFastError as exc:
            logger.warning(
                "Bot protection: timing check failed",
                ip_address=request.remote_addr,
                slug=url_slug,
                age_seconds=round(exc.age_seconds, 1),
            )
            _record_submission(ip_address, email, is_test_page)
            return redirect(url_for("registration.thank_you", url_slug=url_slug), 302)
        except SignatureExpired, BadSignature:
            return _rerender_form_with_values(
                uow,
                url_slug,
                values=dict(request.form),
                form_errors=[_(_FORM_EXPIRED_ERROR)],
            )

    return None


def _record_submission(ip_address: str, email: str, is_test_page: bool) -> None:
    """Count a submission against the per-IP and per-email rate-limit windows."""
    record_registration_submission(
        ip_address,
        email,
        ip_window_minutes=current_app.config["REGISTRATION_RATE_LIMIT_IP_WINDOW_MINUTES"],
        email_window_minutes=current_app.config["REGISTRATION_RATE_LIMIT_EMAIL_WINDOW_MINUTES"],
        is_test_page=is_test_page,
    )


@registration_bp.route("/register/<url_slug>", methods=["POST"])
@csrf.exempt
@require_feature("registration_page")
def submit_registration_form(url_slug: str) -> ResponseReturnValue:
    """Handle form submission for the registration page.

    CSRF is validated explicitly here rather than via the global CSRFProtect
    before-request hook. This lets an expired token re-render the form with the
    submitted values preserved (members of the public may take a long time over
    a form) instead of discarding their answers to a generic error page. The
    route is exempt from automatic protection but is NOT unprotected - see the
    _check_form_tokens call below.
    """
    uow = bootstrap.get_flask_uow()
    uow.act_as(Actor.public())

    with uow:
        ip_address = request.remote_addr or ""
        email = submitted_email_address(uow, url_slug=url_slug, form_data=request.form).lower()
        # A page in test mode gets looser limits, counted apart from live pages
        is_test_page = registration_page_is_in_test(uow, url_slug=url_slug)

        if request.form.get("_opendlp_ttoken_"):
            logger.warning(
                "Bot protection: honeypot triggered",
                ip_address=request.remote_addr,
                slug=url_slug,
            )
            _record_submission(ip_address, email, is_test_page)
            return redirect(url_for("registration.thank_you", url_slug=url_slug), 302)

        token_error = _check_form_tokens(uow, url_slug, ip_address, email, is_test_page)
        if token_error is not None:
            return token_error

        try:
            check_registration_rate_limit(
                ip_address,
                email,
                url_slug=url_slug,
                max_per_ip=current_app.config["REGISTRATION_RATE_LIMIT_PER_IP"],
                max_per_email=current_app.config["REGISTRATION_RATE_LIMIT_PER_EMAIL"],
                ip_window_minutes=current_app.config["REGISTRATION_RATE_LIMIT_IP_WINDOW_MINUTES"],
                email_window_minutes=current_app.config["REGISTRATION_RATE_LIMIT_EMAIL_WINDOW_MINUTES"],
                is_test_page=is_test_page,
            )
        except RateLimitExceeded:
            return _rerender_form_with_values(
                uow,
                url_slug,
                values=dict(request.form),
                form_errors=[_("Too many registrations from your location. Please try again later.")],
            )

        try:
            result = submit_registration(uow, url_slug=url_slug, form_data=request.form)
        except RegistrationNotFoundError:
            abort(404)
        except RegistrationClosedError:
            return redirect(url_for("registration.registration_closed"), 302)

        if result.is_valid:
            _record_submission(ip_address, email, is_test_page)
            _send_registration_auto_reply(result.respondent)
            return redirect(url_for("registration.thank_you", url_slug=url_slug), 302)

        # Validation failed - re-render form with errors. We deliberately do not
        # count this against the rate limit: members of the public may take several
        # tries over a tricky form and must not lock themselves out by mistyping.
        return _rerender_form_with_values(
            uow,
            url_slug,
            values=result.values,
            field_errors=result.field_errors,
            form_errors=result.form_errors,
        )


def _send_registration_auto_reply(respondent) -> None:  # type: ignore[no-untyped-def]
    """Best-effort auto-reply send. Never blocks the redirect to the thank-you page."""
    try:
        uow = bootstrap.get_flask_uow()
        with uow:
            # Sent while the respondent's own request is open, so its locale is the
            # language they registered in.
            send_registration_auto_reply(uow, bootstrap.get_email_adapter(), respondent=respondent, locale=get_locale())
    except Exception:
        logger.exception(
            "Failed to send registration auto-reply",
            respondent_id=str(respondent.id),
            registration_page_id=str(respondent.registration_page_id),
            assembly_id=str(respondent.assembly_id),
        )


@registration_bp.route("/register/<url_slug>/assets/<image_name>", methods=["GET"])
@require_feature("registration_page")
def serve_registration_image(url_slug: str, image_name: str) -> ResponseReturnValue:
    """Serve a registration page image from the database (public, image-only)."""
    uow = bootstrap.get_flask_uow()

    with uow:
        served = get_registration_image_for_serving(uow, url_slug, image_name)
    if served is None:
        abort(404)

    response = Response(served.data, mimetype=IMAGE_CONTENT_TYPE)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.set_etag(served.sha256)
    return response.make_conditional(request)


@registration_bp.route("/register-assets/images/<uuid:image_id>.png", methods=["GET"])
@require_feature("registration_page")
def serve_registration_image_by_id(image_id: uuid.UUID) -> ResponseReturnValue:
    """Serve a registration image by its id - a URL that survives a change of page slug.

    Served to anyone once the assembly has a publicly loadable page, and before
    that only to signed-in users who can view the assembly. Only the public case
    is marked cacheable; the signed-in case keeps the global no-store.
    """
    user_id = current_user.id if current_user.is_authenticated else None
    uow = bootstrap.get_flask_uow()

    with uow:
        served = get_registration_image_for_serving_by_id(uow, image_id, user_id)
    if served is None:
        abort(404)

    g.public_immutable_asset = served.public
    response = Response(served.image.data, mimetype=IMAGE_CONTENT_TYPE)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.set_etag(served.image.sha256)
    return response.make_conditional(request)


def _document_download_name(document: RegistrationDocument) -> str:
    """The filename offered to the browser: the original name, else the content hash."""
    return document.original_filename or f"{document.sha256}.{PDF_FILE_EXTENSION}"


@registration_bp.route("/register/<url_slug>/documents/<document_name>", methods=["GET"])
@require_feature("registration_page")
def serve_registration_document(url_slug: str, document_name: str) -> ResponseReturnValue:
    """Serve a registration page PDF from the database (public, attachment download)."""
    uow = bootstrap.get_flask_uow()

    with uow:
        served = get_registration_document_for_serving(uow, url_slug, document_name)
    if served is None:
        abort(404)

    # send_file builds the Content-Disposition (attachment + RFC 5987 filename) for us.
    response = send_file(
        BytesIO(served.data),
        mimetype=PDF_CONTENT_TYPE,
        as_attachment=True,
        download_name=_document_download_name(served),
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.set_etag(served.sha256)
    return response.make_conditional(request)


@registration_bp.route("/register/<url_slug>/thank-you", methods=["GET"])
@require_feature("registration_page")
def thank_you(url_slug: str) -> ResponseReturnValue:
    """Display the thank-you page after successful registration submission.

    The registration is already saved by now, so a page whose own HTML fails to
    render gets the standard page rather than an error.

    `?show=standard` or `?show=own` shows that page whichever is chosen, for the
    registration editor's links to each. It is ignored unless the visitor is signed
    in and can view the assembly.
    """
    uow = bootstrap.get_flask_uow()
    use_default = {"standard": True, "own": False}.get(request.args.get("show", ""))
    viewer_id = current_user.id if current_user.is_authenticated else None

    with uow:
        page = find_registration_page_by_url_slug(uow, url_slug)
        if page is None:
            abort(404)
        restart_url = registration_url(page.url_slug)
        try:
            custom_html = render_thank_you_html(uow, page, restart_url, use_default=use_default, viewer_id=viewer_id)
        except TemplateError as e:
            logger.exception("Thank-you page failed to render", registration_page_id=str(page.id), error=str(e))
            custom_html = ""

    if custom_html.strip():
        return render_template(
            "register/thank_you.html",
            custom_html=custom_html,
        )

    return render_template("register/thank_you_default.html", restart_url=restart_url)


@registration_bp.route("/r/<short_url_slug>", methods=["GET"])
@require_feature("registration_page")
def short_url_redirect(short_url_slug: str) -> ResponseReturnValue:
    """Redirect from short URL to canonical registration URL.

    Uses 302 (not 301) because short slugs may be reused.
    """
    uow = bootstrap.get_flask_uow()

    with uow:
        page = find_registration_page_by_short_url_slug(uow, short_url_slug)
    if page is None or not page.url_slug:
        abort(404)

    return redirect(url_for("registration.show_registration_form", url_slug=page.url_slug), 302)


@registration_bp.route("/registration-closed", methods=["GET"])
@require_feature("registration_page")
def registration_closed() -> ResponseReturnValue:
    """Display the static registration closed page."""
    return render_template("register/closed.html")


@registration_bp.after_request
def add_noindex_header(response: Response) -> Response:
    """Keep registration pages out of search engines entirely.

    noindex keeps every route in this blueprint (form, thank-you, closed, short-url
    redirects, images) out of the index regardless of page status; nofollow stops
    crawlers from following any links out of author-provided form HTML. The public
    templates carry a matching <meta name="robots"> tag as a second layer.
    """
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response
