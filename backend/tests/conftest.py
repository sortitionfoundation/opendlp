"""ABOUTME: Pytest configuration and fixtures for OpenDLP tests
ABOUTME: Provides test fixtures and configuration for unit, integration, and e2e tests"""

import io
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
import redis
import structlog
from click.testing import CliRunner
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from tenacity import Retrying, retry, stop_after_delay
from werkzeug.security import generate_password_hash

from opendlp import bootstrap
from opendlp.adapters import database, orm
from opendlp.config import PostgresCfg, RedisCfg, get_api_url
from opendlp.domain.activity_log import Actor
from opendlp.entrypoints import context_processors
from opendlp.feature_flags import reload_flags
from opendlp.logging import pre_chain
from opendlp.service_layer import security, totp_service
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from tests.activity_guard import ActivityGuard, watching_for_unlogged_changes
from tests.fakes import BlockingTaskRunner, FakeEmailAdapter, FakeUnitOfWork, RecordingTaskRunner, uow_factory_over

# the plugins have to be defined at the top level, even though they only apply to the BDD tests.
# https://daobook.github.io/pytest/how-to/writing_plugins.html#requiring-loading-plugins-in-a-test-module-or-conftest-file
pytest_plugins = [
    "tests.bdd.shared.ui_shared",
    "tests.bdd.shared.email_confirmation_steps",
]

# Directories whose tests run against real infrastructure. The infra markers are
# applied automatically by directory (pytest_collection_modifyitems) so that
# `pytest -m "not requires_db"` runs the fast tier (unit + component) without
# editing every test file.
_REQUIRES_DB_DIRS = ("/tests/e2e/", "/tests/integration/", "/tests/contract/", "/tests/bdd/")
_REQUIRES_REDIS_DIRS = ("/tests/e2e/", "/tests/bdd/")

# A disguised route test patches a blueprint's UnitOfWork seam to fake out a
# route while driving the Flask app. Such tests belong in tests/component/ on the
# real fake-backed seam, not in tests/unit/.
_DISGUISED_ROUTE_TEST = re.compile(r"blueprints\.[\w.]*get_flask_uow")

# Boundaries that have a fake, and the ways of faking them by hand that the fake
# replaces. Each pattern is a regex over the test file's source, paired with
# what to use instead. Like the disguised-route check, a regex over source is
# crude: it misses a patch built from a variable and catches a commented-out
# line. It has still been worth having.
_HAND_ROLLED_FAKES = (
    (
        re.compile(r"(patch|setattr)\([^)]*get_email_adapter"),
        "patches get_email_adapter - use the email_outbox fixture (tests/conftest.py)",
    ),
    (
        re.compile(r"\.send_email\.(return_value|side_effect|assert_\w+|call_args|called)\b|Mock\(spec=EmailAdapter"),
        "mocks an email adapter - use FakeEmailAdapter, or the email_outbox fixture in a Flask test",
    ),
    (
        re.compile(r"(patch|setattr)(\.object)?\([^)]*\b(delay|apply_async)\b"),
        "patches a Celery dispatch - assert on task_runner.submitted (the task_runner fixture)",
    ),
    (
        re.compile(r"(patch|setattr)(\.object)?\([^)]*\b(AsyncResult|revoke)\b"),
        "patches a Celery result or revoke - use task_runner.finish/fail/set_state and task_runner.revoked",
    ),
    (
        re.compile(r"(patch|setattr)(\.object)?\([^)]*\bupdate_state\b"),
        "patches update_state - no task calls it: a task reports progress through its SelectionRunRecord",
    ),
)
# Test files that must reach the real boundary, so may do what the patterns
# forbid: the adapters' own tests.
_HAND_ROLLED_FAKES_ALLOWED = frozenset({
    # CeleryTaskRunner is the adapter over apply_async, AsyncResult and revoke.
    "/tests/unit/test_celery_task_runner.py",
})


def pytest_collection_modifyitems(config, items):
    """Auto-apply infra markers by directory and enforce test placement."""
    placement_errors = []
    fake_errors = []
    source_cache: dict[str, str] = {}
    for item in items:
        path = str(item.path)
        if any(directory in path for directory in _REQUIRES_DB_DIRS):
            item.add_marker(pytest.mark.requires_db)
        if any(directory in path for directory in _REQUIRES_REDIS_DIRS):
            item.add_marker(pytest.mark.requires_redis)

        source = source_cache.get(path)
        if source is None:
            source = item.path.read_text()
            source_cache[path] = source
            if not path.endswith(tuple(_HAND_ROLLED_FAKES_ALLOWED)):
                fake_errors.extend(
                    f"{path}: {message}" for pattern, message in _HAND_ROLLED_FAKES if pattern.search(source)
                )
        if "/tests/unit/" in path and _DISGUISED_ROUTE_TEST.search(source):
            placement_errors.append(
                f"{path}: patches a blueprint's get_flask_uow — this is a disguised route "
                "test and belongs in tests/component/, not tests/unit/"
            )
        if "/tests/component/" in path and item.get_closest_marker("db_semantics"):
            placement_errors.append(
                f"{path}: marked db_semantics but lives in tests/component/ — db_semantics tests "
                "exercise the real database and must live in tests/e2e/ or tests/integration/"
            )

    if placement_errors:
        raise pytest.UsageError("Test placement errors:\n" + "\n".join(sorted(set(placement_errors))))
    if fake_errors:
        raise pytest.UsageError(
            "Test double errors (see Mocking Policy in docs/testing.md):\n" + "\n".join(sorted(fake_errors))
        )


@pytest.fixture(autouse=True)
def reset_logging_handlers():
    """Reset sortition_algorithms logging handlers to avoid database writes in unit tests.

    This prevents SelectionRunRecordHandler from persisting across tests when it's
    set up by Celery tasks that call _set_up_celery_logging().
    """
    # Get the sortition_algorithms user logger
    user_logger = logging.getLogger("sortition_algorithms_user")
    # Store original handlers
    original_handlers = user_logger.handlers.copy()
    # Clear handlers to prevent SelectionRunRecordHandler from being used
    user_logger.handlers.clear()
    user_logger.addHandler(logging.NullHandler())
    yield
    # Restore original handlers
    user_logger.handlers = original_handlers


# Environment variables that change how the app behaves, and so must not reach a
# test from a developer's .env file. `.env` is merged into os.environ at import of
# opendlp.config, long before any fixture runs, so without this a green CI run
# says nothing about whether the suite passes on someone's machine.
#
# tests/unit/test_env_scrub.py reads every environment variable the application
# consults and fails if one is on neither this list nor ENV_KEYS_TESTS_MAY_INHERIT,
# so a new setting cannot quietly reintroduce the leak.
LEAKY_ENV_PREFIXES = (
    "BABEL_",
    "EMAIL_",
    "HELP_SITE_",
    "LOGIN_RATE_LIMIT_",
    "MAX_",
    "MONITOR_",
    "OAUTH_",
    "REGISTRATION_",
    "SIGNUP_RATE_LIMIT_",
    "SITE_BANNER_",
    "SMTP_",
    "TURNSTILE_",
)
LEAKY_ENV_KEYS = (
    "ALLOW_RESET_DB",
    "APPLICATION_ROOT",
    "APPLICATION_URL",
    "DATA_AGREEMENT_VERSION",
    "DEBUG",
    "GOOGLE_AUTH_JSON_PATH",
    "HELP_SITE_TERMS",
    "INVITE_EXPIRY_HOURS",
    "KNOWLEDGE_HUB_URL",
    "LOG_ALL_REQUESTS",
    "LOG_LEVEL",
    "OPENDLP_LOCALE",
    "SECRET_KEY",
    "SERVER_NAME",
    "SOLVER_BACKEND",
    "SUPPORTED_LANGUAGES",
    "SUPPORT_EMAIL",
    "TASK_TIMEOUT_HOURS",
    "TERMS_VERSION",
    "TOTP_ENCRYPTION_KEY",
    "USE_CSV_DATA_SOURCE",
)
FEATURE_FLAG_PREFIX = "FF_"
SCRUBBED_ENV_PREFIXES = (FEATURE_FLAG_PREFIX, *LEAKY_ENV_PREFIXES)

# Variables a test may safely take from .env: where the infrastructure lives, and
# the tooling's own. FLASK_ENV is here because the fixture sets it explicitly.
ENV_KEYS_TESTS_MAY_INHERIT = (
    "API_HOST",
    "CSV_TEST_DATA_DIR",
    # Inherited on purpose. It only turns on SQLAlchemy's statement logging, so it
    # cannot change a result - and being able to set DB_ECHO in .env and watch the
    # SQL a failing test emits is worth more than the noise it adds when it is on.
    "DB_ECHO",
    "DB_HOST",
    "DB_NAME",
    "DB_PASSWORD",
    "DB_PORT",
    "DB_URI",
    "DB_USER",
    "FLASK_ENV",
    "GITHUB_WORKSPACE",
    "PROJECT_ROOT",
    "PYTEST_XDIST_WORKER",
    "REDIS_DB",
    "REDIS_HOST",
    "REDIS_PORT",
)

# Flags the suite wants on whatever .env says. Applied after the scrub, and set
# rather than defaulted, so a developer's .env cannot win. There are none at
# present; a flag the whole suite needs goes here.
TEST_FEATURE_FLAGS: dict[str, str] = {}


def _leaky_env_keys() -> list[str]:
    """Every currently-set variable a test must not inherit from .env."""
    return [key for key in os.environ if key.startswith(SCRUBBED_ENV_PREFIXES) or key in LEAKY_ENV_KEYS]


@pytest.fixture(autouse=True)
def set_test_env():
    """Give every test the same environment, whatever the developer's .env holds.

    Feature flags are set to "false"; everything else is deleted. Two different
    reasons for the two treatments:

    * the BDD suite starts Flask as a subprocess that inherits this environment
      and then calls load_dotenv(), which does not override a key that is already
      set - so a deleted flag comes straight back from .env, while "false" sticks;
    * for everything else "not set" is the state the config tests assert the
      documented defaults against, so deleting is what restores them.

    Tests that want a flag on set it and call reload_flags() themselves.
    """
    scrubbed = _leaky_env_keys()
    original = {key: os.environ.get(key) for key in (*scrubbed, *TEST_FEATURE_FLAGS, "FLASK_ENV")}

    os.environ["FLASK_ENV"] = "testing"
    for key in scrubbed:
        if key.startswith(FEATURE_FLAG_PREFIX):
            os.environ[key] = "false"
        else:
            del os.environ[key]
    os.environ.update(TEST_FEATURE_FLAGS)
    reload_flags()

    yield

    for key, original_value in original.items():
        if original_value is None:
            os.environ.pop(key, None)
        else:  # pragma: no cover
            os.environ[key] = original_value
    reload_flags()


@pytest.fixture
def terms_published(monkeypatch):
    """Sign-up asks for the Terms and Conditions: HELP_SITE_TERMS points at a page.

    Without it, as in the default test environment, there are no terms yet and
    sign-up asks for the data agreement alone. The help site URLs are cached, so
    they are read again before and after.
    """
    monkeypatch.setenv("HELP_SITE_TERMS", "https://docs.democraticlottery.org/data-and-legal/terms/")
    context_processors.get_help_site_urls.cache_clear()
    yield
    context_processors.get_help_site_urls.cache_clear()


@pytest.fixture
def clear_env_vars():
    """Fixture to temporarily set environment variables for testing."""
    original_vars = {}

    def _set_env_vars(*args):
        for key in args:
            original_vars[key] = os.environ.get(key)
            os.environ.pop(key, None)

    yield _set_env_vars

    # Restore original environment variables
    for key, value in original_vars.items():
        if value is not None:  # pragma: no cover
            os.environ[key] = value


@pytest.fixture
def temp_env_vars():
    """Fixture to temporarily set environment variables for testing."""
    original_vars = {}

    def _set_env_vars(**kwargs):
        for key, value in kwargs.items():
            original_vars[key] = os.environ.get(key)
            os.environ[key] = value

    yield _set_env_vars

    # Restore original environment variables
    for key, value in original_vars.items():
        if value is not None:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)


@pytest.fixture
def cli_with_session_factory(postgres_session_factory):
    """Fixture that provides a Click runner with test session factory in context."""

    def _invoke_cli_with_context(cli_command, args, input=None):  # noqa: A002 - matches CliRunner.invoke
        """Helper to invoke CLI commands with test session factory in context.

        `input` is what the operator types at any prompt, e.g. "y\\n".
        """
        runner = CliRunner()

        # Create context object with our test session factory
        ctx_obj = {"session_factory": postgres_session_factory}

        # Invoke with the context object
        return runner.invoke(cli_command, args, obj=ctx_obj, input=input)

    return _invoke_cli_with_context


#: How long a test-database statement waits for a lock before giving up. Long
#: enough that a slow-but-healthy statement is unaffected, short enough that a
#: deadlocked run fails while you are still watching it.
LOCK_TIMEOUT_MS = 30_000


def _get_worker_db_name(worker_id: str) -> str:
    """Return a database name unique to each xdist worker."""
    if worker_id == "master":
        return "opendlp"  # not running under xdist
    return f"opendlp_test_{worker_id}"  # e.g. opendlp_test_gw0


@pytest.fixture(scope="session")
def _worker_database(worker_id):
    """Create a per-worker database for xdist parallel execution."""
    db_name = _get_worker_db_name(worker_id)
    if db_name == "opendlp":
        yield db_name
        return

    # Connect to the default 'opendlp' database to issue CREATE DATABASE
    admin_cfg = PostgresCfg.from_env()
    admin_cfg.port = 54322
    admin_engine = create_engine(
        admin_cfg.to_url(),
        isolation_level="AUTOCOMMIT",  # CREATE DATABASE can't run inside a transaction
    )
    with admin_engine.connect() as conn:
        result = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": db_name},
        )
        if not result.fetchone():
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    admin_engine.dispose()

    yield db_name

    # Teardown: drop the worker database
    admin_engine = create_engine(
        admin_cfg.to_url(),
        isolation_level="AUTOCOMMIT",
    )
    with admin_engine.connect() as conn:
        # db_name is safe: only values from _get_worker_db_name (opendlp_test_gw<N>)
        conn.execute(
            text(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "  # noqa: S608
                f"WHERE datname = '{db_name}' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    admin_engine.dispose()


@pytest.fixture(scope="session")
def worker_db_url(_worker_database):
    """Full PostgreSQL URL for this worker's database."""
    postgres_cfg = PostgresCfg.from_env()
    postgres_cfg.port = 54322
    postgres_cfg.db_name = _worker_database
    return postgres_cfg.to_url()


@pytest.fixture(scope="session")
def postgres_engine(_worker_database):
    """Create a test database engine using PostgreSQL."""
    postgres_cfg = PostgresCfg.from_env()
    postgres_cfg.port = 54322
    postgres_cfg.db_name = _worker_database
    engine = create_engine(
        postgres_cfg.to_url(),
        echo=False,
        isolation_level="SERIALIZABLE",
        pool_size=2,
        max_overflow=3,
        # A session leaked by the code under test sits `idle in transaction`
        # holding row/table locks. Without a timeout, anything needing a
        # conflicting lock (notably DROP TABLE at teardown) waits forever and
        # pytest hangs with no output. Fail loudly instead.
        connect_args={"options": f"-c lock_timeout={LOCK_TIMEOUT_MS}"},
    )
    wait_for_postgres_to_come_up(engine)

    yield engine

    engine.dispose()


@pytest.fixture(scope="session")
def _postgres_tables(postgres_engine, worker_id):
    """Create tables once for the entire test session."""
    orm.metadata.create_all(postgres_engine)
    database.start_mappers()
    yield
    database.clear_mappers()
    if worker_id == "master":
        orm.metadata.drop_all(postgres_engine)
    # Under xdist each worker owns a whole database that `_worker_database`
    # drops next, after terminating any backend still connected to it. Dropping
    # the tables first is redundant, and it blocks on locks that the wholesale
    # DROP DATABASE does not have to wait for.


def _delete_all_test_data(session_factory):
    """Delete all data from all tables, respecting foreign key constraints.

    When adding a new table to the ORM, add a corresponding delete statement
    here. Tables must be deleted in dependency order: child tables before
    parent tables, so that foreign key constraints are satisfied.
    """
    session = session_factory()
    try:
        # Child tables (no other table references these)
        session.execute(orm.totp_verification_attempts.delete())
        session.execute(orm.two_factor_audit_log.delete())
        session.execute(orm.user_backup_codes.delete())
        session.execute(orm.email_confirmation_tokens.delete())
        session.execute(orm.password_reset_tokens.delete())
        session.execute(orm.activity_log_entries.delete())
        session.execute(orm.selection_run_records.delete())
        session.execute(orm.respondent_email_send_records.delete())
        session.execute(orm.respondents.delete())
        session.execute(orm.invited_addresses.delete())
        session.execute(orm.address_check_settings.delete())
        session.execute(orm.respondent_field_mapping_entries.delete())
        session.execute(orm.registration_content_blocks.delete())
        session.execute(orm.respondent_field_definitions.delete())
        session.execute(orm.registration_documents.delete())
        session.execute(orm.registration_images.delete())
        session.execute(orm.registration_page_html_sources.delete())
        session.execute(orm.registration_pages.delete())
        session.execute(orm.email_templates.delete())
        session.execute(orm.target_categories.delete())
        session.execute(orm.assembly_gsheets.delete())
        session.execute(orm.assembly_export_gsheets.delete())
        session.execute(orm.assembly_csv.delete())
        session.execute(orm.selection_settings.delete())
        session.execute(orm.user_invites.delete())
        session.execute(orm.user_signup_surveys.delete())
        session.execute(orm.user_assembly_roles.delete())
        # Parent tables (referenced by child tables above)
        session.execute(orm.assemblies.delete())
        session.execute(orm.users.delete())
        session.commit()
    finally:
        session.close()


@pytest.fixture
def postgres_session_factory(postgres_engine, _postgres_tables):
    """Provide a session factory, cleaning up all data after each test."""
    session_factory = sessionmaker(bind=postgres_engine)
    yield session_factory
    _delete_all_test_data(session_factory)


@pytest.fixture
def postgres_session(postgres_session_factory):
    """Create a test database session."""
    session = postgres_session_factory()

    yield session

    session.rollback()
    session.close()


@contextmanager
def restore_flask_app_state(app):
    """Snapshot app.config and app.extensions, restoring both on exit.

    The component and e2e tiers share one Flask app across tests, so a test's
    mutations would otherwise leak into every later test in the worker. Both
    snapshots are shallow: a test must *assign* new values (or use
    monkeypatch.setitem), not mutate the objects a key already holds - an
    in-place mutation survives the restore.
    """
    saved_config = dict(app.config)
    saved_extensions = dict(app.extensions)
    yield
    app.config.clear()
    app.config.update(saved_config)
    app.extensions.clear()
    app.extensions.update(saved_extensions)


@pytest.fixture(autouse=True)
def task_runner() -> Iterator[RecordingTaskRunner]:
    """The RecordingTaskRunner that every service, route and event handler in the test sends tasks to.

    Installed as the process's runner (bootstrap.set_task_runner), so a test
    that never mentions it still sends nothing to Celery. Assert on
    ``task_runner.submitted``; drive a task's outcome with ``finish``, ``fail``
    and ``set_state``.
    """
    runner = RecordingTaskRunner()
    bootstrap.set_task_runner(runner)
    yield runner
    bootstrap.set_task_runner(None)


@pytest.fixture
def postgres_uow_factory(postgres_session_factory) -> bootstrap.UowFactory:
    """A UnitOfWork factory over the test database, for code that takes one: the Celery tasks, DatabaseRunLog."""
    return uow_factory_over(postgres_session_factory)


@pytest.fixture
def blocking_task_runner(task_runner, postgres_uow_factory) -> Iterator[BlockingTaskRunner]:
    """A BlockingTaskRunner over the test database, installed in place of the recording one.

    For a test of a whole flow: a task the code under test sends runs at once,
    in this process, and the test can look at what it did. A test that wants
    no database builds a BlockingTaskRunner over a FakeUnitOfWork factory
    itself. Depends on task_runner so that it is installed after the recording
    runner, and puts the recording runner back afterwards: a task sent while
    later fixtures tear down is recorded, not run.
    """
    runner = BlockingTaskRunner(postgres_uow_factory)
    bootstrap.set_task_runner(runner)
    yield runner
    bootstrap.set_task_runner(task_runner)


@pytest.fixture
def email_outbox() -> FakeEmailAdapter:
    """The FakeEmailAdapter that the shared component and e2e apps send through.

    Assert on ``email_outbox.sent``; set ``email_outbox.succeed = False`` to
    drive the "we could not email them" path. A test that builds its own app
    installs it with install_email_outbox().
    """
    return FakeEmailAdapter()


def install_email_outbox(app, outbox: FakeEmailAdapter) -> None:
    """Make get_email_adapter() return ``outbox`` for requests to ``app``."""
    app.extensions["email_adapter_factory"] = lambda: outbox


@pytest.fixture(scope="session", autouse=True)
def _directly_built_uows_have_an_actor() -> Iterator[None]:
    """A SqlAlchemyUnitOfWork a test builds for itself acts as the system.

    Only one built without ``event_handlers``, which is how tests build theirs.
    Every entrypoint gets its UnitOfWork from ``bootstrap``, which passes them, so
    one that has not said who is acting still fails with MissingActorError.
    """
    build = SqlAlchemyUnitOfWork.__init__

    def build_with_actor(self, session_factory, event_handlers=None) -> None:
        build(self, session_factory, event_handlers=event_handlers)
        if event_handlers is None:
            self.act_as(Actor.system())

    with patch.object(SqlAlchemyUnitOfWork, "__init__", build_with_actor):
        yield


@pytest.fixture(autouse=True)
def activity_guard(_directly_built_uows_have_an_actor) -> Iterator[ActivityGuard]:
    """Fail the test if a request or a task in it changed a project without logging the change.

    See tests/activity_guard.py, which also lists what is deliberately not logged.
    """
    with watching_for_unlogged_changes() as guard:
        yield guard
    if guard.unlogged:
        pytest.fail(
            "A project was changed with nothing in its activity log. Record an ActivityEvent "
            "(docs/activity-log.md), or list the change in tests/activity_guard.py:\n" + "\n".join(guard.unlogged)
        )


@pytest.fixture
def uow():
    """An already-entered fake UnitOfWork, so tests need no `with` block of their own.

    Strict, so a test cannot pass by using repositories outside the context. Use
    the `fake_<name>` aliases to arrange or inspect data outside it.
    """
    with FakeUnitOfWork() as entered:
        yield entered


@pytest.fixture
def sql_uow(postgres_session_factory):
    """An already-entered SqlAlchemyUnitOfWork, for tests that need only one context.

    A test proving that committed data is visible to a *fresh* session must
    build its own second UnitOfWork - this fixture cannot show that.
    """
    with SqlAlchemyUnitOfWork(postgres_session_factory) as entered:
        yield entered


@pytest.fixture
def restart_api():
    (Path(__file__).parent / "../src/allocation/entrypoints/flask_app.py").touch()
    time.sleep(0.5)
    wait_for_webapp_to_come_up()


@pytest.fixture
def restart_redis_pubsub():
    wait_for_redis_to_come_up()
    if not shutil.which("docker"):
        print("skipping restar, assumes running in container")
        return
    subprocess.run(
        ["docker", "compose", "restart", "-t", "0", "redis_pubsub"],
        check=True,
    )


@retry(stop=stop_after_delay(10))
def wait_for_postgres_to_come_up(engine):
    return engine.connect()


@retry(stop=stop_after_delay(10))
def wait_for_webapp_to_come_up():
    return urllib.request.urlopen(get_api_url()).read()  # noqa: S310


@retry(stop=stop_after_delay(10))
def wait_for_webapp_to_come_up_on_port(port: int = 5002, timeout: int = 10):
    for attempt in Retrying(stop=stop_after_delay(timeout)):
        with attempt:
            return urllib.request.urlopen(f"http://localhost:{port}").read()
    return None


@retry(stop=stop_after_delay(10))
def wait_for_redis_to_come_up():
    r = redis.Redis(RedisCfg.from_env().to_url())
    return r.ping()


def wait_for_celery_worker_to_come_up(celery_app, timeout: int = 10) -> bool:
    """Check if Celery worker is ready to accept tasks."""
    for attempt in Retrying(stop=stop_after_delay(timeout)):
        with attempt:
            inspect = celery_app.control.inspect()
            active_nodes = inspect.ping()

            if not active_nodes:
                raise Exception("No active Celery workers found")

            return True
    return False


@pytest.fixture(autouse=True)
def patch_password_hashing(monkeypatch):
    """Proper password hashing is slow - let's do a much quicker password hashing in tests"""

    def mock_generate(password):
        # this means we only use 1 iteration of sha256, rather than the default
        # 1 million. Should make things faster
        return generate_password_hash(password, method="pbkdf2:sha256:1")

    monkeypatch.setattr(security, "generate_password_hash", mock_generate)
    monkeypatch.setattr(totp_service, "generate_password_hash", mock_generate)


def _get_worker_redis_db(worker_id: str) -> int:
    """Return a Redis database number unique to each xdist worker.

    Redis supports databases 0-15. Database 0 is used by Celery, so we
    start worker databases from 1. Without xdist (worker_id == "master")
    we use database 1.
    """
    if worker_id == "master":
        return 1
    # worker_id is like "gw0", "gw1", etc — extract the number and offset by 1
    worker_num = int(worker_id.replace("gw", ""))
    db = worker_num + 1
    if db > 15:
        raise ValueError(f"Too many xdist workers for Redis databases (max 15): {worker_id}")
    return db


@pytest.fixture(scope="session")
def test_redis_client(worker_id):
    """Provide a per-worker Redis client using separate Redis databases.

    Each xdist worker gets its own Redis database (1-15) to avoid
    interference between parallel test runs. Database 0 is reserved
    for Celery.
    """
    db = _get_worker_redis_db(worker_id)
    r = redis.Redis(host="localhost", port=63792, db=db, decode_responses=True)
    r.flushdb()
    yield r
    r.flushdb()


@pytest.fixture
def capture_json_handler():
    """Attach a JSON ProcessorFormatter handler wired exactly like logging.py.

    Yields the StringIO buffer the rendered log lines are written to, then
    removes the temporary handler again. Uses the real foreign_pre_chain from
    logging.py so redaction wiring is genuinely exercised. Needed because
    caplog does not capture structlog-rendered output.
    """
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=pre_chain,
        )
    )
    root = logging.getLogger()
    root.addHandler(handler)
    previous_level = root.level
    root.setLevel(logging.DEBUG)
    try:
        yield stream
    finally:
        root.removeHandler(handler)
        root.setLevel(previous_level)
