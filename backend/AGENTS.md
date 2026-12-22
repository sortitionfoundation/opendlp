# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

OpenDLP (Open Democratic Lottery Platform) is a Flask web application for supporting Citizens' Assemblies through stratified selection processes. The project follows Domain-Driven Design principles from "Architecture Patterns with Python" with clear separation between domain models, adapters, service layer, and entrypoints.

## Architecture

Key architectural principles:

- Domain models are plain Python objects, testable without Flask/SQLAlchemy
- SQLAlchemy mappings use `map_imperatively()` in adapters
- Users/Organisers are separate aggregates from Assembly/Registrants
- Extensive use of JSON columns for flexible data storage
- Use existing Flask extensions for security (flask-login, flask-session, etc.)

## Project Structure

**Note:** The repository has a monorepo structure. When running Claude from the `backend/` directory:

- The git root and `.git/` directory are in the parent directory (`opendlp/`)
- The `.secrets.baseline` file is also in the parent directory, not in `backend/`
- Git operations and secret scanning use the parent directory context

## Development Commands

### Package Management

All Python packages are managed with `uv` - **never use pip, poetry, or other package managers**.

### System Dependencies (Apple Silicon Macs)

No additional system dependencies are required. The sortition-algorithms library uses HiGHS for optimization, which is bundled with the `highspy` Python package and works natively on Apple Silicon.

### Testing and Quality

```bash
# Run all tests with coverage - note this can take 10 minutes or more.
# This runs everything (non-BDD then BDD) in a SINGLE serial process, so it is
# always safe - nothing runs concurrently against the database.
just test

# Run all non-BDD tests with up to 8 parallel processes. No coverage - it adds
# ~55% to the run; CI and `just test` still measure it, and
# `just test-nobdd-cov` produces a local HTML report.
just test-nobdd
# which is
uv run python -m pytest --tb=short --ignore=tests/bdd -n auto --maxprocesses=8

# Run the JavaScript unit tests only (vitest, no browser - seconds)
just test-js
# the `just test` targets depend on this, so it runs first and fails fast

# Watch tests on file changes
just watch-tests

# Run the BDD tests headless (CI=true forces headless Playwright)
just test-bdd-headless
# which is roughly
CI=true uv run pytest tests/bdd/

# IMPORTANT: the non-BDD and BDD suites share the same database, and test-nobdd
# runs parallel workers. So NEVER run two test invocations at the same time -
# e.g. `just test-nobdd` and `just test-bdd-headless` concurrently would clobber
# each other's database state. To split a run, do them one after the other:
#   just test-nobdd && just test-bdd-headless
# (`just test` is safe on its own because it is a single serial process.)

# Run all quality checks (linting, type checking, dependency analysis)
just check
```

Full test runs can take many minutes. Recommend piping output to a temporary file to capture test failure details without filling context with full output.

See [docs/testing.md](docs/testing.md) for complete testing strategy including contract and BDD tests.

### Running the Application

See [docs/docker.md](docs/docker.md) for complete Docker setup and deployment guide.

### Database Access

```bash
# Connect to PostgreSQL (password: abc123)
just psql

# Manual connection (use port 54321 for local Docker PostgreSQL)
PGPASSWORD=abc123 psql -h localhost -p 54321 -U opendlp -d opendlp
```

## Configuration

Configuration is managed through `src/opendlp/config.py` which loads from environment variables.

See [docs/configuration.md](docs/configuration.md) for complete configuration reference.

## Core Domain Models

### Key Business Rules

- All primary keys are UUIDs
- Users require valid invites for registration
- Global roles: **admin** (sees and manages every assembly, manages users and
  invites), **organiser** (creates assemblies, and sees only the assemblies they
  hold a role on), **user** (sees only the assemblies they hold a role on)
- Assembly roles: assembly-manager, confirmation-caller, read-only
- Creating an assembly makes you its assembly manager
- Ask a permission, not a role - see [Roles and permissions](docs/roles-and-permissions.md). `just check` fails on comparing `global_role` or an `AssemblyRole` outside the permission tables
- A rule about a project's state (archived, say) is a withheld permission, never a second check after the permission check or an argument that overrides one - see [A rule about a project's state](docs/roles-and-permissions.md#a-rule-about-a-projects-state)
- OAuth and password authentication both supported
- A project has one registration page unless its `allow_multiple_registration_pages`
  is on (the switch under the pages list on the Registration tab); it cannot be
  turned off while the project has more than one page. Enforced in
  `registration_page_service`
- A project's address check, while on, keeps a respondent out of selection until
  their address check is OK. Ask `respondent.address_check` (a person's decision
  if there is one, otherwise what the matcher worked out), never
  `address_check_calc` alone. See [The address check](docs/address-check.md)
- Only one task that writes to an assembly (a selection, deleting old tabs,
  reset to pool) may be unfinished at a time; reads never block. See
  [Background Tasks](docs/background_tasks.md#one-writing-task-per-assembly)

## Development Patterns

### Code Style

- Follow Black code style (double quotes preferred)
- All code files start with 2-line ABOUTME comment (but not Markdown files)
- Type hints required (`mypy` configured with strict settings)
- Line length: 120 characters (configured in Ruff)
- Don't use `datetime.utcnow()` - instead use `datetime.now(UTC)` - or `opendlp.utils.aware_utcnow` if you need to pass a function with no arguments
- Prefer the empty string as the default for string arguments, rather than `str | None`
- Empty `except` clauses must include an explanatory comment describing why the exception is being silently ignored

### Internationalization (i18n)

What a user-facing string *says* is covered by [docs/language.md](docs/language.md)
— the glossary (Google Sheets, respondent, target, selection…) and the
conventions for writing UI text. Check it before writing a new string.

All user-facing strings must be wrapped in gettext calls for translation:

- Use `_()` for immediate translation in templates and flash messages
- Use `_l()` for lazy translation in exceptions and class-level definitions
- Import from `opendlp.translations`: `from opendlp.translations import gettext as _, lazy_gettext as _l`
- In templates use: `{{ _('Text to translate') }}`
- Support parameters: `_('Hello %(name)s', name=user.name)`

Two ways to write a msgid that look fine and are not:

- **Never put a bare string literal inside a `_()` call next to a lookup.**
  Babel's extractor takes *every* literal between the parens, so
  `_(ERROR_MESSAGES["parse_error"])` puts the dict **key** into the catalogue as
  a msgid. At runtime `_()` is handed the value, never the key, so the entry is
  dead weight that a translator will nonetheless spend time on. Hoist the lookup
  to a constant - see `src/opendlp/service_layer/error_translation.py`.
- **Never put a lone `%` inside a msgid.** Flask-Babel uses newstyle gettext,
  which runs printf formatting over the result, so `_("Target %")` fails with
  "incomplete format". Concatenate it outside the call: `_("Target") ~ " %"` in
  a template, `_("Target") + " %"` in Python.

A third construct is worse, because it produces no msgid at all:

- **Never render an `Enum` member's `.value` in a template.**
  `{{ assembly.status.value }}` puts a database token on the page. Babel never
  extracts it, so no catalogue can carry it and it stays English in every
  language — while the label beside it translates, which is what makes it hard
  to spot. Give the enum a labels dict instead (`global_role_labels`,
  `assembly_status_labels` in `domain/value_objects.py`), one `_l()` per member,
  exposed to Jinja in `flask_app.py`. See
  [docs/translations.md](docs/translations.md#enum-values-are-not-translatable-strings).

After adding or changing translatable strings, load the `translate-catalogues` skill: it regenerates and checks the catalogues, and explains why the check is not optional.

See [docs/translations.md](docs/translations.md) for translation management workflow.

See [docs/sortition_error_translations.md](docs/sortition_error_translations.md) for translating sortition-algorithms library errors and reports.

### The UnitOfWork convention

**Only entrypoints open `with uow:`.** A Flask route, CLI command or Celery task
builds the UnitOfWork and opens one context around the work of that request.
Everything it calls takes the `uow` and assumes the context is open — nothing
below the entrypoint opens or commits one. Outside its block a UnitOfWork is
inert: `uow.session` and every repository raise `UnitOfWorkError`.

`just check` fails the build if a function that takes a `uow` opens its own
context. See [docs/architecture.md](docs/architecture.md#the-unitofwork-convention)
for why this departs from *Architecture Patterns with Python*, and for the
judgement calls the checker cannot make.

### Events

A service that changes something other parts of the system react to says so
with `uow.record(event)` - it does not call the reaction itself. Events are
frozen dataclasses in `src/opendlp/domain/events.py`, named in the past tense,
carrying ids and never personal data. Handlers are listed in
`src/opendlp/service_layer/handlers.py` and run at once as
`handler(event, uow)`, inside the caller's transaction; one that fails fails
the request.

- A new function that changes a project must record an `ActivityEvent`
  (`src/opendlp/domain/activity_events.py`), which writes the project's activity
  log. A test in which a project changes with nothing logged fails. See
  [The activity log](docs/activity-log.md).
- A new function that creates, changes or deletes respondents must record
  `events.RespondentsChanged(assembly_id)`, or an `ActivityEvent` that extends it; one that changes the respondent
  fields must record `events.RespondentSchemaChanged(assembly_id)`. The
  automatic Google Sheets export depends on it.
- A new function that creates a respondent, or edits one's answers, must call
  `apply_address_check` directly after `apply_derivations`, as the four that
  exist do (the import calls `apply_address_check_to_new` once after its loop). One that forgets leaves its respondents "not checked", which keeps
  them out of every selection while the project's address check is on. See
  [The address check](docs/address-check.md#rules-a-change-must-keep).
- A new function that changes the registration questions, or the headings and
  text among them, must record `events.RegistrationQuestionsChanged(assembly_id)`
  after making its change. The "form is behind" timestamp and the registration
  forms generated from the questions depend on it. See
  [docs/registration-questions-list.md](docs/registration-questions-list.md#keeping-the-form-in-step-with-the-list).
- Anything outside the database (queueing a background task, a Redis key) goes
  in `uow.after_commit(callback)`, so it only happens if the change commits. A
  callback must not touch the database. The exception is a task a user started
  and is waiting on, which `_commit_and_dispatch` sends straight after its
  commit - see [docs/background_tasks.md](docs/background_tasks.md#dispatching-a-task).
- In a unit test, `FakeUnitOfWork` runs no handlers: assert on `uow.events`.

See [docs/architecture.md](docs/architecture.md#domain-events-and-after-commit-side-effects).

### Faking boundaries in tests

In tests, fake email with `FakeEmailAdapter`, or the `email_outbox` fixture in a
Flask test; never patch `get_email_adapter` or mock `send_email`. Celery is faked
by the `task_runner` fixture (a `RecordingTaskRunner` every test already has);
never patch `.delay`, `.apply_async`, `AsyncResult` or `revoke`. See the Mocking
Policy in [docs/testing.md](docs/testing.md#mocking-policy).

### Background tasks

The service layer starts Celery tasks only through the `TaskRunner` port
(`service_layer/task_runner.py`), passed in as `task_runner=`; entrypoints get
it from `bootstrap.get_task_runner()`. Nothing under `domain/` or
`service_layer/` imports `opendlp.entrypoints`, and `just check` fails if
anything does (see [Layering](docs/architecture.md#layering)). A new task needs a method on the port, on
`CeleryTaskRunner` and on `RecordingTaskRunner`. See
[docs/background_tasks.md](docs/background_tasks.md#dispatching-a-task).

A selection task is a thin entrypoint: what it does - load, select, write,
complete or fail the run - is in `service_layer/selection_run.py`, and is tested
there with `FakeUnitOfWork` and `RecordingRunLog`. Put new task logic in a
service step, not in `tasks.py`. See
[Task Implementation](docs/background_tasks.md#task-implementation).

Never append to a `SelectionRunRecord`'s `log_messages` list: use
`uow.selection_run_records.append_log(task_id, ...)`, which appends in SQL so
two writers cannot lose each other's lines. Change a run's status only on a
record read with `get_for_update`. `just check` fails on a list append. See
[Writing to a run record](docs/background_tasks.md#writing-to-a-run-record).

### Database Patterns

- Foreign keys are regular UUID columns (not SQLAlchemy relationships in domain)
- Standard fields as columns, variable data as JSON
- Use imperative SQLAlchemy mapping in adapters
- Database migrations used via Alembic, see [Deployment Guide](docs/deploy.md) for details.
  - Always create migrations with the alembic command, eg: `uv run alembic revision --autogenerate -m "description of changes"`
  - Migrations run while the previous release's code is still serving requests, so they must be backwards compatible. Read [Writing Migrations for Zero Downtime Deploys](docs/deploy.md#writing-migrations-for-zero-downtime-deploys) before writing or changing one. Dropping or renaming a column or table, adding a NOT NULL column without a `server_default`, adding constraints, and writing new enum values all need splitting across two releases.
  - **If a migration or schema change can't be made backwards compatible, flag it explicitly**, in your reply and in the PR description, and say that the release needs `update-with-downtime`. Don't let it through quietly.
  - When adding a new table: also add a corresponding DELETE statement to `_delete_all_test_data()` in `tests/conftest.py`, respecting foreign key ordering (child tables before parent tables). The BDD tests have a similar function `delete_all_except_standard_users()` in `tests/bdd/conftest.py` that also needs updating.

**Important:** When using imperative SQLAlchemy mapping for mypy compatibility, use ORM table column references in repository implementations instead of domain object attributes:

```python
# ✅ CORRECT - use ORM table columns for filtering/ordering
self.session.query(User).filter(orm.users.c.global_role == role)
self.session.query(Assembly).order_by(orm.assemblies.c.created_at.desc())

# ❌ INCORRECT - mypy cannot type-check domain object attributes
self.session.query(User).filter(User.global_role == role)  # mypy error
self.session.query(Assembly).order_by(Assembly.created_at.desc())  # mypy error
```

This approach maintains the separation between domain objects (plain Python) and persistence (SQLAlchemy) while ensuring full type safety. The SQLAlchemy mypy plugin is enabled via `plugins = ["sqlalchemy.ext.mypy.plugin"]` in pyproject.toml.

### Security

- Use mature Flask extensions: flask-login, flask-session, flask-security
- Store sessions in Redis (flask-session)
- Werkzeug.security for password hashing
- Role-based access control throughout
- **Frontend:** Follow [Frontend Security Guidelines](docs/frontend_security.md) for CSP compliance

### JSON responses

- A JSON response body **never** contains `str(e)`. It carries either a literal
  `_("...")` you wrote, or `exc.user_msg()` on an exception that opts in to
  exposing its message via the `CuratedMessage` mixin.
- `OpenDLPError.user_msg()` defaults to a generic message, not `str(self)` — an
  exception message may carry internal detail, so the default assumes it does.
- Catch narrowly; let unexpected exceptions reach the route's outer handler,
  which logs the real error and returns a generic message.
- `error=str(e)` in a **log** call is correct and wanted — the rule is about
  response bodies.
- Changing a response shape means changing three things: the route, its JSON
  Schema in `src/opendlp/schemas/json_api/`, and the recorded API fixture in
  `tests/fixtures/json_api/`. Re-record with `UPDATE_API_FIXTURES=1 uv run pytest`
  and read the diff.
- Never hand-type an API response in a `.test.js` file — load a fixture.
- See [docs/agent/json_api_conventions.md](docs/agent/json_api_conventions.md).

### Logging (PII / secrets)

- Use `structlog.get_logger(__name__)` for all logging (services, adapters, and
  blueprints). Do not use `logging.getLogger` or `current_app.logger` in new code.
- Never log raw PII. Log `user_id` (a UUID), not email/name/etc. Where no UUID
  exists (e.g. pre-auth), hash the value with `log_redaction.hash_email`.
- `log_redaction.censor_pii` redacts emails and sensitive fields from all log
  output as a backstop — treat it as a safety net, not a licence to log PII.
- See [docs/personal-data.md](docs/personal-data.md) for why, and
  [docs/agent/history/617-log-redaction/](docs/agent/history/617-log-redaction/) for the design.

### GDPR and the right to be forgotten

We must support people asking for their details to be deleted, so every persistent copy of someone's details must be easy to find. Our strategy is to **blank the details but keep the row** with its unique ID, so anything referring to that ID keeps a valid reference and learns the details are gone.

It follows that we MUST NOT hold copies of details in long term storage that cannot be easily found and blanked - in particular, no long term copies of uploaded or generated files (eg. CSV or Excel) in the database or on disk. Such files can be held in memory, written to a data attribute in an HTML file sent to a user, put in a download directory that is regularly swept, or cached in Redis.

### Cookies, analytics and third-party scripts

OpenDLP sets two cookies, both exempt from consent, so we have **no cookie banner**. That conclusion rests on premises that are invisible in the code. Adding any cookie, any analytics, or any third-party script or embed may invalidate it.

Before doing any of those, read [docs/personal-data.md](docs/personal-data.md) - it is the canonical reference for cookies, PII logging and erasure, and carries a "what would change the answer" list.

## Further Documentation

### General Documentation

- [Roles and Permissions](docs/roles-and-permissions.md) - Who can do what, and how to ask a permission rather than a role
- [Personal Data](docs/personal-data.md) - Cookies, PII logging, and the right to erasure
- [Account Lockout](docs/account-lockout.md) - What disabling a user account does, and what it does not
- [Analytics](docs/analytics.md) - Why we have none, and the constraints if you add some
- [Testing Strategy](docs/testing.md) - Unit, contract, integration, e2e, and BDD testing
- [Configuration Guide](docs/configuration.md) - Detailed environment variables and config classes
- [Command Line Interface](docs/cli.md) - System administration CLI commands
- [Activity Log](docs/activity-log.md) - What each project's log holds, how to add an event to it, and the check that nothing is missed
- [Background Tasks](docs/background_tasks.md) - Task system architecture and monitoring
- [Monitoring](docs/monitoring.md) - Health endpoints and end-to-end monitor selection feature
- [The Address Check](docs/address-check.md) - Comparing respondents' addresses with the addresses invited: the matcher, the values, the gate on selection, and the rules a change must keep
- [Respondent Field Spec](docs/respondent_field_spec.md) - Hidden JSON endpoint describing an assembly's respondent columns and their valid values
- [Targets and Registration Questions](docs/targets-and-registration-questions.md) - How targets get their data from registration questions, and the invariants that keep selection pairing them
- [Registration Questions List](docs/registration-questions-list.md) - The one ordered list of questions and the headings and text among them: how it is ordered, where new items go, and what reads it
- [Registration Intro Editor](docs/registration-intro-editor.md) - What the visual intro editor keeps, what makes it fall back to HTML, how the intro style adds GOV.UK classes, the thank-you page's choice and variables, and what the auto-reply email's editor leaves out
- [Docker Setup](docs/docker.md) - Docker Compose configurations and deployment
- [Deployment Guide](docs/deploy.md) - Production deployment and reverse proxy setup
- [Language](docs/language.md) - The words the interface uses for things, and the conventions for writing its English text
- [Translation Management](docs/translations.md) - i18n workflow for application strings
- [Sortition Error Translations](docs/sortition_error_translations.md) - Translating sortition-algorithms library errors and reports
- [Postfix Email Configuration](docs/postfix_configuration.md) - SMTP relay setup for production
- [Google Service Account Setup](docs/google_service_account.md) - Google Sheets integration credentials
- [Frontend Security Guidelines](docs/frontend_security.md) - CSP compliance, JavaScript/Alpine.js/CSS patterns
- [Frontend Build Pipeline](docs/frontend_build.md) - Sass/Tailwind/esbuild/vendor asset build and `just` targets
- [Project Specification](docs/spec.md) - Original project specification

### Agent-Specific Documentation

The `docs/agent/` folder contains documentation for AI agents. See [docs/agent/ABOUT.md](docs/agent/ABOUT.md) for the full structure.

**Permanent guidelines (always relevant):**

- [Code Quality Rules](docs/agent/code_quality_rules.md) - Exception handling, complexity, and formatting rules
- [Component Accessibility](docs/agent/component_accessibility.md) - WAI-ARIA, keyboard navigation, focus management
- [Frontend Design System](docs/agent/frontend_design_system.md) - GOV.UK styling, build pipeline, and which OpenDLP logo files to use
- [GOV.UK Components](docs/agent/govuk_components.md) - Component usage and HTML examples
- [Frontend Testing](docs/agent/frontend_testing.md) - Playwright MCP debugging workflows
- [Frontend JS Testing](docs/agent/frontend_js_testing.md) - Vitest, ESLint/Prettier, and where JS tests live
- [JSON API Conventions](docs/agent/json_api_conventions.md) - Response shape, and why a JSON body never contains `str(e)`
- [Migration Notes](docs/agent/migration_notes.md) - Bootstrap to GOV.UK conversion guide

**Before creating or modifying UI components or Alpine.js components:** load the `ui-components` skill. It carries the accessibility requirements and the CSP-compatible Alpine patterns that every component must follow.

**Active development folders** contain specs for current work (e.g., `547-component-redesign/`).

**Historical specs** are in `docs/agent/history/` - consult these only when you need context about past architectural decisions.
