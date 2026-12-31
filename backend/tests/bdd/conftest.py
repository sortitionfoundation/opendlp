import contextlib
import json
import os
import shutil
import signal
import subprocess
import urllib.request
import uuid
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import redis
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from opendlp.adapters import database, orm
from opendlp.config import PostgresCfg, to_bool
from opendlp.domain.assembly import Assembly, AssemblyGSheet, SelectionRunRecord
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, SelectionRunStatus, SelectionTaskType
from opendlp.entrypoints.celery.app import get_celery_app
from opendlp.service_layer.assembly_service import add_assembly_gsheet, create_assembly
from opendlp.service_layer.invite_service import generate_invite
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork
from opendlp.service_layer.user_service import create_user, grant_user_assembly_role
from tests.conftest import (
    wait_for_celery_worker_to_come_up,
    wait_for_postgres_to_come_up,
    wait_for_webapp_to_come_up_on_port,
)
from tests.data import VALID_GSHEET_URL

from .config import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    BDD_PORT,
    DISPOSABLE_EMAIL,
    DISPOSABLE_PASSWORD,
    NORMAL_EMAIL,
    NORMAL_PASSWORD,
    ORGANISER_EMAIL,
    ORGANISER_PASSWORD,
    PLAYWRIGHT_TIMEOUT,
    Urls,
)
from .helpers import assert_only_the_top_dialog_is_undimmed

# A step that ends by clicking a link can leave a navigation in flight, and the
# dialog check then has no page to look at. Nothing is open on a page that is
# going away, so the check is skipped rather than failed.
_PAGE_GOING_AWAY_ERRORS = ("Execution context was destroyed", "has been closed")


def pytest_bdd_after_step(request, feature, scenario, step, step_func, step_func_args):
    """After every step, check that open dialogs are stacked with only the top one undimmed.

    Only for a scenario that has a page - asking for one here would open a browser for
    scenarios that never do.
    """
    if "page" not in request.fixturenames:
        return
    page = request.getfixturevalue("page")
    try:
        assert_only_the_top_dialog_is_undimmed(page)
    except PlaywrightError as e:
        if not any(message in str(e) for message in _PAGE_GOING_AWAY_ERRORS):
            raise


# Maximum age in hours before a reused server is considered stale
_MAX_SERVER_AGE_HOURS = 24

BACKEND_PATH = Path(__file__).parent.parent.parent

# Every rate limiter keeps its counters under a key shaped like this:
# login_ratelimit:*, signup_ratelimit:* and reg_ratelimit:*
RATE_LIMIT_KEY_PATTERN = "*_ratelimit:*"
CSV_FIXTURES_DIR = BACKEND_PATH / "tests" / "csv_fixtures" / "selection_data"


def _add_coverage_env(env: dict[str, str], label: str) -> None:
    """Configure environment variables for automatic subprocess coverage.

    Instead of wrapping commands with ``coverage run``, we use the
    COVERAGE_PROCESS_START mechanism: coverage's installed .pth file
    (a1_coverage.pth) calls ``coverage.process_startup()`` on every Python
    start. When COVERAGE_PROCESS_START is set, this auto-instruments the
    process. Each subprocess gets its own COVERAGE_FILE so data can be
    reliably combined after the test run.

    See https://coverage.readthedocs.io/en/latest/subprocess.html
    """
    if to_bool(os.environ.get("BDD_COVERAGE", "")):
        rcfile = str(BACKEND_PATH / "pyproject.toml")
        data_file = str(BACKEND_PATH / f".coverage.bdd-{label}") if label else str(BACKEND_PATH / ".coverage.bdd")
        env["COVERAGE_PROCESS_START"] = rcfile
        env["COVERAGE_FILE"] = data_file


def _terminate_subprocess(process: subprocess.Popen, label: str) -> None:
    """Terminate a subprocess and wait for it to exit cleanly.

    Sends SIGTERM to the process group so that all child processes also receive
    the signal. Falls back to SIGKILL after 10s.
    """
    try:
        pgid = os.getpgid(process.pid)
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        print(f"{label} already exited")
        return
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        print(f"{label} did not exit within 10s, sending SIGKILL")
        with contextlib.suppress(ProcessLookupError):
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        process.wait()
    print(f"{label} stopped (exit code: {process.returncode})")


expect.set_options(timeout=PLAYWRIGHT_TIMEOUT)


@pytest.fixture(scope="session")
def test_database():
    """Set up test database with proper configuration"""
    # Ensure test environment
    os.environ["FLASK_ENV"] = "testing_postgres"

    # Use test postgres config (port 54322)
    postgres_cfg = PostgresCfg.from_env()
    postgres_cfg.port = 54322

    engine = create_engine(postgres_cfg.to_url(), echo=False)
    wait_for_postgres_to_come_up(engine)

    # Create tables
    orm.metadata.create_all(engine)
    database.start_mappers()

    session_factory = sessionmaker(bind=engine)

    yield session_factory

    # Cleanup
    database.clear_mappers()
    orm.metadata.drop_all(engine)
    engine.dispose()


def _reset_csv_files(csv_file_dir: Path) -> None:
    for csv_path in CSV_FIXTURES_DIR.glob("*.csv"):
        shutil.copy(csv_path, csv_file_dir)


@pytest.fixture(scope="session")
def csv_test_data_dir(tmp_path_factory) -> Generator[Path]:
    """
    Create a temporary directory with the original CSV files in
    """
    data_dir = tmp_path_factory.mktemp("selection_data")
    _reset_csv_files(data_dir)
    return data_dir


@pytest.fixture
def reset_csv_data_dir(csv_test_data_dir: Path) -> Generator[Path]:
    """
    A per-test fixture which re-copies the CSV files in to reset
    the state after a test - so that an individual test could put
    different CSV files in that directory to test non-standard behaviour
    and then subsequent tests have the expected files there.
    """
    yield csv_test_data_dir
    _reset_csv_files(csv_test_data_dir)


def _validate_existing_server(port: int) -> None:
    """
    Validate that an existing server on the given port is properly configured for BDD tests.

    Hits the /health/bdd endpoint and checks that key config values match expectations.
    Raises pytest.fail() with a clear message if the server is misconfigured or stale.
    """
    url = f"http://localhost:{port}/health/bdd"
    try:
        response = urllib.request.urlopen(url, timeout=5)
        data = json.loads(response.read())
    except Exception as e:
        pytest.fail(
            f"Existing server on port {port} does not have /health/bdd endpoint: {e}\n"
            f"The server may not be running FLASK_ENV=testing_*.\n"
            f"Start it with: just flask-bdd"
        )

    # Validate config values
    problems = []
    expected = {
        "flask_env": "testing_postgres",
        "db_port": "54322",
        "redis_port": "63792",
        "use_csv_data_source": "true",
    }
    for key, expected_value in expected.items():
        actual = data.get(key, "")
        if actual != expected_value:
            problems.append(f"  {key}: expected {expected_value!r}, got {actual!r}")

    # Check server age
    running_hours = data.get("running_hours", 0)
    if running_hours > _MAX_SERVER_AGE_HOURS:
        problems.append(
            f"  Server running for {running_hours:.1f} hours (max {_MAX_SERVER_AGE_HOURS}h) — likely a stale process"
        )

    if problems:
        pytest.fail(
            f"Existing server on port {port} is misconfigured for BDD tests:\n"
            + "\n".join(problems)
            + "\n\nKill the existing server and restart with: just flask-bdd"
        )


@pytest.fixture(scope="session")
def test_server(test_database, csv_test_data_dir):
    """Start Flask test server in background"""
    # Check if server is already running
    try:
        wait_for_webapp_to_come_up_on_port(port=BDD_PORT, timeout=2)
        _validate_existing_server(BDD_PORT)
        print("Test server already running and properly configured, using existing instance")
        yield
        return
    except pytest.fail.Exception:
        raise
    except Exception:
        print("Starting test server...")

    # Start server in background
    env = os.environ.copy()
    env["FLASK_ENV"] = "testing_postgres"
    env["DB_PORT"] = "54322"
    env["REDIS_PORT"] = "63792"
    # DB_URI is a whole-URI setting that overrides the DB_PORT pinned above,
    # and an e2e session in the same process points it (and REDIS_DB) at a
    # per-worker database. The server must use the BDD database and Celery's
    # Redis database 0, whatever ran earlier in this process.
    env.pop("DB_URI", None)
    env["REDIS_DB"] = "0"
    env["FLASK_APP"] = "src/opendlp/entrypoints/flask_app.py"
    # The server re-reads .env for itself, and load_dotenv() only fills in keys
    # that are unset - so the scrub in tests/conftest.py does not reach it for
    # anything it deleted. Pin the one that would actually do damage: a developer
    # with EMAIL_ADAPTER=smtp would otherwise have the BDD run send real email.
    env["EMAIL_ADAPTER"] = "console"
    # The registration editor shows images through the public image route, which
    # the registration_page flag gates. The scrub sets every flag to "false", so
    # without this an image in the editor or preview would load as broken.
    env["FF_REGISTRATION_PAGE"] = "true"
    # The sign-up scenarios agree to the Terms and Conditions, which sign-up asks
    # for only once their page is configured (config.terms_in_force()).
    env["HELP_SITE_TERMS"] = "https://docs.democraticlottery.org/data-and-legal/terms/"
    # Known, accepted leak: SUPPORTED_LANGUAGES and BABEL_DEFAULT_LOCALE reach the
    # server the same way, and the steps assert on English text. Playwright sends
    # an en-US Accept-Language, so get_locale() still picks en for anyone whose
    # supported list contains it - which is why this is left rather than pinned.
    # Drop en from that list in your .env and the BDD run will fail oddly.
    # Use CSV data source for testing instead of Google Sheets
    env["USE_CSV_DATA_SOURCE"] = "true"
    env["CSV_TEST_DATA_DIR"] = str(csv_test_data_dir)
    _add_coverage_env(env, label="flask")

    process = subprocess.Popen(  # noqa: S603
        ["uv", "run", "flask", "run", f"--port={BDD_PORT}", "--host=127.0.0.1"],
        cwd=BACKEND_PATH,
        env=env,
        start_new_session=True,
    )

    # Wait for server to start
    wait_for_webapp_to_come_up_on_port(BDD_PORT)
    print("Test server started successfully")

    yield

    _terminate_subprocess(process, "Test server")


@pytest.fixture(scope="session")
def test_celery_worker(test_database, csv_test_data_dir):
    """Start celery worker in the background"""
    # create celery app with correct configuration
    celery_app = get_celery_app(redis_port=63792)
    # check if celery worker is already running
    try:
        wait_for_celery_worker_to_come_up(celery_app, timeout=2)
        print("Test celery worker already running, using existing instance")
        yield
        return
    except Exception:
        print("Starting test celery worker...")

    # Start celery worker in background
    env = os.environ.copy()
    env["FLASK_ENV"] = "testing_postgres"
    env["DB_PORT"] = "54322"
    env["REDIS_PORT"] = "63792"
    # Same pinning as the Flask server above: never inherit another tier's
    # DB_URI / REDIS_DB from this process's environment.
    env.pop("DB_URI", None)
    env["REDIS_DB"] = "0"
    # Use CSV data source for testing instead of Google Sheets
    env["USE_CSV_DATA_SOURCE"] = "true"
    env["CSV_TEST_DATA_DIR"] = str(csv_test_data_dir)
    _add_coverage_env(env, label="celery")

    celery_args = ["uv", "run", "celery", "--app", "opendlp.entrypoints.celery.tasks", "worker", "--loglevel=info"]
    # When collecting coverage, use solo pool to avoid prefork spawning many child
    # processes that each inherit coverage instrumentation and fight over the data file.
    if to_bool(os.environ.get("BDD_COVERAGE", "")):
        celery_args.extend(["--pool=solo"])
    process = subprocess.Popen(  # noqa: S603
        celery_args,
        cwd=BACKEND_PATH,
        env=env,
        start_new_session=True,
    )
    # wait for celery worker
    wait_for_celery_worker_to_come_up(celery_app)
    print("Test celery worker started successfully")

    yield

    _terminate_subprocess(process, "Test celery worker")


@pytest.fixture(scope="session")
def admin_user(test_database):
    """Create admin user for testing"""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)

    # Create admin user
    with uow:
        _admin, _token = create_user(
            uow=uow,
            email=ADMIN_EMAIL,
            password=ADMIN_PASSWORD,
            first_name="Test",
            last_name="Admin",
            global_role=GlobalRole.ADMIN,
            accept_data_agreement=True,
        )

    # Confirm email for test users (they need to login)
    with uow:
        user = uow.users.get_by_email(ADMIN_EMAIL)
        user.confirm_email()
        uow.commit()
        return user.create_detached_copy()


@pytest.fixture(scope="session")
def normal_user(test_database):
    """Create normal user for testing"""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)

    # Create normal user
    with uow:
        _user, _token = create_user(
            uow=uow,
            email=NORMAL_EMAIL,
            password=NORMAL_PASSWORD,
            first_name="Test",
            last_name="Normal",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )

    # Confirm email for test users (they need to login)
    with uow:
        fetched_user = uow.users.get_by_email(NORMAL_EMAIL)
        fetched_user.confirm_email()
        uow.commit()
        return fetched_user.create_detached_copy()


@pytest.fixture
def assembly_creator(test_database, admin_user):
    """Create assembly for testing"""

    def _create_assembly(title: str, question: str = "", number_to_select: int = 10) -> Assembly:
        session_factory = test_database
        uow = SqlAlchemyUnitOfWork(session_factory)
        with uow:
            return create_assembly(
                uow=uow,
                title=title,
                created_by_user_id=admin_user.id,
                question=question,
                number_to_select=number_to_select,
            )

    return _create_assembly


@pytest.fixture(scope="session")
def organiser_user(test_database):
    """Create an organiser for testing.

    Kept by `delete_all_except_standard_users` alongside the admin and normal
    users, so it survives between scenarios.
    """
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)

    with uow:
        create_user(
            uow=uow,
            email=ORGANISER_EMAIL,
            password=ORGANISER_PASSWORD,
            first_name="Test",
            last_name="Organiser",
            global_role=GlobalRole.ORGANISER,
            accept_data_agreement=True,
        )

    with uow:
        fetched_user = uow.users.get_by_email(ORGANISER_EMAIL)
        fetched_user.confirm_email()
        uow.commit()
        return fetched_user.create_detached_copy()


@pytest.fixture
def disposable_user(test_database):
    """A confirmed user that scenarios may lock out.

    Separate from `normal_user`, which is session scoped and shared - disabling
    that one would poison every scenario that runs afterwards. This one is
    removed by `delete_all_except_standard_users` after each scenario.
    """
    uow = SqlAlchemyUnitOfWork(test_database)
    with uow:
        create_user(
            uow=uow,
            email=DISPOSABLE_EMAIL,
            password=DISPOSABLE_PASSWORD,
            first_name="Dis",
            last_name="Posable",
            global_role=GlobalRole.USER,
            accept_data_agreement=True,
        )

    with uow:
        fetched_user = uow.users.get_by_email(DISPOSABLE_EMAIL)
        fetched_user.confirm_email()
        uow.commit()
        return fetched_user.create_detached_copy()


@pytest.fixture
def assembly_user_role_creator(test_database, admin_user):
    """Create assembly user roles for testing"""

    def _create_assembly_user_role(
        assembly: Assembly, user: User, assembly_role: AssemblyRole = AssemblyRole.ASSEMBLY_MANAGER
    ) -> UserAssemblyRole:
        session_factory = test_database
        uow = SqlAlchemyUnitOfWork(session_factory)
        with uow:
            role, _user = grant_user_assembly_role(
                uow=uow, user_id=user.id, assembly_id=assembly.id, role=assembly_role, current_user=admin_user
            )
        return role

    return _create_assembly_user_role


@pytest.fixture
def assembly_gsheet_creator(test_database, admin_user):
    """Create assembly with configured gsheet for testing"""

    def _create_assembly_gsheet(title: str) -> tuple[Assembly, AssemblyGSheet]:
        session_factory = test_database
        uow = SqlAlchemyUnitOfWork(session_factory)
        with uow:
            assembly = create_assembly(uow=uow, title=title, created_by_user_id=admin_user.id, number_to_select=22)
            gsheet_assembly = add_assembly_gsheet(
                uow=uow,
                assembly_id=assembly.id,
                user_id=admin_user.id,
                url=VALID_GSHEET_URL,
                team="custom",
                id_column="nationbuilder_id",
                check_same_address=True,
                check_same_address_cols=["primary_address1", "primary_zip"],
                columns_to_keep=[
                    "first_name",
                    "last_name",
                    "email",
                    "mobile_number",
                    "primary_address1",
                    "primary_address2",
                    "primary_city",
                ],
            )
        return assembly, gsheet_assembly

    return _create_assembly_gsheet


@pytest.fixture(scope="session")
def browser():
    """Browser instance for all tests"""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=os.getenv("CI", "false").lower() == "true")
        yield browser
        browser.close()


@pytest.fixture(scope="session")
def context(browser, test_server, test_celery_worker):
    """Browser context that waits for server to be ready"""
    context = browser.new_context()
    context.set_default_navigation_timeout(PLAYWRIGHT_TIMEOUT)
    context.set_default_timeout(PLAYWRIGHT_TIMEOUT)
    yield context
    context.close()


@pytest.fixture
def page(context):
    """Fresh page for each test"""
    page = context.new_page()
    yield page
    page.close()


@pytest.fixture
def logged_out_page(page: Page):
    # Clear any existing session/cookies to ensure clean state
    page.context.clear_cookies()
    return page


def _login(page: Page, email: str, password: str) -> None:
    page.goto(Urls.login)
    page.fill('input[name="email"]', email)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')
    page.wait_for_url(Urls.backoffice_dashboard)


def _is_admin_signed_in(page: Page) -> bool:
    """
    Check if the user signed in is an admin

    - check for site admin link, which only an admin's page carries
    - assumes that we are on a signed in page already
    """
    # the link sits in the account menu, which is closed, so look for it in the
    # page rather than on screen
    return page.locator("a", has_text="Site Admin").count() > 0


@pytest.fixture
def admin_logged_in_page(page: Page, admin_user):
    """Page with admin user logged in"""
    # we might already be logged in - try
    page.goto(Urls.backoffice_dashboard)
    page.wait_for_load_state()
    if page.url == Urls.backoffice_dashboard:
        if not _is_admin_signed_in(page):
            page.context.clear_cookies()
            _login(page, admin_user.email, ADMIN_PASSWORD)
    else:
        _login(page, admin_user.email, ADMIN_PASSWORD)
    return page


@pytest.fixture
def normal_logged_in_page(page: Page, normal_user):
    """Page with normal user logged in"""
    # we might already be logged in - try
    page.goto(Urls.backoffice_dashboard)
    page.wait_for_load_state()
    if page.url == Urls.backoffice_dashboard:
        if _is_admin_signed_in(page):
            page.context.clear_cookies()
            _login(page, normal_user.email, NORMAL_PASSWORD)
    else:
        _login(page, normal_user.email, NORMAL_PASSWORD)
    return page


def delete_all_except_standard_users(session: Session) -> None:
    # Clean up test data (keep admin user)
    # Delete in order respecting foreign key constraints
    # First delete tables that reference other tables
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
    # Now delete assemblies (children are already deleted)
    session.execute(orm.assemblies.delete())
    # Keep admin user, clean others
    session.execute(orm.users.delete().where(orm.users.c.email.not_in((ADMIN_EMAIL, NORMAL_EMAIL, ORGANISER_EMAIL))))
    session.commit()


@pytest.fixture(autouse=True)
def clean_database(test_database):
    """Clean database state before each test"""
    session_factory = test_database
    session = session_factory()

    try:
        yield
    finally:
        # Clean up test data (keep admin user)
        delete_all_except_standard_users(session)
        session.close()


def clear_rate_limit_counters(redis_client: redis.Redis) -> None:
    """Delete every rate limiter's counters, and nothing else.

    The database is not flushed: it also holds the Celery broker's queues and
    bindings and the Flask sessions, and a server or worker that is being reused
    is still relying on them.
    """
    for key in redis_client.scan_iter(match=RATE_LIMIT_KEY_PATTERN):
        redis_client.delete(key)


@pytest.fixture(scope="session")
def bdd_redis_client() -> Generator[redis.Redis]:
    """The Redis database the BDD server and Celery worker are started with"""
    client = redis.Redis(host="localhost", port=63792, db=0, decode_responses=True)
    yield client
    client.close()


@pytest.fixture(autouse=True)
def fresh_rate_limit_counters(bdd_redis_client: redis.Redis) -> None:
    """Start each scenario with no rate-limit counters.

    The counters live in Redis with a TTL of up to a day, and every scenario
    comes from 127.0.0.1 and reuses the same few email addresses. Left alone they
    carry on from the scenario, or the whole run, before - and a scenario that
    meets a limit fails with a Playwright timeout that looks nothing like one.

    The limits themselves stay as they are, so a scenario can still reach one
    by its own actions.
    """
    clear_rate_limit_counters(bdd_redis_client)


@pytest.fixture
def user_invite(test_database, admin_user) -> str:
    """Create a valid user invite in the database"""
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)

    with uow:
        invite = generate_invite(
            uow=uow,
            created_by_user_id=admin_user.id,
            global_role=GlobalRole.USER,
            expires_in_hours=24,  # 24 hours for testing
        )

    return invite.code


# =============================================================================
# Additional Fixtures for Scroll Preservation Tests
# =============================================================================


@pytest.fixture
def logged_in_page(admin_logged_in_page):
    """Alias for admin_logged_in_page for consistency"""
    return admin_logged_in_page


@pytest.fixture
def existing_assembly(assembly_creator):
    """Create a basic assembly for testing"""
    return assembly_creator(title="Test Assembly")


@pytest.fixture
def assembly_with_gsheet(assembly_gsheet_creator):
    """Create assembly with Google Sheet configured"""
    assembly, _gsheet = assembly_gsheet_creator(title="Assembly with GSheet")
    return assembly


@pytest.fixture
def assembly_with_many_runs_and_gsheet(test_database, admin_user, assembly_gsheet_creator):
    """Create assembly with gsheet and many selection run records for testing pagination"""
    assembly, _gsheet = assembly_gsheet_creator(title="Assembly with Many Runs and GSheet")
    session_factory = test_database
    uow = SqlAlchemyUnitOfWork(session_factory)

    # Create 100 selection run records to test pagination
    with uow:
        for i in range(100):
            run_record = SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=uuid.uuid4(),
                status=SelectionRunStatus.COMPLETED if i % 3 == 0 else SelectionRunStatus.FAILED,
                task_type=SelectionTaskType.SELECT_GSHEET if i % 2 == 0 else SelectionTaskType.LOAD_GSHEET,
                user_id=admin_user.id,
                comment=f"Test run {i}",
                created_at=datetime.now(UTC) - timedelta(hours=i),
                completed_at=datetime.now(UTC) - timedelta(hours=i) + timedelta(minutes=5),
            )
            uow.selection_run_records.add(run_record)
        uow.commit()

    return assembly
