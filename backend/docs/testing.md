# Testing Strategy

OpenDLP follows a comprehensive testing approach with multiple levels of testing to ensure code quality and reliability.

## Testing Levels

### Unit Tests (`tests/unit/`)

**Purpose:** Test domain logic and service-layer logic in isolation without external dependencies.

**Characteristics:**

- Test plain Python domain objects, or services driven over a `FakeUnitOfWork`
- No database, no Redis, and no Flask request handling
- Fast execution
- Focus on business logic correctness

A test that drives the Flask app (a test client) while mocking the UnitOfWork is
a **disguised route test** — it belongs in `tests/component/`, not here. A
collection-time guard (in `tests/conftest.py`) rejects unit tests that patch a
blueprint's `get_flask_uow`.

**Example:**

```python
# tests/unit/domain/test_user.py
def test_user_has_admin_role():
    user = User(id=uuid4(), email="admin@example.com", global_role=GlobalRole.ADMIN)
    assert user.is_admin
```

### Contract Tests (`tests/contract/`)

**Purpose:** Verify that fake (in-memory) and SQL repository implementations behave identically for every repository method.

> "Contract test" means only this in OpenDLP — fake-versus-SQL repository parity. It is not a
> general term for any test that pins down an interface. The separate problem of keeping JSON
> responses in step with the JavaScript that consumes them is handled by **API fixtures**, not
> by anything in this directory.

**Characteristics:**

- Every test runs twice: once against the fake backend, once against the real SQL backend
- Tests the repository interface contract, not implementation details
- Catches drift between fake and SQL implementations
- Catches bugs in both implementations simultaneously (e.g. wrong field names)

**How it works:**

Each repository has a parameterized fixture in `tests/contract/conftest.py` that provides a `ContractBackend` wrapping either the fake or SQL implementation. Tests use this backend abstraction so the same test code exercises both.

```python
# tests/contract/test_user_repo.py
class TestGetByEmail:
    def test_finds_by_email(self, user_repo_backend: ContractBackend):
        user = _add_user(user_repo_backend, email="test@example.com")

        retrieved = user_repo_backend.repo.get_by_email("test@example.com")
        assert retrieved is not None
        assert retrieved.id == user.id
```

**When to add contract tests:**

- Every new repository method should have a contract test
- If a method is in the abstract interface (`repositories.py`) and has both a SQL and fake implementation, it belongs here
- SQL-specific behaviour (cascade deletes, unique constraints, JSON serialization round-trips) stays in integration tests

**When to promote a SQL-only method:**

If a method only exists on the SQL implementation but could reasonably be tested against a fake, add it to the abstract interface in `repositories.py`, implement the fake in the matching module under `tests/fakes/repositories/`, then add a contract test.

### Integration Tests (`tests/integration/`)

**Purpose:** Test database-specific behaviour and service layer interactions.

**Characteristics:**

- Tests involve SQLAlchemy and a real PostgreSQL database
- Uses test database fixtures
- Tests service layer methods
- Tests SQL-specific behaviour that contract tests cannot cover: cascade deletes, unique constraints, JSON column serialization round-trips, nullable field persistence, and methods that only exist on the SQL implementation (no fake equivalent)

**Example:**

```python
# tests/integration/test_user_repository.py
def test_user_repository_stores_and_retrieves_user(session):
    user = User(id=uuid4(), email="test@example.com")
    repo = UserRepository(session)
    repo.add(user)
    session.commit()

    retrieved = repo.get(user.id)
    assert retrieved.email == "test@example.com"
```

### Component Tests (`tests/component/`)

**Purpose:** Test Flask routes and request handling end-to-end through the real
app, services and templates, but backed by an in-memory `FakeUnitOfWork` instead
of PostgreSQL.

**Characteristics:**

- Full Flask app via `create_app("testing_component", uow_factory=...)`, a real
  test client, real blueprints/decorators/templates/login
- No PostgreSQL and no Redis: the UnitOfWork is a `FakeUnitOfWork` over a shared
  `FakeStore`, and sessions use an in-memory cachelib backend. Login is done by
  writing the Flask-Login session directly (`session_transaction`)
- Assertions are **state-based**: drive the route, then assert on the real HTTP
  response and on the `FakeStore` — not on `mock.assert_called_with`
- The shared fixtures (`app`, `client`, `logged_in_admin`, `fake_store`, seeded
  data) live in `tests/component/conftest.py`; `tests/e2e/fake_pilot` was the
  original pilot and now lives here

**When to use:** request → service → assertion flows (auth pages, profile,
assembly/registration CRUD, image serving). Keep one PostgreSQL happy-path smoke
per route in `tests/e2e/`; put the richer behavioural coverage here.

**When NOT to use:** anything whose value is real database behaviour
(constraints, cascades, JSON operators — mark those `db_semantics` and keep them
in `tests/e2e/` or `tests/integration/`), anything that needs a background
task to actually run (an integration or e2e test with the
`blocking_task_runner` fixture), or anything asserting real cross-process
visibility. A route that only *starts* a task belongs here: assert on
`task_runner.submitted`.

```python
# tests/component/test_create_project_dialog.py drives the real routes over a FakeStore
def test_saving_creates_the_project(logged_in_admin, fake_store):
    response = logged_in_admin.post("/backoffice/project/new/save", data={...}, headers={"HX-Request": "true"})
    assert response.status_code == 200
    # assert on the real fake-store state, not on a mock
```

### End-to-End Tests (`tests/e2e/`)

**Purpose:** Test complete user workflows through the web interface against a
real PostgreSQL database (a genuine Flask → PostgreSQL → back round trip).

**Characteristics:**

- Full Flask application context backed by real PostgreSQL (and Redis)
- Simulates HTTP requests
- Tests authentication flows
- Validates complete feature workflows
- Keeps **at least one PostgreSQL happy-path smoke per route** even when the
  detailed behavioural coverage has moved to `tests/component/`
- Tests whose value is real database behaviour are marked `db_semantics` and
  must never be converted to the fake backend

**Example:**

```python
# tests/e2e/test_login.py
def test_user_can_login(client, user):
    response = client.post('/login', data={
        'email': user.email,
        'password': 'test123'  # pragma: allowlist secret
    })
    assert response.status_code == 302  # Redirect after login
```

## BDD Testing

The project includes Behavior-Driven Development (BDD) tests using pytest-bdd and Playwright for end-to-end testing.

### BDD Test Structure

- **`features/`** - Gherkin feature files (.feature)
- **`tests/bdd/`** - BDD test implementation and fixtures
- **`tests/bdd/conftest.py`** - BDD-specific fixtures including server management
- **`tests/bdd/config.py`** - Test configuration (URLs, credentials)
- **`tests/bdd/shared/ui_shared.py`** - Shared step definitions

### Writing New BDD Tests

BDD tests follow a two-file pattern that separates specification from implementation:

1. **Feature file** (`features/*.feature`) - Gherkin syntax describing scenarios in plain language
2. **Test file** (`tests/bdd/test_*.py`) - Python implementation with step definitions

**Step 1: Create the Feature File**

Create a `.feature` file in the `features/` directory using Gherkin syntax:

```gherkin
# features/my-feature.feature
Feature: My Feature
  As a user
  I want to perform some action
  So that I achieve some goal.

  Background:
    Given a user is logged in as an admin

  Scenario: Successful action
    Given some precondition exists
    When the user performs an action
    Then the expected result occurs
```

**Step 2: Create the Test Implementation**

Create a test file in `tests/bdd/` that links to the feature file:

```python
# tests/bdd/test_my_feature.py
"""ABOUTME: BDD tests for My Feature
ABOUTME: Tests the feature functionality"""

from playwright.sync_api import Page, expect
from pytest_bdd import given, scenarios, then, when

from .config import Urls

# Link to the feature file - this auto-generates test cases
scenarios("../../features/my-feature.feature")


# =============================================================================
# Given Steps
# =============================================================================

@given("a user is logged in as an admin")
def user_logged_in(admin_logged_in_page):
    """Background step: ensure admin user is logged in."""
    pass  # Handled by fixture


@given("some precondition exists", target_fixture="my_data")
def create_precondition(some_fixture):
    """Create the precondition and return data for later steps."""
    return some_fixture.create_data()


# =============================================================================
# When Steps
# =============================================================================

@when("the user performs an action")
def user_performs_action(admin_logged_in_page: Page, my_data):
    """Perform the action under test."""
    page = admin_logged_in_page
    page.goto(Urls.some_page(my_data.id))
    page.click("button")


# =============================================================================
# Then Steps
# =============================================================================

@then("the expected result occurs")
def verify_result(admin_logged_in_page: Page):
    """Verify the expected outcome."""
    page = admin_logged_in_page
    expect(page.get_by_text("Success")).to_be_visible()
```

**Key Patterns:**

- Use `scenarios("../../features/file.feature")` to link feature files to tests
- Organize step definitions with comment headers: `Given Steps`, `When Steps`, `Then Steps`
- Use `target_fixture="name"` to pass data between steps
- Use existing fixtures from `conftest.py` (e.g., `admin_logged_in_page`, `test_database`)
- Step function names should be descriptive but the decorator string must match the Gherkin exactly

**Do NOT:**

- Write regular pytest functions with BDD-style docstrings - always use `scenarios()` with feature files
- Mix Gherkin scenarios and Python test functions in the same test file
- Define scenarios only in Python without corresponding `.feature` files

### Running BDD Tests

```bash
# Run BDD tests (shows browser)
just test-bdd

# Run BDD tests headless (for CI)
just test-bdd-headless

# Run one BDD file. NOTE: this skips the asset build - see the warning below.
CI=true uv run pytest tests/bdd/test_file_i_want.py

# Install development dependencies (including Playwright browsers)
just install-dev
```

> **Running pytest directly skips the asset build.** The `just test-bdd*` targets
> depend on `build-all`, which recompiles the JavaScript bundles from `src/js/`
> into `static/`. Calling `pytest tests/bdd/...` yourself runs against whatever
> bundle happens to be on disk, so a change you just made to `src/js/` is not
> under test and a stale bundle looks exactly like a regression. Run
> `just build-all` first, or use the `just` target.

### BDD Test Infrastructure

- Uses `FlaskTestPostgresConfig` (port 54322) for database isolation
- Auto-starts Flask test server on port 5002 (avoids conflict with dev server on 5000)
- Creates admin user and fresh database state for each test
- Service layer integration for creating test data (invites, users)
- Playwright for browser automation with cross-browser support

### Open dialogs are checked after every step

`pytest_bdd_after_step` in `tests/bdd/conftest.py` runs
`assert_only_the_top_dialog_is_undimmed` (`tests/bdd/helpers.py`) after every
step of a scenario that uses a `page`. With two or more dialogs open, it probes
the top-left corner of each one's panel. Only the topmost may have its own
panel there - every other one must be under a backdrop. A failure names the
dialogs, and usually means a dialog that opens over another one is missing
`stacked=true` (see "Dialogs Over Dialogs" in
`docs/agent/frontend_design_system.md`).

So any scenario that opens one dialog over another tests the stacking without
asking to. A step that leaves a navigation in flight skips the check, as there
is no page left to probe.

### Rate-limit counters are cleared before every scenario

The login, signup and registration rate limiters count in Redis, with a TTL of
up to a day. Every scenario comes from 127.0.0.1 and the suite reuses a few
email addresses, so the counters would otherwise carry on from the scenario
before, and from the run before that. A scenario that meets a limit fails with
a Playwright timeout on a page that never arrives, which looks nothing like a
rate limit.

So the autouse fixture `fresh_rate_limit_counters` in `tests/bdd/conftest.py`
deletes every key matching `*_ratelimit:*` from the BDD Redis (port 63792,
database 0) before each scenario. It deletes only those keys: the same database
holds the Celery broker's queues and the Flask sessions, which a reused server
or worker still needs. The limits themselves are unchanged, so a scenario can
still reach one by its own actions.

A new rate limiter must name its keys to match that pattern, and be added to
`tests/bdd/test_rate_limit_counters.py`, which checks that each limiter's
counters are cleared.

### Key BDD Fixtures

- `test_database` - PostgreSQL test database setup
- `test_server` - Auto-managed Flask server (session scope)
- `admin_user` - Pre-created admin user for testing
- `user_invite` - Valid invite code generated via service layer
- `clean_database` - Fresh database state per test
- `fresh_rate_limit_counters` - No rate-limit counters at the start of each test
- `logged_in_page` - Browser page with admin user logged in

> **TODO: Refactor BDD tests to use non-admin users by default**
>
> Currently, most BDD tests run with an admin user via `logged_in_page`. This can mask permission issues as the codebase evolves to enforce proper role-based access control.
>
> Planned refactoring approach:
>
> 1. Change ALL BDD tests to use a normal (non-admin) user by default
> 2. Most tests should continue to pass with this change
> 3. For tests that fail with a normal user:
>    - Keep a positive test with admin user (confirming admin CAN access)
>    - Add a corresponding negative test with normal user (confirming normal user has NO access)
>
> This ensures we explicitly test permission boundaries rather than accidentally bypassing them.

## JavaScript Tests (`src/js/**/*.test.js`)

First-party JavaScript is unit tested with Vitest in a jsdom environment, in files sitting
next to the code they test. It is a separate runner from pytest, but not a separate workflow:
`just test-js` runs it directly, and the `just test` targets depend on it, so it runs first
and fails fast.

See [agent/frontend_js_testing.md](agent/frontend_js_testing.md) for conventions — where
tests live, how to test an `Alpine.data()` component, and what ESLint does and does not cover.

## API Fixtures (`tests/fixtures/json_api/`)

**Purpose:** stop a JSON response shape and the JavaScript that consumes it drifting apart.

A recorded response lives in `tests/fixtures/json_api/` and the shape it must satisfy lives in
`src/opendlp/schemas/json_api/`. `tests/component/test_json_api_fixtures.py` drives the real
route, validates against the schema and diffs the fixture; the Vitest side imports the fixture
and validates it against the same schema with ajv. Changing a response shape therefore means
changing the route, the schema and the fixture, or the build fails.

This is deliberately **not** called a contract test — see the note under Contract Tests above.
Regenerate with `UPDATE_API_FIXTURES=1 uv run pytest tests/component/test_json_api_fixtures.py`
and read the diff. Full details in
[agent/json_api_conventions.md](agent/json_api_conventions.md).

## Running Tests

```bash
# Run the JavaScript unit tests only (seconds)
just test-js

# Run non-BDD tests in parallel (default target)
just test-nobdd  # uses pytest-xdist -n auto

# Run all tests with coverage (including BDD, serial)
just test

# Run in parallel manually with specific worker count
uv run pytest tests/unit tests/integration tests/e2e -n 4

# Watch tests on file changes (serial, for rapid feedback)
just watch-tests

# Run specific test level
uv run pytest tests/unit/
uv run pytest tests/component/
uv run pytest tests/contract/
uv run pytest tests/integration/
uv run pytest tests/e2e/

# Run the service-free tier (no PostgreSQL, no Redis)
uv run pytest -m "not requires_db and not requires_redis"
```

## Test Configuration

Test configuration is in `pyproject.toml` under the `[tool.pytest.ini_options]` section.

### Markers

`--strict-markers` is enabled, so every marker must be registered in
`pyproject.toml`. The registered markers are:

- `requires_db` — needs a real PostgreSQL database
- `requires_redis` — needs a real Redis server
- `requires_celery` — needs a Celery worker / broker
- `db_semantics` — exercises real database behaviour (cascades/constraints/JSON
  operators) and must never be run against the fake backend

`requires_db` and `requires_redis` are applied **automatically by directory** in
`tests/conftest.py` (`pytest_collection_modifyitems`): everything under
`tests/e2e`, `tests/integration`, `tests/contract` and `tests/bdd` gets
`requires_db`; `tests/e2e` and `tests/bdd` also get `requires_redis`. You do not
mark these by hand. `db_semantics` is applied by hand to the specific tests whose
value is real database behaviour.

Run the fully service-free tier (no PostgreSQL, no Redis) with:

```bash
uv run pytest -m "not requires_db and not requires_redis"
```

Use `-m "not requires_db"` to skip only PostgreSQL (a few service-layer unit
tests still talk to Redis and carry `requires_redis`).

The same hook also enforces test placement: it rejects a `tests/unit/` test that
patches a blueprint's `get_flask_uow` (a disguised route test — move it to
`tests/component/`) and a `db_semantics` test placed under `tests/component/`.

## Reusable Test Fixtures

The project provides standardized fixtures in `tests/conftest.py` that should be used instead of creating custom fixtures for common tasks.

### Environment Variable Fixtures

**`temp_env_vars`** - Temporarily set environment variables for a test:

```python
def test_requires_encryption_key(temp_env_vars):
    """Test that encryption requires TOTP_ENCRYPTION_KEY to be set."""
    # Set environment variable for this test only
    temp_env_vars(TOTP_ENCRYPTION_KEY="test-key-value")

    # Test code that uses the environment variable
    result = some_function_that_needs_env_var()
    assert result is not None
```

**`clear_env_vars`** - Temporarily clear environment variables for a test:

```python
def test_fails_without_required_env_var(clear_env_vars):
    """Test that function raises error when env var is missing."""
    # Clear the environment variable for this test
    clear_env_vars("TOTP_ENCRYPTION_KEY")

    # Test that missing env var causes expected error
    with pytest.raises(ValueError, match="TOTP_ENCRYPTION_KEY"):
        function_that_requires_env_var()
```

**`set_test_env`** - Automatically sets `FLASK_ENV=testing` for all tests (autouse=True).

### Database Fixtures

- `postgres_engine` - PostgreSQL test database engine (port 54322), automatically targets per-worker database when running with xdist
- `postgres_session_factory` - PostgreSQL session factory with mappers
- `postgres_uow_factory` - A UnitOfWork factory over it, for code that takes one: the Celery tasks, `DatabaseRunLog`
- `postgres_session` - Individual test session with rollback
- `worker_db_url` - Session-scoped URL pointing to the per-worker database (used by e2e Flask app fixtures)

### Security Fixtures

**`patch_password_hashing`** - Speeds up password hashing in tests (autouse=True):

- Uses only 1 iteration instead of 1 million
- Makes tests run much faster
- Applied automatically to all tests

### Example: Using Fixtures for Environment-Dependent Tests

```python
def _setup_test_encryption_key(temp_env_vars):
    """Helper to set up a test encryption key."""
    raw_key = secrets.token_bytes(32)
    test_key = base64.b64encode(raw_key).decode()
    temp_env_vars(TOTP_ENCRYPTION_KEY=test_key)
    return test_key

def test_encryption_works(temp_env_vars):
    """Test that secret encryption works with valid key."""
    _setup_test_encryption_key(temp_env_vars)

    secret = "test-secret"  # pragma: allowlist secret
    encrypted = encrypt_secret(secret)

    assert encrypted != secret
    assert len(encrypted) > len(secret)

def test_encryption_fails_without_key(clear_env_vars):
    """Test that encryption fails without TOTP_ENCRYPTION_KEY."""
    clear_env_vars("TOTP_ENCRYPTION_KEY")

    with pytest.raises(ValueError, match="TOTP_ENCRYPTION_KEY"):
        encrypt_secret("test-secret")  # pragma: allowlist secret
```

### Benefits of Using Standard Fixtures

- **Consistency:** All tests use the same patterns for common tasks
- **Automatic cleanup:** Fixtures restore original state after tests
- **Readability:** Clear intent from fixture names
- **Maintainability:** Changes to test infrastructure happen in one place

### Pristine Output Policy

**All test output must be pristine to pass.**

This means:

- No warnings in test output
- No deprecation messages
- No logging pollution
- Clean, readable test results

If logs are supposed to contain errors (e.g., testing error handling), those errors must be captured and tested explicitly, not just allowed to pollute the output.

## Test Database

Test database/service needs by level:

- **Development/Manual Testing:** PostgreSQL on port 54321
- **Integration/E2E/Contract/BDD Tests:** PostgreSQL on port 54322 (isolation from manual testing)
- **Unit Tests:** `FakeUnitOfWork` or plain objects — no database, no Redis
- **Component Tests:** `FakeUnitOfWork` + in-memory cachelib sessions — no database, no Redis

### Parallel Execution with pytest-xdist

When running with `-n auto` (or any `-n <count>`), each xdist worker gets its own database:

- Worker `gw0` uses `opendlp_test_gw0`, worker `gw1` uses `opendlp_test_gw1`, etc.
- Databases are created automatically at session start and dropped after the test session
- When running without `-n`, tests use the default `opendlp` database as before
- BDD tests are excluded from parallel execution (they manage their own server processes)

## Writing Good Tests

### Test Naming

Use descriptive test names that explain what is being tested:

```python
# Good
def test_user_can_create_assembly_with_organiser_role():
    ...

# Bad
def test_create_assembly():
    ...
```

### Test Structure

Follow the Arrange-Act-Assert pattern:

```python
def test_user_registration_creates_user():
    # Arrange
    email = "newuser@example.com"
    password = "secure123"  # pragma: allowlist secret

    # Act
    user = register_user(email, password)

    # Assert
    assert user.email == email
    assert user.check_password(password)
```

### Test Independence

Each test should be independent and not rely on state from other tests:

```python
# Good - uses fixtures to set up state
def test_user_can_delete_assembly(user, assembly):
    delete_assembly(assembly.id, user.id)
    assert get_assembly(assembly.id) is None

# Bad - assumes assembly exists from previous test
def test_user_can_delete_assembly():
    delete_assembly("some-id", "some-user-id")  # Where did this come from?
```

### Every change to a project is logged

An automatic fixture, `activity_guard`, fails a test in which a request or task
changed a project and recorded nothing for its [activity log](activity-log.md#the-check-that-nothing-is-missed).
Set up test data with a UnitOfWork of the test's own,
`SqlAlchemyUnitOfWork(postgres_session_factory)`, not with `bootstrap()`: the
guard takes the second for an entrypoint's. See
[If the check fails](activity-log.md#if-the-check-fails).

### Mocking Policy

**Some boundaries have fakes: use them.** Don't mock these by hand:

| Boundary      | Fake                                          | Fixture        |
| ------------- | --------------------------------------------- | -------------- |
| Email         | `FakeEmailAdapter`                            | `email_outbox` |
| Celery        | `RecordingTaskRunner` / `BlockingTaskRunner`  | `task_runner` / `blocking_task_runner` |
| UnitOfWork    | `FakeUnitOfWork` over a `FakeStore`           | `fake_store`   |
| Google Sheets | `FakeGSheetExportTarget`, `FakeGSpreadClient` | (per test)     |

A service test passes a `FakeEmailAdapter()` and asserts on its `.sent` list. A
Flask test asserts on `email_outbox.sent`: the component and e2e apps send
through it, so nothing needs patching. Set `email_outbox.succeed = False` (or
build `FakeEmailAdapter(error=...)`) to drive the paths where sending fails. A
test that builds its own app calls `install_email_outbox(app, email_outbox)`.
Collection fails if a test patches `get_email_adapter` or mocks `send_email`.

Every test gets a fresh `RecordingTaskRunner` as the process's task runner,
so the services, routes and event handlers in a test all send to it and nothing
reaches Celery. Assert on `task_runner.submitted` (each has a `name`, the
`kwargs` a worker would receive and the publish `options`); drive what a task
reports with `task_runner.finish(task_id, value=...)`, `fail(task_id, error=...)`
and `set_state(task_id, "STARTED")`; set `task_runner.fail_dispatch` to an
exception to test a broker failure.

To have the task actually run, request `blocking_task_runner` instead. It
installs a `BlockingTaskRunner` over the test database, which runs each task in
the test's own process, through Celery's `Task.apply`, as it is sent: a route
or service starts a selection and the test reads back the result, with no
worker. The runner hands every task its `uow_factory`, so it is not tied to the
database: `BlockingTaskRunner(lambda: FakeUnitOfWork(store=store))` runs a
database selection on a shared `FakeStore`, in a unit test, as
`tests/unit/test_blocking_task_runner_fake_uow.py` does. It does not need Redis: a task reports its progress through its
`SelectionRunRecord`, never Celery's result backend. A Google Sheets task needs
a data source that can be pickled, which a `Mock` cannot. Wrap a real,
unconnected `GSheetDataSource` in a `CSVGSheetDataSource`, as
`tests/integration/test_blocking_task_runner.py` does. Countdowns and time
limits are ignored. A test of one task's own behaviour - a particular data
source, a failure inside the task - calls the steps in
`service_layer/selection_run.py`, or the task function directly with
`uow_factory=` (`uow_factory_over(postgres_session_factory)`, or the
`postgres_uow_factory` fixture); the blocking runner is for testing a flow end
to end.

Collection fails if a test patches
`.delay`, `.apply_async`, `AsyncResult` or `revoke`, except in the adapter's own
tests, or `update_state`, which no task calls.

When you add an adapter for a new boundary, write its fake in `tests/fakes/`,
give it a fixture, and add a row here.

**Mock only at the boundary.** Where there is no fake, mock things the system
genuinely talks to over a boundary: OAuth providers, the
`sortition-algorithms` library, the clock, and (where unavoidable) the password
hasher. **Never** mock the UnitOfWork, a repository, or an internal service
function — drive the real code over a `FakeUnitOfWork` instead.

**Prefer state-based over interaction-based assertions.** Assert on the resulting
state (the `FakeStore`, the rendered response) rather than `mock.assert_called_with(...)`.
Interaction assertions re-encode the implementation and are brittle; state
assertions survive refactors and exercise the real collaborators.

## Continuous Integration

All tests are run in CI on every pull request. Tests must pass before code can be merged.

The CI pipeline:

1. Runs linting and type checking
2. Runs unit tests
3. Runs component tests (Flask over `FakeUnitOfWork`)
4. Runs contract tests (fake + SQL backends)
5. Runs integration tests (with PostgreSQL)
6. Runs e2e tests
7. Runs BDD tests (headless mode)
8. Generates coverage reports
