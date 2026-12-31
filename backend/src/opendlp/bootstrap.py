import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from flask import Flask, current_app, has_app_context, has_request_context, session
from sqlalchemy.orm import sessionmaker

from opendlp import config
from opendlp.adapters import database
from opendlp.adapters.email import ConsoleEmailAdapter, EmailAdapter, SMTPEmailAdapter
from opendlp.adapters.sortition_algorithms import (
    CSVGSheetSourceFactory,
    GoogleSheetSourceFactory,
    GSheetSourceFactory,
)
from opendlp.adapters.template_renderer import FlaskTemplateRenderer, TemplateRenderer
from opendlp.adapters.url_generator import FlaskURLGenerator, URLGenerator
from opendlp.config import SMTPEmailCfg, get_config, get_db_uri
from opendlp.domain.activity_log import Actor
from opendlp.domain.users import split_session_id
from opendlp.service_layer import handlers, unit_of_work
from opendlp.service_layer.task_runner import TaskRunner

if TYPE_CHECKING:
    from opendlp.service_layer.unit_of_work_events import EventHandlers

_session_factory_cache: dict[str, sessionmaker] = {}

# The process's TaskRunner, built on first use. Kept in a dict so it can be
# replaced without a global statement.
_task_runner: dict[str, TaskRunner] = {}


def bootstrap_session_factory(
    start_orm: bool = True,
    session_factory: sessionmaker | None = None,
) -> sessionmaker:
    if start_orm:
        database.start_mappers()

    if session_factory is None:
        db_uri = get_db_uri()
        cached = _session_factory_cache.get(db_uri)
        if cached is None:
            cached = database.create_session_factory(db_uri)
            _session_factory_cache[db_uri] = cached
        session_factory = cached

    return session_factory


def dispose_cached_engines() -> None:
    """Dispose all engines cached by ``bootstrap_session_factory`` and clear the cache.

    Call this from post-fork hooks (Celery ``worker_process_init``, gunicorn
    ``post_fork``). SQLAlchemy connection pools must not be shared across a
    fork: the child inherits the parent's open file descriptors, so parent
    and children would race on the same TCP sockets. After disposal each
    child rebuilds its own pool on first use.
    """
    for factory in _session_factory_cache.values():
        factory.kw["bind"].dispose()
    _session_factory_cache.clear()


def bootstrap(
    start_orm: bool = True,
    uow: unit_of_work.AbstractUnitOfWork | None = None,
    session_factory: sessionmaker | None = None,
) -> unit_of_work.AbstractUnitOfWork:
    session_factory = bootstrap_session_factory(start_orm, session_factory)

    if uow is None:
        uow = unit_of_work.SqlAlchemyUnitOfWork(session_factory, event_handlers=default_event_handlers())

    return uow


def get_task_runner() -> TaskRunner:
    """The TaskRunner that entrypoints pass to the services: Celery, unless set_task_runner() chose another."""
    runner = _task_runner.get("runner")
    if runner is None:
        # Imported here because the Celery runner imports the tasks, and the
        # tasks import this module.
        from opendlp.entrypoints.celery.runner import CeleryTaskRunner  # noqa: PLC0415

        runner = _task_runner["runner"] = CeleryTaskRunner()
    return runner


def set_task_runner(runner: TaskRunner | None) -> None:
    """Make get_task_runner() return ``runner`` for the rest of the process. None goes back to Celery.

    Tests install a fake here, so every service, route and event handler in the
    test reaches the same one.
    """
    _task_runner.pop("runner", None)
    if runner is not None:
        _task_runner["runner"] = runner


def default_event_handlers() -> EventHandlers:
    """The application's event handlers, with their adapters supplied."""
    return handlers.build_event_handlers(get_task_runner())


UowFactory = Callable[[], unit_of_work.AbstractUnitOfWork]


def default_uow_factory() -> unit_of_work.AbstractUnitOfWork:
    """Production UnitOfWork factory: a SqlAlchemyUnitOfWork over the cached session factory."""
    return unit_of_work.SqlAlchemyUnitOfWork(bootstrap_session_factory(), event_handlers=default_event_handlers())


def get_flask_uow() -> unit_of_work.AbstractUnitOfWork:
    """Return a UnitOfWork for the current request, using the app-configured factory.

    The work is put down to whoever is signed in, if anyone is; a public form
    calls ``uow.act_as()`` itself.

    Must be called within a Flask application context. The factory is registered
    on the app by ``create_app`` (``app.extensions["uow_factory"]``); tests can
    inject a fake factory there. CLI and Celery code run outside an app context
    and must keep using ``bootstrap()`` with an explicit ``session_factory``.
    """
    factory: UowFactory = current_app.extensions.get("uow_factory", default_uow_factory)
    uow = factory()
    user_id = signed_in_user_id()
    if user_id is not None:
        uow.act_as(Actor.user(user_id))
    return uow


def signed_in_user_id() -> uuid.UUID | None:
    """The id of whoever's session this request belongs to, without loading them.

    flask-login's ``current_user`` cannot be asked instead: it loads the user
    through ``get_flask_uow()``. This says whose session it is, not that the
    session is still good, so it is for recording who did something and never
    for deciding what they may do.
    """
    if not has_request_context():
        return None
    session_id = split_session_id(session.get("_user_id") or "")
    return session_id[0] if session_id else None


def get_flask_uow_factory() -> UowFactory:
    """Return the app-configured UnitOfWork factory itself.

    For callers that need to create multiple UnitOfWork instances or pass the
    factory down into a service. Must be called within a Flask application context.
    """
    factory: UowFactory = current_app.extensions.get("uow_factory", default_uow_factory)
    return factory


def get_gsheet_source_factory() -> GSheetSourceFactory:
    """The data-source factory that entrypoints pass to the Google Sheets services.

    The assembly's Google Sheet, unless USE_CSV_DATA_SOURCE is set: then the CSV
    files in CSV_TEST_DATA_DIR. The BDD tests set it on the server and worker
    they start, which run in their own processes.
    """
    if not config.use_csv_data_source_for_testing():
        return GoogleSheetSourceFactory()
    return CSVGSheetSourceFactory(
        csv_dir=config.get_csv_test_data_dir(),
        output_dir=Path(tempfile.gettempdir()) / "opendlp_selection_output",
    )


def get_email_adapter() -> EmailAdapter:
    """Get the email adapter for the current request or process.

    Inside a Flask app context this calls the app's ``email_adapter_factory``,
    which ``create_app`` sets to ``email_adapter_from_config`` and tests replace
    with a fake. Outside one (CLI commands, Celery tasks) it builds the adapter
    from configuration directly.
    """
    if has_app_context():
        factory: Callable[[], EmailAdapter] = current_app.extensions["email_adapter_factory"]
        return factory()
    return email_adapter_from_config()


def email_adapter_from_config() -> EmailAdapter:
    """Build the email adapter that EMAIL_ADAPTER names.

    Returns:
        EmailAdapter instance (ConsoleEmailAdapter or SMTPEmailAdapter)

    Raises:
        ValueError: If email adapter type is unknown
    """
    app_config = get_config()
    adapter_type = app_config.EMAIL_ADAPTER.lower().strip()

    if adapter_type == "console":
        return ConsoleEmailAdapter()

    if adapter_type == "smtp":
        smtp_config = SMTPEmailCfg.from_env()
        return SMTPEmailAdapter(
            host=smtp_config.host,
            port=smtp_config.port,
            username=smtp_config.username,
            password=smtp_config.password,
            use_tls=smtp_config.use_tls,
            default_from_email=smtp_config.from_email,
            default_from_name=smtp_config.from_name,
        )

    raise ValueError(f"Unknown email adapter type: '{adapter_type}'. Valid options are: 'console', 'smtp'")


def get_template_renderer(app: Flask) -> TemplateRenderer:
    """Get the template renderer for the Flask application.

    Args:
        app: Flask application instance

    Returns:
        TemplateRenderer instance (FlaskTemplateRenderer)
    """
    return FlaskTemplateRenderer(app)


def get_url_generator(app: Flask) -> URLGenerator:
    """Get the URL generator for the Flask application.

    Args:
        app: Flask application instance

    Returns:
        URLGenerator instance (FlaskURLGenerator)
    """
    return FlaskURLGenerator(app)
