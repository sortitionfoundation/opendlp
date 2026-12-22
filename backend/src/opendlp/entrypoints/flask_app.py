"""ABOUTME: Flask application factory with configuration, blueprints, and error handling
ABOUTME: Creates and configures Flask app instance with all necessary extensions and routes"""

import secrets
import time
import uuid
from typing import TYPE_CHECKING, Any

import structlog
from django.utils.http import url_has_allowed_host_and_scheme
from flask import Config, Flask, Response, g, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError
from secure import Secure, headers
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import opendlp.logging
from opendlp import bootstrap, config
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.domain.registration_page import registration_summary_labels
from opendlp.domain.respondent_field_schema import DERIVATION_TYPE_LABELS, ON_REGISTRATION_PAGE_LABELS
from opendlp.domain.users import MAX_NAME_LENGTH
from opendlp.domain.value_objects import (
    DataSource,
    RespondentsSource,
    RespondentStatus,
    TargetsSource,
    assembly_role_labels,
    assembly_status_labels,
    content_style_labels,
    data_source_labels,
    global_role_labels,
    respondent_status_colours,
    respondent_status_labels,
    respondents_source_labels,
    targets_source_labels,
)
from opendlp.entrypoints.context_processors import (
    inject_feature_flags,
    inject_permissions,
    inject_template_globals,
)
from opendlp.entrypoints.extensions import html_lang, init_extensions, login_manager
from opendlp.entrypoints.template_filters import register_template_filters
from opendlp.feature_flags import has_feature
from opendlp.service_layer.error_translation import translate_error_code

if TYPE_CHECKING:
    from opendlp.adapters.tabular_export import AbstractGSheetExportTarget

logger = structlog.get_logger(__name__)


def generate_csp_nonce() -> str:
    """Generate a cryptographically secure nonce for CSP."""
    return secrets.token_urlsafe(16)


def default_gsheet_export_target_factory(spreadsheet_url: str) -> AbstractGSheetExportTarget:
    """Build a real gspread-backed export target for a spreadsheet URL."""
    from opendlp.adapters.gsheet_export import GSheetExportTarget  # noqa: PLC0415

    return GSheetExportTarget(spreadsheet_url=spreadsheet_url)


def default_gsheet_access_client_factory() -> Any:
    """Build the real gspread client the Google Sheets access check uses."""
    from opendlp.adapters.gsheet_access import make_check_client  # noqa: PLC0415

    return make_check_client()


def create_app(config_name: str = "", uow_factory: bootstrap.UowFactory | None = None) -> Flask:
    """
    Flask application factory.

    Args:
        config_name: Configuration name (development, testing, production)
        uow_factory: Optional UnitOfWork factory. Routes obtain UnitOfWork
            instances via ``bootstrap.get_flask_uow()``, which reads this factory
            from the app. Defaults to ``bootstrap.default_uow_factory`` (a real
            SqlAlchemy-backed UnitOfWork); tests can inject a fake factory here.

    Returns:
        Configured Flask application instance
    """
    opendlp.logging.logging_setup(config.get_log_level())

    app = Flask(
        __name__,
        template_folder=str(config.get_templates_path()),
        static_folder=str(config.get_static_path()),
    )

    # Load configuration
    flask_config = config.get_config(config_name)
    app.config.from_object(flask_config)

    # Apply ProxyFix middleware to trust reverse proxy headers (X-Forwarded-* headers from Caddy)
    # Only apply in production - in dev/test without a proxy, ProxyFix causes empty hostname in URLs
    if flask_config.FLASK_ENV == "production":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]

    # Initialize extensions
    init_extensions(app, flask_config)

    # Register the UnitOfWork factory that get_flask_uow() resolves per request.
    app.extensions["uow_factory"] = uow_factory or bootstrap.default_uow_factory

    # Factory building a Google Sheets export target from a spreadsheet URL.
    # Tests override this to inject a fake target instead of talking to gspread.
    app.extensions["gsheet_export_target_factory"] = default_gsheet_export_target_factory

    # Factory building the gspread client for the Google Sheets access check.
    # Tests override this to inject a fake client instead of talking to Google.
    app.extensions["gsheet_access_client_factory"] = default_gsheet_access_client_factory

    # Factory building the email adapter that get_email_adapter() returns.
    # Tests override this to inject a FakeEmailAdapter instead of sending mail.
    app.extensions["email_adapter_factory"] = bootstrap.email_adapter_from_config

    # Register context processors
    register_context_processors(app)

    # Register template filters
    register_template_filters(app)

    # A Jinja global rather than a context processor, so that it is available
    # wherever url_for is - macros imported with {% from %} are rendered
    # without the template context, and the pages that need to ask this are
    # built out of exactly those. Settled here, alongside the blueprint set it
    # describes, so the two cannot disagree.
    app.jinja_env.globals["dev_tools_enabled"] = config.dev_tools_enabled()

    # Register blueprints
    register_blueprints(app)

    # Register error handlers
    register_error_handlers(app)

    # Register before/after request handlers
    register_before_request_handlers(app)
    register_after_request_handlers(app)

    app.logger.info("OpenDLP application startup")

    return app


def register_context_processors(app: Flask) -> None:
    """Register template context processors."""
    app.context_processor(inject_template_globals)
    app.context_processor(inject_feature_flags)
    app.context_processor(inject_permissions)
    # Also expose feature() as a Jinja global so it works inside imported macros
    # (which do not receive the render context), e.g. the shared assembly tabs.
    app.jinja_env.globals["feature"] = has_feature
    # Same reason: the role tag macro is imported, and needs the labels.
    app.jinja_env.globals["global_role_labels"] = global_role_labels
    app.jinja_env.globals["assembly_status_labels"] = assembly_status_labels
    app.jinja_env.globals["registration_summary_labels"] = registration_summary_labels
    app.jinja_env.globals["assembly_role_labels"] = assembly_role_labels
    app.jinja_env.globals["content_style_labels"] = content_style_labels
    app.jinja_env.globals["respondent_status_labels"] = respondent_status_labels
    app.jinja_env.globals["respondent_status_colours"] = respondent_status_colours
    # table_cell_status takes a status by name too ("pool"), and looks it up with RespondentStatus.from_str.
    app.jinja_env.globals["RespondentStatus"] = RespondentStatus
    # The data source dialogs build their dropdowns from the enums and labels.
    # Templates ask `ProjectPermission.X in project_perms`, imported macros included.
    app.jinja_env.globals["ProjectPermission"] = ProjectPermission
    app.jinja_env.globals["GlobalPermission"] = GlobalPermission
    app.jinja_env.globals["DataSource"] = DataSource
    app.jinja_env.globals["TargetsSource"] = TargetsSource
    app.jinja_env.globals["RespondentsSource"] = RespondentsSource
    app.jinja_env.globals["data_source_labels"] = data_source_labels
    app.jinja_env.globals["targets_source_labels"] = targets_source_labels
    app.jinja_env.globals["respondents_source_labels"] = respondents_source_labels
    app.jinja_env.globals["derivation_type_labels"] = DERIVATION_TYPE_LABELS
    app.jinja_env.globals["on_registration_page_labels"] = ON_REGISTRATION_PAGE_LABELS
    # The shared name row is imported, and sets its field's maxlength from this.
    app.jinja_env.globals["MAX_NAME_LENGTH"] = MAX_NAME_LENGTH
    # Translates a stored library error, such as a cached Google Sheets access check,
    # in the language of whoever views it.
    app.jinja_env.globals["translate_error_code"] = translate_error_code
    # A global, not a context processor: it reads the request, and the email
    # templates render without one. See the docstring on html_lang.
    app.jinja_env.globals["html_lang"] = html_lang

    @app.context_processor
    def inject_csp_nonce() -> dict[str, str]:
        """Inject CSP nonce into all template contexts."""
        return {"csp_nonce": g.get("csp_nonce", "")}


def register_blueprints(app: Flask) -> None:
    """Register application blueprints."""
    from .blueprints.admin import admin_bp  # noqa: PLC0415
    from .blueprints.auth import auth_bp  # noqa: PLC0415
    from .blueprints.backoffice import backoffice_bp  # noqa: PLC0415
    from .blueprints.backoffice_registration import backoffice_registration_bp  # noqa: PLC0415
    from .blueprints.data_source import data_source_bp  # noqa: PLC0415
    from .blueprints.db_selection import db_selection_bp  # noqa: PLC0415
    from .blueprints.gsheet_selection import gsheet_selection_bp  # noqa: PLC0415
    from .blueprints.health import health_bp  # noqa: PLC0415
    from .blueprints.main import main_bp  # noqa: PLC0415
    from .blueprints.profile import profile_bp  # noqa: PLC0415
    from .blueprints.project_details import project_details_bp  # noqa: PLC0415
    from .blueprints.registration import registration_bp  # noqa: PLC0415
    from .blueprints.respondent_field_schema import respondent_field_schema_bp  # noqa: PLC0415
    from .blueprints.respondents import respondents_bp  # noqa: PLC0415
    from .blueprints.selection import selection_bp  # noqa: PLC0415
    from .blueprints.target_sources import target_sources_bp  # noqa: PLC0415
    from .blueprints.targets import targets_bp  # noqa: PLC0415
    from .blueprints.wellknown import wellknown_bp  # noqa: PLC0415

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(profile_bp)
    app.register_blueprint(health_bp)
    app.register_blueprint(backoffice_bp, url_prefix="/backoffice")
    app.register_blueprint(backoffice_registration_bp, url_prefix="/backoffice")
    app.register_blueprint(data_source_bp, url_prefix="/backoffice")
    app.register_blueprint(project_details_bp, url_prefix="/backoffice")
    if config.dev_tools_enabled():
        from .blueprints.dev import dev_bp  # noqa: PLC0415

        app.register_blueprint(dev_bp, url_prefix="/backoffice")
    app.register_blueprint(selection_bp, url_prefix="/backoffice")
    app.register_blueprint(gsheet_selection_bp, url_prefix="/backoffice")
    app.register_blueprint(db_selection_bp, url_prefix="/backoffice")
    app.register_blueprint(targets_bp, url_prefix="/backoffice")
    app.register_blueprint(respondents_bp, url_prefix="/backoffice")
    app.register_blueprint(respondent_field_schema_bp, url_prefix="/backoffice")
    app.register_blueprint(target_sources_bp, url_prefix="/backoffice")
    app.register_blueprint(wellknown_bp)
    app.register_blueprint(registration_bp)  # No url_prefix - routes define full paths


def _settle_the_user() -> None:
    """Load the signed-in user now, or settle this request on nobody if that fails."""
    try:
        current_user._get_current_object()
    except Exception:
        # Loading the user reads the database, which may be what failed. Settle
        # the request on an anonymous user, as Flask-Login does when nobody is
        # signed in, so that nothing later in the request tries the database
        # again. The page then offers what it offers a visitor who is not
        # signed in.
        login_manager._update_request_context_with_user()


def render_server_error_page() -> str:
    """Render the 500 page, which must render even when the database is down.

    The page reads nothing from the database, but Flask-Login loads the
    signed-in user from it the first time anything in the request asks for
    current_user - and rendering asks: the context processors, the locale
    selector and the page itself all do. When the database is what failed,
    each of those fails again, and the visitor gets the server's bare error
    instead of this page. So the user is settled first.
    """
    _settle_the_user()
    return render_template("errors/500.html")


def _go_back_url() -> str:
    """The page that sent this request, if it is on this site; otherwise the way on from an error page."""
    referrer = request.referrer or ""
    if referrer and url_has_allowed_host_and_scheme(referrer, allowed_hosts={request.host}):
        return referrer
    if current_user.is_authenticated:
        return url_for("backoffice.dashboard")
    return url_for("main.index")


def register_error_handlers(app: Flask) -> None:
    """Register error handlers for common HTTP errors.

    The pages in templates/errors/ are on the public layout, as whoever meets
    one may not be signed in.
    """
    from .blueprints.registration import is_registration_path  # noqa: PLC0415

    @app.errorhandler(404)
    def not_found(error: HTTPException) -> tuple[str, int]:
        """Handle 404 Not Found errors.

        A missing page at a registration address gets the registration pages'
        own page, in their GOV.UK look: its visitor has only seen that look.
        Decided here by the path, not by the registration blueprint's own
        handler, which would never see an address that matches no route,
        such as /register/<slug>/ with a trailing slash.
        """
        if is_registration_path(request.path):
            return render_template("register/not_found.html"), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def internal_error(error: HTTPException) -> tuple[str, int]:
        """Handle 500 Internal Server errors, with a page that needs no database."""
        app.logger.error(f"Server Error: {error}")
        return render_server_error_page(), 500

    @app.errorhandler(403)
    def forbidden(error: HTTPException) -> tuple[str, int]:
        """Handle 403 Forbidden errors."""
        return render_template("errors/403.html"), 403

    @app.errorhandler(413)
    def request_entity_too_large(error: HTTPException) -> tuple[str, int]:
        """Handle 413 Request Entity Too Large errors (file upload size limit).

        The page names MAX_CONTENT_LENGTH, the limit that sends a 413, in
        megabytes. Its Go back button returns to the page the upload came
        from, when the browser says which and it is on this site.
        """
        return (
            render_template(
                "errors/413.html",
                max_upload_mb=app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024),
                go_back_url=_go_back_url(),
            ),
            413,
        )

    @app.errorhandler(CSRFError)
    def csrf_error(error: HTTPException) -> tuple[str, int]:
        """Handle expired or invalid CSRF tokens with a friendly page."""
        return render_template("errors/400.html"), 400


def register_before_request_handlers(app: Flask) -> None:
    """Register before request handlers."""

    @app.before_request
    def set_csp_nonce() -> None:
        """Generate and store CSP nonce for this request."""
        g.csp_nonce = generate_csp_nonce()

    @app.before_request
    def add_context_for_structlog() -> None:
        """
        Add items to structlog for this request:
        - the request path
        - a UUID for this request - so we can find all log messages for a request easily
        - the origin of the request
        - the id of the user whose session it is, if there is one

        Idea from https://www.structlog.org/en/25.5.0/contextvars.html#example-flask-and-thread-local-data
        """
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            view=request.path,
            request_id=str(uuid.uuid4()),
            peer=request.access_route[0],
        )
        user_id = bootstrap.signed_in_user_id()
        if user_id is not None:
            structlog.contextvars.bind_contextvars(user_id=str(user_id))

    @app.before_request
    def log_request_started() -> None:
        """Log the start of every request.

        A request that hangs (and gets its worker killed) leaves this line
        with no matching request_finished, identifying the stuck URL - the
        gunicorn timeout messages themselves carry stale context from the
        previous request on that worker, so they cannot be trusted for this.
        """
        g.request_started_at = time.monotonic()
        logger.info("request_started", method=request.method)


def get_secure_headers(config: Config) -> Secure:
    secure_headers = Secure(
        cache=headers.CacheControl().no_store(),
        coop=headers.CrossOriginOpenerPolicy().same_origin(),
        csp=headers
        .ContentSecurityPolicy()
        .default_src("'self'")
        .script_src(
            "'self'",
            "'nonce-NONCE_PLACEHOLDER'",
            "'strict-dynamic'",
            "https://cdn.jsdelivr.net",
            # Cloudflare Turnstile bot check on the signup form (no cookies in
            # non-pre-clearance mode) - see docs/bot-protection.md.
            "https://challenges.cloudflare.com",
        )
        .style_src("'self'", "'unsafe-inline'", "https://cdn.jsdelivr.net", "https://fonts.googleapis.com")
        .font_src("'self'", "https://cdn.jsdelivr.net", "https://fonts.gstatic.com")
        .img_src("'self'", "data:")
        # frame-src allows exactly two third-party hosts. YouTube's privacy-enhanced
        # domain sets no cookies until playback, which keeps us within the
        # no-consent-banner position in docs/personal-data.md. Turnstile renders its
        # challenge in an iframe and sets no cookies without pre-clearance.
        .frame_src("'self'", "https://www.youtube-nocookie.com", "https://challenges.cloudflare.com")
        .frame_ancestors("'none'")
        .form_action("'self'", "https://accounts.google.com", "https://login.microsoftonline.com")
        .base_uri("'self'")
        .object_src("'none'"),
        permissions=headers.PermissionsPolicy().geolocation().microphone().camera(),
        referrer=headers.ReferrerPolicy().strict_origin_when_cross_origin(),
        server=headers.Server().set(""),
        xcto=headers.XContentTypeOptions().nosniff(),
        xfo=headers.XFrameOptions().deny(),
    )
    # for local dev, we skip some headers. But for production we include them
    if not config.get("DEBUG", False):
        secure_headers.headers_list.append(headers.StrictTransportSecurity().max_age(31536000))
    return secure_headers


PUBLIC_IMMUTABLE_ASSET_ENDPOINTS = frozenset({
    "registration.serve_registration_image",
    "registration.serve_registration_document",
})


def _is_public_immutable_asset() -> bool:
    """True for a public, content-addressed asset response.

    Either the endpoint is always one, or the view decided this response is one
    by setting ``g.public_immutable_asset`` (an image served by id is public only
    once its assembly has a publicly loadable page).
    """
    return request.endpoint in PUBLIC_IMMUTABLE_ASSET_ENDPOINTS or bool(g.get("public_immutable_asset"))


# Endpoints that the backoffice embeds in a same-origin iframe. The global policy is
# frame-ancestors 'none' / X-Frame-Options DENY; these endpoints relax it to
# same-origin only — they must never become framable cross-origin.
SAME_ORIGIN_FRAMEABLE_ENDPOINTS = frozenset({"backoffice_registration.preview_registration_form"})


def register_after_request_handlers(app: Flask) -> None:
    """Register after request handlers."""

    secure_headers = get_secure_headers(app.config)

    # after_request handlers run in reverse registration order, so registering
    # this first means it runs last, timing as much of the request as possible.
    @app.after_request
    def log_request_finished(response: Response) -> Response:
        """Log completion and duration of every request (pairs with request_started)."""
        started_at = g.pop("request_started_at", None)
        if started_at is not None:
            duration_ms = round((time.monotonic() - started_at) * 1000, 1)
            logger.info("request_finished", status=response.status_code, duration_ms=duration_ms)
        return response

    @app.after_request
    def add_cache_headers_for_authenticated_users(response: Response) -> Response:
        """
        Add no-cache headers for authenticated users to prevent browser caching of sensitive pages.

        This prevents browsers from caching pages that contain user-specific or sensitive information
        when a user is logged in. Public pages (when not logged in) can still be cached normally.
        """
        # Public content-addressed assets are immutable and safe to cache regardless of auth.
        if _is_public_immutable_asset():
            return response
        # Check if user is authenticated
        if current_user.is_authenticated:
            # Add comprehensive no-cache headers
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"

        return response

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        """
        Add security headers to the response, replacing CSP nonce placeholder with actual nonce.
        """
        secure_headers.set_headers(response)

        # The global policy is Cache-Control: no-store. Content-addressed public assets
        # carry their content hash in the URL, so they are safe to cache immutably.
        if _is_public_immutable_asset():
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"

        # Same-origin-framable endpoints relax the global no-framing policy just enough
        # for the backoffice to embed them (registration form preview).
        if request.endpoint in SAME_ORIGIN_FRAMEABLE_ENDPOINTS:
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            # set_headers() above always emits the CSP, so the header is present.
            response.headers["Content-Security-Policy"] = response.headers["Content-Security-Policy"].replace(
                "frame-ancestors 'none'", "frame-ancestors 'self'"
            )

        # Replace nonce placeholder with actual nonce for this request
        nonce = g.get("csp_nonce", "")
        if nonce and "Content-Security-Policy" in response.headers:
            response.headers["Content-Security-Policy"] = response.headers["Content-Security-Policy"].replace(
                "NONCE_PLACEHOLDER", nonce
            )

        return response
