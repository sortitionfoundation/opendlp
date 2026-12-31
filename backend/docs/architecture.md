# OpenDLP Backend Architecture

This document provides a visual and textual overview of the Flask backend architecture, including blueprints, services, adapters, and their relationships.

## Table of Contents

- [High-Level Architecture](#high-level-architecture)
- [Blueprint Overview](#blueprint-overview)
- [The UnitOfWork convention](#the-unitofwork-convention)
- [Layering](#layering)
- [Service Layer Overview](#service-layer-overview)
- [Adapters Layer](#adapters-layer)
- [Background Tasks](#background-tasks)
- [Blueprint-Service Dependencies](#blueprint-service-dependencies)
- [Developer Tools (/backoffice/dev/)](#developer-tools-backofficedev)
- [Observations and Recommendations](#observations-and-recommendations)

---

## High-Level Architecture

The backend follows the DDD layout from _Architecture Patterns with Python_: plain-Python domain objects, imperative SQLAlchemy mappings in adapters, repositories and a UnitOfWork in the service layer, and Flask blueprints as entrypoints.

```mermaid
flowchart TB
    subgraph Entrypoints["Entrypoints"]
        direction LR
        blueprints[Flask Blueprints]
        cli[CLI commands]
        celery_ep[Celery workers]
    end

    subgraph ServiceLayer["Service Layer (service_layer/)"]
        direction LR
        services[Services]
        uow[UnitOfWork]
        repos[Repositories]
    end

    subgraph Domain["Domain (domain/)"]
        direction LR
        domain_models[Plain Python models]
    end

    subgraph Adapters["Adapters (adapters/)"]
        direction LR
        orm[ORM mappings]
        sql_repo[SQL repository impls]
        email_ad[Email, templates, URLs]
        sortition_ad[sortition-algorithms adapters]
    end

    subgraph Infra["Infrastructure"]
        direction LR
        pg[(PostgreSQL)]
        redis[(Redis)]
    end

    Entrypoints --> ServiceLayer
    ServiceLayer --> Domain
    ServiceLayer --> Adapters
    Adapters --> Infra
    celery_ep --> redis
```

Source directories:

```txt
src/opendlp/
    domain/            # Plain-Python domain objects
    adapters/          # SQLAlchemy ORM, email, templates, sortition-algorithms adapters
    service_layer/     # Services, repositories, UnitOfWork, permissions
    entrypoints/
        blueprints/    # Flask blueprints
        celery/        # Celery app + task definitions
        cli/           # Click CLI commands
        flask_app.py   # App factory
```

---

## Blueprint Overview

All blueprints live in `src/opendlp/entrypoints/blueprints/` and are registered in `flask_app.py::register_blueprints`.

### Which design system a blueprint uses

The signed-in pages, the auth pages and Site Admin are built on the Tailwind CSS backoffice design. The public registration pages (`registration`) and the error pages use the GOV.UK Design System. Both use Alpine.js and some HTMX.

The backoffice replaced an earlier set of signed-in GOV.UK pages under `/assemblies/<id>/...`, which have been deleted. Two of their addresses still answer, as redirects in `main`, so old bookmarks keep working: `/dashboard` and `/assemblies/<id>`.

### Blueprint summary

| Blueprint                 | URL prefix                   | Purpose                                                                                        | Auth                 | Routes |
| ------------------------- | ---------------------------- | ---------------------------------------------------------------------------------------------- | -------------------- | ------ |
| `wellknown`               | —                            | robots.txt, security.txt, change-password redirect                                             | Public               | 3      |
| `health`                  | —                            | JSON health check (`/health`, `/health/bdd`, `/health/monitor_selection`)                      | Public               | 3      |
| `registration`            | `/register`, `/r`            | Public registration forms — form render, submit, thank-you, short-URL redirect; bot protection | Public               | ~8     |
| `auth`                    | `/auth`                      | Login, register, password reset, email confirmation, Google/Microsoft OAuth, 2FA verify        | Mixed                | 18     |
| `main`                    | —                            | Landing page; redirects from the retired `/dashboard` and `/assemblies/<id>` addresses         | Mixed                | 3      |
| `profile`                 | — (mounts at `/profile/...`) | Self-service profile, password change, OAuth linking, 2FA setup                                | Login                | 15     |
| `admin`                   | `/admin`                     | User and invite management, admin 2FA controls                                                 | Admin                | 11     |
| `backoffice`              | `/backoffice`                | Assembly dashboard/CRUD, data upload, members, showcase; currently also hosts respondent pages | Login                | 16     |
| `selection`               | `/backoffice`                | The Selection page, its history, and the redirects into it (Tailwind UI)                         | Login                | 5      |
| `gsheet_selection`        | `/backoffice`                | Google Sheets selection, replacement and tab management tasks (Tailwind UI)                      | Login + assembly mgr | 12     |
| `db_selection`            | `/backoffice`                | Database-driven selection (Tailwind UI)                                                          | Login + assembly mgr | 10     |
| `targets`                 | `/backoffice`                | Target categories/values, CSV upload, target checking (Tailwind UI)                              | Login + assembly mgr | 14     |
| `dev`                     | `/backoffice`                | Interactive service-layer docs, frontend pattern showcase (dev builds only)                    | Admin                | 4      |

Notes:

- The `dev` blueprint is only registered when `config.is_production()` is false.
- Backoffice URLs use `/backoffice/project/<id>/...` (note the singular `project`; the older `/backoffice/assembly/<id>/...` redirects there).
- `auth_bp` previously mounted at `/`; it now mounts at `/auth`.

---

## The UnitOfWork convention

**Only entrypoints open `with uow:`.** A Flask route, a CLI command or a Celery
task builds a UnitOfWork and opens exactly one context around the work of that
request. Everything it calls is handed the `uow` and assumes the context is
already open; nothing below the entrypoint opens or commits one.

```python
# Entrypoint: owns the transaction.
uow = bootstrap.get_flask_uow()
with uow:
    assembly = get_assembly_with_permissions(uow, assembly_id, current_user.id)
    respondents = get_respondents_for_assembly(uow, current_user.id, assembly_id)

return render_template(..., assembly=assembly, respondents=respondents)


# Service: assumes the context, never commits.
def get_assembly_with_permissions(uow, assembly_id, user_id):
    """...

    The caller is expected to manage the `uow` context (`with uow: ...`).
    """
    user = uow.users.get(user_id)
    ...
```

Outside its block a UnitOfWork is inert: `uow.session` and every repository
raise `UnitOfWorkError`. `scripts/check_architecture.py` runs in `just check`
and fails the build if a function that takes a `uow` opens its own context.

### Why this departs from *Architecture Patterns with Python*

The book's services each open their own `with uow:`, on the assumption that a
service call is a use case and so is a transaction. In this codebase a request
is routinely several service calls — load the assembly, load its respondents,
load the tab state — and the book's rule makes each of those its own
transaction. That has three consequences:

- **The request is not atomic.** A route that writes twice can leave half its
  work committed.
- **The reads disagree.** Each transaction sees a different snapshot, so a page
  can render a respondent count that never existed.
- **Nesting commits the wrong work.** With a service opening a context inside a
  route that already has one, the *inner* exit commits the route's partial work
  and closes the session. A closed SQLAlchemy session then autobegins a new
  transaction on next use, so the leaked connection sits `idle in transaction`
  holding locks — which is how a parallel test run came to deadlock at teardown.

Moving the boundary up to the entrypoint makes the request the unit of work,
which is what the pattern is for.

### Judgement calls the checker cannot make

- Keep `render_template` and external I/O (a gspread write, an SMTP send)
  **outside** the block. Holding a transaction across the slow part of a request
  is how connection pools run dry.
- A path that only reads still needs the block today, because the repositories
  are bound there. It does not need to be a read-write transaction; see the
  read-only workstream in `docs/agent/history/clean-uow-usage/research.md`.
- Never let a broad `except Exception` swallow a database error inside a block:
  the transaction is poisoned and every statement after it fails somewhere
  unrelated. Catch the domain exceptions.
- `commit_and_reset()` exists for a block that genuinely contains more than one
  logical unit of work. It commits everything pending, including the caller's,
  so reach for it deliberately rather than to make a test pass.
- **A running task's log and progress are written out of band.** A selection
  runs for minutes and the progress dialog polls its `SelectionRunRecord`, so
  each message must commit as it is written, not with the task's own work.
  `DatabaseRunLog` and `DatabaseProgressReporter` (`adapters/sortition_progress.py`)
  open a UnitOfWork of their own for each write. They are the one exception
  to "only entrypoints open one", and they keep it narrow: they only append
  to the log (`append_log`) or set progress (`set_progress`), never the
  status or the result. A run's outcome goes through the task's own
  UnitOfWork. See [Writing to a run record](background_tasks.md#writing-to-a-run-record).

### Domain events and after-commit side effects

Some reactions to a change do not belong in the service that made it. The
automatic respondent export is the first: two dozen service functions change
what the export would contain, and none of them should know that a Google
Sheet exists. Each records an event - `RespondentsChanged(assembly_id)` or
`RespondentSchemaChanged(assembly_id)` - and one handler,
`respondent_auto_export.handle_respondents_changed`, decides what follows. It
reads the export config in the caller's transaction and, if auto-export is on,
registers `schedule_auto_export` to run after the commit. So a change that
rolls back queues nothing, and the task can never run before the change is
there to read.

The registration questions are the second. Every write to the questions, or
to the headings and text among them, records
`RegistrationQuestionsChanged(assembly_id)`, and two handlers run in order:
`form_order.mark_questions_changed` stamps `Assembly.questions_updated_at`
for the "form is behind" warning, then
`registration_form_sync.regenerate_generated_forms` rebuilds the form of every
page that generates its form from the questions. Both write only to the
database, so they need no after-commit callback: the rebuilt forms commit or
roll back with the change to the questions. Changing a page's intro style, and
publishing or reopening it, regenerate that page's form too - by a direct
call, since nothing else reacts to them. See
[registration-questions-list.md](registration-questions-list.md#keeping-the-form-in-step-with-the-list).

The activity log is the third, and the widest: `activity_log_service.record_entry`
is registered for `ActivityEvent`, the base class of every event that belongs in
a project's log, and writes one entry for each. See
[activity-log.md](activity-log.md).

This follows chapter 8 of *Architecture Patterns with Python*, with two
departures. Events are recorded on the UnitOfWork, not on aggregates, because
bulk repository writes have no aggregate to hold them. And handlers run when
the event is recorded, in the caller's transaction, instead of being published
by a message bus after the commit - services do not own the commit here (see
the convention above), so "after the commit" is something a handler asks for
explicitly. There are events but no commands.

How it works:

- `domain/events.py` holds the events, and `domain/activity_events.py` those
  for the activity log: frozen dataclasses, named in the past tense, carrying
  ids and small values and never personal data.
- A service says something happened with `uow.record(event)`. The handlers
  listed in `service_layer/handlers.py` for that event's type, **or for any of
  its base classes**, run there and then as `handler(event, uow)`, inside the
  caller's transaction. So `RespondentEdited`, which is both an `ActivityEvent`
  and a `RespondentsChanged`, writes a log entry and queues the automatic
  export. A handler listed for two of an event's bases runs once.
  `build_event_handlers(task_runner)` builds that table with the adapters the
  handlers need already supplied, and `bootstrap.default_event_handlers()`
  gives it to every UnitOfWork that is not handed its own.
  What a handler writes commits or rolls back with the change that caused the
  event, and an exception from a handler fails the request.
- A handler that needs something done outside the database registers it with
  `uow.after_commit(callback)`. Callbacks run once the commit has succeeded -
  at the end of the block, or at a commit in the middle of it - and are dropped
  on rollback. A callback that raises is logged and never fails the request. A
  callback must not touch the database; the UnitOfWork refuses one that leaves
  work in the session. Work that needs the database goes in a background task
  the callback queues through the `TaskRunner`.
- A callback is run at most once: a process that dies between the commit and
  the callback loses it. Nothing here guarantees delivery.
- `AbstractUnitOfWork` only declares `record`, `after_commit` and `events`. The
  code is in `UnitOfWorkEvents` (`service_layer/unit_of_work_events.py`); each
  UnitOfWork implementation owns one, delegates to it, and tells it when the
  context was entered, committed or rolled back.

A UnitOfWork also holds the **actor**: who is behind the work in progress. The
entrypoint sets it, because only the entrypoint knows, and the activity log is
what reads it. No service takes an extra parameter for it.

- `bootstrap.get_flask_uow()` acts as the signed-in user.
- The public registration form acts as `Actor.public()`, whoever is signed in.
- A Celery task acts as `Actor.system()`, and a selection task then as the user
  who started the run, once it has read the run's record.
- Anywhere else, a CLI command say, calls `uow.act_as(Actor.user(user_id))` or
  `uow.act_as(Actor.system())` itself.
- `with uow.acting_as(actor):` puts part of the work down to someone else.

Recording an `ActivityEvent` with no actor set raises `MissingActorError`, so an
entrypoint that forgets fails in its first test.

Which to reach for:

| The reaction...                                             | Goes in                       |
| ----------------------------------------------------------- | ----------------------------- |
| must be true when the change commits                        | a handler                     |
| must happen only if the change commits, and may fail alone  | an after-commit callback      |
| produces a value the caller needs                           | a direct call, not an event   |

`FakeUnitOfWork` runs no handlers unless it is given some, so a unit test of a
service asserts on `uow.events`. The design and its decisions are in
[docs/agent/event-message-bus/plan.md](agent/event-message-bus/plan.md).

The task itself is the one place that knowingly breaks the "external I/O
outside the block" rule: `run_auto_export` reads the config and respondents,
writes to Google, then records the result and commits, all in one block, with
a 120-second gspread timeout. Today the block only reads before the write, so
it could close before the write and reopen after; it stays as one block
because the next round will record each export's outcome in the database,
and the event work should settle the read → write → commit split for both.

---

## Layering

Dependencies point inwards: entrypoints depend on the service layer, the
service layer on the domain, and never the other way round. Two rules are
checked by `scripts/check_architecture.py` in `just check`:

- nothing under `domain/` or `service_layer/` imports `opendlp.entrypoints`;
- nothing under `domain/` imports `opendlp.bootstrap`.

An import inside a function counts: deferring an import hides a cycle from
Python, but the dependency is still there. A service that needs something an
entrypoint provides - Celery, Flask, the email transport - takes a port as a
parameter instead, and the entrypoint passes the adapter
(`task_runner=bootstrap.get_task_runner()`).

Choosing between production and test adapters is bootstrap's job, so the domain
does not do it either. `AssemblyGSheet.to_data_source()` builds the Google
Sheet's data source and nothing else; the Google Sheets services take a
`GSheetSourceFactory` as `gsheet_source_factory=`, and
`bootstrap.get_gsheet_source_factory()` hands the entrypoints one that reads
CSV files instead when `USE_CSV_DATA_SOURCE` is set, as the BDD tests do.

The checker has no known exceptions. One added to `LAYERING_ALLOWED` needs a
note in `docs/agent/future_work/` saying how it goes away.

---

## Service Layer Overview

All services live in `src/opendlp/service_layer/`. Services depend on repositories accessed through the `UnitOfWork`; they return plain-Python domain objects.

### Service summary

| Module                       | Purpose                                                                                            | Key dependencies                                                            |
| ---------------------------- | -------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `assembly_service`           | Assembly CRUD, GSheet config, CSV config, selection settings                                       | SQLAlchemy, `sortition-algorithms`                                          |
| `target_service`             | Target categories and values: CRUD, CSV import, derived percentages, the bulk save                 | SQLAlchemy, `sortition-algorithms`                                          |
| `respondent_service`         | Respondent CRUD, CSV/row import, attribute analysis                                                | CSV parsing, permissions                                                    |
| `respondent_export_service`  | Build tabular respondent data and export it to CSV or Google Sheets, with status filtering         | `tabular_export`, `gsheet_export`, permissions                              |
| `target_export_service`      | Export targets to CSV or Google Sheets in the columns the targets CSV import reads                 | `tabular_export`, `gsheet_export`, permissions                              |
| `sortition`                  | Background task dispatch for GSheet + DB selection workflows; run status/cancellation/health       | `task_runner`, `sortition-algorithms`, `error_translation`, `report_translation` |
| `selection_run`              | The steps a selection task runs: claim the record, load from the database or a Google Sheet, run the algorithm, write the result, complete or fail the run | `run_log`, `sortition-algorithms`, `sortition_data_adapter`, `error_translation` |
| `run_log`                    | The `RunLog` port: messages a running task shows the user, each visible at once                    | —                                                                           |
| `replacement_targets`        | Replacement selection over the database: the places still to fill, validation, feasibility check  | `sortition-algorithms`, `sortition_data_adapter`, `error_translation`       |
| `user_service`               | User lifecycle, authentication, OAuth linking, assembly role management, profile updates           | email adapter, template renderer, URL generator, `security`                 |
| `invite_service`             | Invite generation (single/batch), validation, revocation, cleanup                                  | user domain, permissions                                                    |
| `permissions`                | Permission checks (`has_project_permission`, `require_project_permission`, …) and decorators       | domain value objects                                                        |
| `two_factor_service`         | 2FA setup/enable/disable/verify, backup code lifecycle                                             | `totp_service`                                                              |
| `totp_service`               | TOTP secret generation, Fernet encryption, QR codes, verification                                  | `pyotp`, `cryptography`, `qrcode`                                           |
| `email_confirmation_service` | Email verification tokens with rate limiting + anti-enumeration                                    | email adapter, template renderer, URL generator                             |
| `password_reset_service`     | Reset tokens, rate limiting, reset emails, cleanup                                                 | `security`, email adapter                                                   |
| `login_rate_limit_service`   | Per-email / per-IP brute-force counters for login                                                  | `redis`                                                                     |
| `registration_bot_protection_service` | Per-IP and per-email rate limiting for public registration form submissions          | `redis`                                                                     |
| `security`                   | Password hashing, verification, strength validation                                                | `werkzeug.security`, vendored validators                                    |
| `target_checking`            | Structured validation mapping `sortition-algorithms` errors to category/value UI annotations       | `sortition-algorithms`                                                      |
| `target_respondent_helpers`  | Shared helpers linking target categories to respondent data                                        | `respondent_service`                                                        |
| `error_translation`          | Translates `sortition-algorithms` errors (including `ParseTableMultiError`) to localized text/HTML | `sortition-algorithms`, `gettext`                                           |
| `report_translation`         | Translates `sortition-algorithms` `RunReport` output to HTML                                       | `sortition-algorithms`, `tabulate`                                          |
| `repositories`               | Abstract repository interfaces (one per aggregate)                                                 | ABC + domain types                                                          |
| `unit_of_work`               | `AbstractUnitOfWork` + `SqlAlchemyUnitOfWork` managing session + repositories (incl. `commit_and_reset()` for multiple units of work in one context) | SQLAlchemy                                                                  |
| `unit_of_work_events`        | `UnitOfWorkEvents`: the events, handler dispatch and after-commit callbacks of one UnitOfWork, which both UnitOfWork implementations delegate to | `handlers` (resolved lazily) |
| `registration_form_sync`     | Rebuilds the registration forms generated from the questions: the `RegistrationQuestionsChanged` handler, and the regeneration the page services call directly | domain `registration_page` |
| `exceptions`                 | Service-layer exception hierarchy (auth, permissions, tokens, invites, OAuth)                      | —                                                                           |
| `db_utils`                   | `create_tables`, `drop_tables`, `seed_database` helpers for dev/test                               | SQLAlchemy                                                                  |

### assembly_service (largest service)

`assembly_service.py` currently bundles several loosely related concerns. Grouped by responsibility:

- **Assembly CRUD & permissions** — `create_assembly`, `update_assembly`, `get_assembly_with_permissions`, …
- **Google Sheets config** — `add_assembly_gsheet`, `update_assembly_gsheet`, `get_assembly_gsheet`
- **CSV config** — `get_or_create_csv_config`, `update_csv_config`, `get_csv_upload_status`
- **Selection settings** — `get_or_create_selection_settings`, …
- **Deletion** — `delete_respondents_for_assembly`

Target management used to live here too. It now has its own module.

### target_service

`target_service.py` owns everything about target categories and values:

- **CRUD** — `get_targets_for_assembly`, `create_target_category`, `add_target_value`,
  `update_target_value`, `delete_targets_for_assembly`, and `save_all_targets`, the bulk save
  the Targets page uses to rename, edit and delete categories and values in one go
- **CSV import** — `import_targets_from_csv`, and the percentage derivation that fills in
  values the spreadsheet did not carry
- **The bulk save** — `save_all_targets`, which is what the targets page posts to: one
  form, one transaction, every error on the page reported in a single pass

### sortition

`sortition.py` orchestrates background tasks for two workflows. It reaches them through the `TaskRunner` port (`service_layer/task_runner.py`), which each function takes as `task_runner=`, and never imports Celery. The Google Sheets functions also take `gsheet_source_factory=`, which builds the data source the task reads the spreadsheet through.

- **Google Sheets:** `start_gsheet_load_task`, `start_gsheet_select_task`, `start_gsheet_replace_load_task`, `start_gsheet_replace_task`, `start_gsheet_manage_tabs_task`
- **Database selection:** `start_db_select_task`, `start_db_replace_task`, `check_db_selection_data`, `generate_selection_csvs`
- **Replacement targets** (in `replacement_targets.py`): `build_replacement_plan` derives the seats still to fill from the stored targets and who already holds a place; `validate_replacement_form` checks the organiser's edits through the library's own rules before a run starts. With `check_feasibility` it also loads what the solver needs, and `run_feasibility_check` then asks the solver whether the targets can be met together from the pool, with the households of people already selected removed, and collects the relaxations it suggests. The solver is slow, so `run_feasibility_check` takes no `uow` and the route calls it after its `with uow:` block has closed. `check_replacement_plan` validates the calculated targets for the dialog as it opens. The verdict informs rather than blocks: the dialog's "Recheck feasibility" button re-runs it over the edited numbers, and "Run Replacement Selection" starts the task regardless
- **Status / control:** `get_selection_run_status`, `get_manage_old_tabs_status`, `cancel_task`, `check_and_update_task_health`, `get_latest_run_for_assembly`

Each start function creates a `SelectionRunRecord` and dispatches a task; see [Background Tasks](#background-tasks) and [Dispatching a task](background_tasks.md#dispatching-a-task).

What the task then does is in `selection_run.py`: `claim_assembly_for_writing` / `start_unclaimed_run`, `load_db_selection_data` / `load_gsheet_selection_data`, `run_selection`, `record_db_selection` / `write_gsheet_selection`, `manage_gsheet_old_tabs`, and `complete_run` / `fail_run`. A step that touches the database takes a `uow`; the others take none, and the task holds no UnitOfWork open while the algorithm runs. Each step logs through the `RunLog` it is given and returns its result or a `RunFailure`.

### user_service

Roughly grouped:

- **CRUD** — `create_user`, `get_user_by_id`, `list_users_paginated`, `update_user`, `get_user_stats`
- **Authentication** — `authenticate_user`, `find_or_create_oauth_user`, `link_oauth_to_user`, `remove_password_auth`, `remove_oauth_auth`
- **Role management** — `assign_assembly_role`, `grant_user_assembly_role`, `revoke_user_assembly_role`, `get_user_assemblies`
- **Profile** — `update_own_profile`, `change_own_password`
- **Invite handling** — `validate_invite`, `use_invite`, `validate_and_use_invite`

---

## Adapters Layer

`src/opendlp/adapters/` contains the concrete implementations that bridge the service layer to infrastructure. Everything outside this package (domain, service layer) stays free of framework dependencies where possible.

| Module                      | Purpose                                                                                                              |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `database.py`               | Engine + session factory construction; `start_mappers()` hook called during bootstrap                                |
| `orm.py`                    | Imperative SQLAlchemy `Table`/`mapper` definitions for domain aggregates                                             |
| `sql_repository.py`         | `SqlAlchemy*Repository` implementations of the abstract repositories in `service_layer/repositories.py`              |
| `email.py`                  | `EmailAdapter` interface + `ConsoleEmailAdapter` and `SMTPEmailAdapter` implementations                              |
| `template_renderer.py`      | `TemplateRenderer` interface + `FlaskTemplateRenderer`; lets services render emails without importing Flask globally |
| `url_generator.py`          | `URLGenerator` interface + `FlaskURLGenerator`; lets services build absolute URLs for emails                         |
| `sortition_algorithms.py`   | `CSVGSheetDataSource` and related adapters wrapping the `sortition-algorithms` library                               |
| `sortition_data_adapter.py` | `OpenDLPDataAdapter` exposing respondent/target data to `sortition-algorithms` for DB-driven selection               |
| `sortition_progress.py`     | `DatabaseProgressReporter` and `DatabaseRunLog` — write a running task's progress and log messages into its `SelectionRunRecord`, each in a transaction of its own |
| `tabular_export.py`         | `TabularData`, `AbstractTabularExportTarget` and the in-memory `CsvExportTarget` for respondent exports              |
| `gsheet_export.py`          | `GSheetExportTarget` — writes a table into a worksheet of an existing spreadsheet via `gspread`                      |

`bootstrap.py` wires these together: it calls `start_mappers()`, builds a session factory, and returns a `SqlAlchemyUnitOfWork` along with an email adapter / template renderer / URL generator selected from config.

It also provides the seam web entrypoints use to obtain a UnitOfWork. `default_uow_factory()` builds a `SqlAlchemyUnitOfWork` over the cached session factory; `create_app(uow_factory=…)` registers a factory on the app (`app.extensions["uow_factory"]`, defaulting to `default_uow_factory`); and routes/decorators/forms call `get_flask_uow()` (or `get_flask_uow_factory()`) to resolve that factory for the current request. Tests can inject a fake factory through `create_app`. CLI code runs outside an app context and calls `bootstrap()` instead. A Celery task takes an optional `uow_factory` and falls back to `default_uow_factory`, so a test can run one over the test database or a `FakeUnitOfWork`.

`get_task_runner()` returns the process's `TaskRunner`: a `CeleryTaskRunner` (`entrypoints/celery/runner.py`, which only bootstrap imports), unless `set_task_runner()` installed another. Entrypoints pass it to the services; `default_event_handlers()` passes it to the event handlers. Tests install a `RecordingTaskRunner` there for every test.

`get_gsheet_source_factory()` returns the `GSheetSourceFactory` (`adapters/sortition_algorithms.py`) the entrypoints pass to the Google Sheets services: a `GoogleSheetSourceFactory`, or a `CSVGSheetSourceFactory` over `CSV_TEST_DATA_DIR` when `USE_CSV_DATA_SOURCE` is set. Unit tests pass the one they want.

---

## Background Tasks

Celery workers live in `src/opendlp/entrypoints/celery/`.

```mermaid
flowchart LR
    gsheet_sel_bp[gsheet_selection]
    db_sel_bp[db_selection]
    sortition_svc[service_layer/sortition.py]
    runner[CeleryTaskRunner<br/>TaskRunner port]
    tasks[entrypoints/celery/tasks.py]
    run_svc[service_layer/selection_run.py]
    pg[(PostgreSQL<br/>SelectionRunRecord)]
    redis[(Redis<br/>broker)]

    gsheet_sel_bp --> sortition_svc
    db_sel_bp --> sortition_svc
    sortition_svc -->|task_runner| runner
    runner -.->|broker| redis
    redis -.-> tasks
    tasks --> run_svc
    run_svc --> pg
```

The task functions in `tasks.py` are thin entrypoints: each claims its run,
opens a UnitOfWork around each step that touches the database, and calls the
steps in `service_layer/selection_run.py`. Task functions registered on the
Celery app:

- `load_gsheet` — fetches respondent data from a Google Sheet into the run record.
- `run_gsheet_select` — runs stratified selection against gsheet-sourced data (used for both selection and replacement).
- `run_db_select` — runs stratified selection directly against database respondents. With a `targets_snapshot` it is a replacement selection: the features come from the snapshot rather than the stored targets, and the people already holding a place are handed to the algorithm so it keeps away from their households.
- `manage_old_tabs` — bulk tab management on a Google Sheet after a selection.
- `cleanup_old_password_reset_tokens` — periodic housekeeping.
- `cleanup_orphaned_tasks` — periodic safety net that marks PENDING/RUNNING rows whose Celery task has died as FAILED.

Progress is surfaced via `DatabaseProgressReporter` and `DatabaseRunLog` (adapters) writing into `SelectionRunRecord` rows, which the blueprints poll via `get_selection_run_status`. Celery's result backend holds only a finished task's return value.

See [docs/background_tasks.md](background_tasks.md) for operational detail.

---

## Blueprint-Service Dependencies

```mermaid
flowchart LR
    subgraph BPs["Blueprints"]
        admin_bp
        auth_bp
        registration_bp
        main_bp
        profile_bp
        backoffice_bp
        dev_bp
        selection_bp
        gsheet_sel_bp[gsheet_selection]
        db_sel_bp[db_selection]
        targets_bp
    end

    subgraph Svc["Services"]
        assembly_svc[assembly_service]
        user_svc[user_service]
        respondent_svc[respondent_service]
        sortition_svc[sortition]
        invite_svc[invite_service]
        two_factor_svc[two_factor_service]
        email_confirm_svc[email_confirmation_service]
        password_reset_svc[password_reset_service]
        totp_svc[totp_service]
        login_rate_svc[login_rate_limit_service]
        reg_bot_svc[registration_bot_protection_service]
        permissions_svc[permissions]
        target_check_svc[target_checking]
        target_svc[target_service]
        report_xl[report_translation]
    end

    admin_bp --> user_svc & invite_svc & two_factor_svc
    auth_bp --> user_svc & email_confirm_svc & password_reset_svc & totp_svc & login_rate_svc
    registration_bp --> reg_bot_svc
    profile_bp --> user_svc & two_factor_svc
    backoffice_bp --> assembly_svc & target_svc & user_svc & respondent_svc & permissions_svc
    dev_bp --> assembly_svc & respondent_svc & permissions_svc

    selection_bp --> assembly_svc & sortition_svc & respondent_svc & report_xl
    gsheet_sel_bp --> assembly_svc & sortition_svc & report_xl
    db_sel_bp --> assembly_svc & respondent_svc & sortition_svc & report_xl
    targets_bp --> assembly_svc & target_svc & target_check_svc

```

### Dependency matrix

|                    | assembly | target | user | respondent | sortition | invite | 2fa | email_conf | pw_reset | totp | rate_lim | bot_prot | perms | target_check |
| ------------------ | :------: | :----: | :--: | :--------: | :-------: | :----: | :-: | :--------: | :------: | :--: | :------: | :------: | :---: | :----------: |
| **admin**          |          |        |  ✓   |            |           |   ✓    |  ✓  |            |          |      |          |          |       |              |
| **auth**           |          |        |  ✓   |            |           |        |     |     ✓      |    ✓     |  ✓   |    ✓     |          |       |              |
| **registration**   |          |        |      |            |           |        |     |            |          |      |          |    ✓     |       |              |
| **main**           |          |        |      |            |           |        |     |            |          |      |          |          |       |              |
| **profile**        |          |        |  ✓   |            |           |        |  ✓  |            |          |      |          |          |       |              |
| **backoffice**     |    ✓     |   ✓    |  ✓   |     ✓      |           |        |     |            |          |      |          |          |   ✓   |              |
| **dev**            |    ✓     |        |      |     ✓      |           |        |     |            |          |      |          |          |   ✓   |              |
| **gsheets**        |    ✓     |        |      |     ✓      |     ✓     |        |     |            |          |      |          |          |       |              |
| **db_sel_bo**      |    ✓     |        |      |     ✓      |     ✓     |        |     |            |          |      |          |          |       |              |
| **targets**        |    ✓     |   ✓    |      |            |           |        |     |            |          |      |          |          |       |      ✓       |

---

## Developer Tools (/backoffice/dev/)

Dev tooling lives in a dedicated `blueprints/dev.py`, registered under `/backoffice` only when `config.dev_tools_enabled()` is true — that is, outside production. All routes additionally check `has_global_admin()`; non-admins get a 404.

**Linking to a dev route from a page production serves.** `url_for()` on an endpoint that is not registered raises, so an unguarded link is a 500 that only appears on a production install. `config.dev_tools_enabled()` is the single answer to "is the dev blueprint here", asked both by the blueprint registration and — as the Jinja global `dev_tools_enabled`, set in `create_app()` — by templates:

```jinja
{% if dev_tools_enabled %}
    <a href="{{ url_for('dev.patterns') }}">…</a>
{% endif %}
```

It is a Jinja global rather than a context processor because macros imported with `{% from %}` render without the template context, and the showcase — the one page production serves that is written with the dev tools in mind — is built out of exactly those. `TestShowcaseOnAProductionInstall` in `tests/component/test_backoffice_general.py` renders the showcase against a production blueprint set to catch a link added without the guard.

Current routes:

- `GET /backoffice/dev` — dev dashboard.
- `GET /backoffice/dev/service-docs` — interactive service-layer docs.
- `POST /backoffice/dev/service-docs/execute` — execute selected service functions against real data.
- `GET /backoffice/dev/patterns` — frontend interactive-pattern showcase (CSP-compatible Alpine.js examples; referenced from CLAUDE.md).

Internal handlers cover a subset of service calls used for manual testing (respondent import, target import, CSV config read/update).

---

## Observations and Recommendations

> _Note (2026-04-16): this section predates the Tailwind backoffice rebuild. Some items are now addressed; others remain open. Review and prune._

### Blueprint observations

| Blueprint                 | Routes | Services | Notes                                                                                   |
| ------------------------- | ------ | -------- | --------------------------------------------------------------------------------------- |
| `admin`                   | 11     | 3        | Well-focused.                                                                           |
| `auth`                    | 18     | 5        | Complex but necessary.                                                                  |
| `main`                    | 3      | —        | The landing page and two redirects from retired addresses.                              |
| `profile`                 | 15     | 2        | Well-focused.                                                                           |
| `backoffice`              | 16     | 4        | Currently hosts respondent pages; dedicated `respondents` backoffice blueprint planned. |
| `selection`               | 5      | 4        | Backoffice UI. Holds the page renderer both task blueprints call.                       |
| `gsheet_selection`        | 12     | 3        | Backoffice UI.                                                                          |
| `db_selection`            | 10     | 6        | Backoffice UI.                                                                          |
| `targets`                 | 14     | 2        | Backoffice UI.                                                                          |
| `dev`                     | 4      | 3        | Non-production only; admin-guarded.                                                     |
| `health`                  | 3      | —        | Public; includes `/health/monitor_selection` (focused, returns 500 on `NOT_CONFIGURED`).|
| `wellknown`               | 3      | —        | Public.                                                                                 |
| `registration`            | ~8     | 1        | Public; hosts all registration form pages; honeypot + timing token + rate limits + noindex. |

### Service observations

| Service                               | Approx. functions | Notes                                                                                       |
| ------------------------------------- | ----------------- | ------------------------------------------------------------------------------------------- |
| `assembly_service`                    | 18                | Assembly CRUD, gsheet config, CSV config, selection settings. Targets now live in `target_service`. |
| `user_service`                        | 18+               | Large but well grouped by responsibility.                                                   |
| `sortition`                           | 12+               | **Could split GSheet vs DB workflows.** Now also shares progress/status helpers with both.  |
| `respondent_service`                  | 4                 | Focused.                                                                                    |
| `invite_service`                      | 7                 | Focused.                                                                                    |
| `two_factor_service` / `totp_service` | 4 / 8             | Clear split between orchestration and crypto.                                               |

### Open recommendations

1. **Split out respondents backoffice blueprint** from `backoffice.py`.
2. **Consider splitting `assembly_service` further** — target management has been split out into `target_service`; CSV config is still a distinct concern sitting alongside assembly CRUD.
3. **Consider splitting `sortition`** — GSheet and DB selection workflows share only status helpers.

### Addressed since the previous version of this doc

- The legacy `*_legacy` blueprints and their `/assemblies/<id>/…` pages are deleted; every signed-in page is under `/backoffice/…` (or `/admin`, `/profile`).
- Dev routes are now in their own blueprint (`blueprints/dev.py`) and only registered outside production.
- Services live in `service_layer/` (previously documented as `services/`).
