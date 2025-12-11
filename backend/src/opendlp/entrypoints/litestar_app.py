"""ABOUTME: Litestar application factory with configuration, controllers, and error handling
ABOUTME: Creates and configures Litestar app instance with all necessary plugins and routes"""

from pathlib import Path

from litestar import Litestar
from litestar.contrib.jinja import JinjaTemplateEngine
from litestar.plugins.htmx import HTMXPlugin
from litestar.static_files import create_static_files_router
from litestar.template.config import TemplateConfig

import opendlp.logging
from opendlp import config
from opendlp.entrypoints.controllers.admin import AdminController
from opendlp.entrypoints.controllers.auth import AuthController
from opendlp.entrypoints.controllers.gsheets import GsheetsController
from opendlp.entrypoints.controllers.health import HealthController
from opendlp.entrypoints.controllers.main import MainController
from opendlp.entrypoints.controllers.profile import ProfileController
from opendlp.entrypoints.litestar_auth import create_session_auth_config
from opendlp.entrypoints.litestar_middleware import create_middleware_config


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

    # Template configuration
    template_config = TemplateConfig(
        directory=Path(config.get_templates_path()),
        engine=JinjaTemplateEngine,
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
        debug=flask_config.DEBUG,
    )

    if app.logger:
        app.logger.info("OpenDLP application startup")

    return app
