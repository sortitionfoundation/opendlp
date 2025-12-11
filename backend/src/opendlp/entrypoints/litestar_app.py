"""ABOUTME: Litestar application factory with configuration, controllers, and error handling
ABOUTME: Creates and configures Litestar app instance with all necessary plugins and routes"""

from pathlib import Path

from babel.support import Translations
from jinja2 import Environment
from litestar import Litestar
from litestar.contrib.jinja import JinjaTemplateEngine
from litestar.exceptions import NotAuthorizedException, NotFoundException, PermissionDeniedException
from litestar.plugins.htmx import HTMXPlugin
from litestar.static_files import create_static_files_router
from litestar.template.config import TemplateConfig

import opendlp.logging
from opendlp import config
from opendlp.entrypoints.context_processors import static_versioning_context_processor
from opendlp.entrypoints.controllers.admin import AdminController
from opendlp.entrypoints.controllers.auth import AuthController
from opendlp.entrypoints.controllers.gsheets import GsheetsController
from opendlp.entrypoints.controllers.health import HealthController
from opendlp.entrypoints.controllers.main import MainController
from opendlp.entrypoints.controllers.profile import ProfileController
from opendlp.entrypoints.litestar_auth import create_session_auth_config
from opendlp.entrypoints.litestar_exceptions import (
    forbidden_handler,
    internal_server_error_handler,
    not_authorized_handler,
    not_found_handler,
)
from opendlp.entrypoints.litestar_middleware import create_middleware_config


def configure_jinja_env(engine_instance: JinjaTemplateEngine) -> None:
    """
    Configure Jinja2 environment with Babel extensions for i18n support and global context.

    Args:
        engine_instance: The Jinja2 template engine instance
    """
    env: Environment = engine_instance.engine

    # Add Babel extensions for i18n
    env.add_extension("jinja2.ext.i18n")

    # Load translations for default locale
    # In production, we should support multiple locales and select based on user preference
    locale_dir = config.get_config().BABEL_TRANSLATION_DIRECTORIES
    locale = "en"  # Default locale

    translations_path = Path(locale_dir) / locale / "LC_MESSAGES" / "messages.mo"
    if translations_path.exists():
        translations = Translations.load(dirname=locale_dir, locales=[locale])
        env.install_gettext_translations(translations)  # type: ignore[attr-defined]
    else:
        # Install null translations if no translation files exist
        env.install_null_translations()  # type: ignore[attr-defined]

    # Add global context variables for all templates
    # This replaces Flask's context processors
    context_vars = static_versioning_context_processor()
    env.globals.update(context_vars)

    # Override url_for to handle Flask-style static file references
    # This is a compatibility shim for migrating from Flask templates
    original_url_for = env.globals.get("url_for")

    def url_for_compat(name: str, **kwargs: str) -> str:
        """Flask-compatible url_for that handles 'static' specially."""
        if name == "static":
            # Handle static files: url_for('static', filename='css/app.css')
            filename = kwargs.get("filename", "")
            # Remove query params like 'v' for cache busting - handle separately
            return f"/static/{filename}"
        # For non-static routes, use Litestar's url_for
        if original_url_for and callable(original_url_for):
            # Litestar's url_for expects route_name as keyword arg
            return original_url_for(route_name=name, **kwargs)  # type: ignore[no-any-return]
        # Fallback: construct path from route name
        return f"/{name.replace('.', '/')}"

    env.globals["url_for"] = url_for_compat


def create_app(config_name: str = "") -> Litestar:
    """
    Litestar application factory.

    Args:
        config_name: Configuration name (development, testing, production)

    Returns:
        Configured Litestar application instance
    """
    opendlp.logging.logging_setup(config.get_log_level())

    # Load configuration
    flask_config = config.get_config(config_name)

    # Template configuration with Babel i18n support
    # Context variables are added as Jinja2 globals in configure_jinja_env
    template_config = TemplateConfig(
        directory=Path(config.get_templates_path()),
        engine=JinjaTemplateEngine,
        engine_callback=configure_jinja_env,
    )

    # Static files router
    static_router = create_static_files_router(
        path="/static",
        directories=[Path(config.get_static_path())],
    )

    # Authentication configuration
    session_auth = create_session_auth_config(flask_config)

    # Middleware configuration
    # Includes structlog context and cache control for authenticated users
    custom_middleware = create_middleware_config()

    # Exception handlers for custom error pages and auth redirects
    exception_handlers = {
        NotAuthorizedException: not_authorized_handler,
        NotFoundException: not_found_handler,
        PermissionDeniedException: forbidden_handler,
        Exception: internal_server_error_handler,
    }

    # Build app
    # Note: Litestar natively supports X-Forwarded-* headers from reverse proxies
    # No additional configuration needed (equivalent to Flask's ProxyFix)
    app = Litestar(
        route_handlers=[
            AuthController,
            MainController,
            AdminController,
            ProfileController,
            GsheetsController,
            HealthController,
            static_router,
        ],
        plugins=[HTMXPlugin()],
        template_config=template_config,
        middleware=[session_auth.middleware, *custom_middleware],
        exception_handlers=exception_handlers,  # type: ignore[arg-type]
        debug=flask_config.DEBUG,
    )

    if app.logger:
        app.logger.info("OpenDLP application startup")

    return app
