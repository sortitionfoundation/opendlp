# Background Tasks

OpenDLP uses Celery for background task processing, enabling long-running operations like stratified selections to run asynchronously without blocking the web interface.

## Overview

The background task system provides:

- **Asynchronous execution** - Long-running tasks don't block HTTP requests
- **Progress tracking** - Real-time status updates for running tasks
- **Failure detection** - Automatic detection and handling of task failures
- **Timeout enforcement** - Configurable timeouts to prevent runaway tasks
- **Task monitoring** - Health checks and cleanup for orphaned tasks

## Architecture

### Components

1. **Celery Workers** - Execute background tasks
2. **Celery Beat** - Schedules periodic tasks (cleanup, monitoring)
3. **Redis** - Message broker and result backend
4. **Flask Application** - Submits tasks and polls status
5. **PostgreSQL** - Stores task status and results

### Task Flow

```
User Action → Flask Route → Submit Celery Task → Worker Executes → Update Status → User Sees Result
                                    ↓
                              Redis Queue
```

## Task Implementation

Tasks are defined in `src/opendlp/entrypoints/celery/tasks.py`, and the
selection tasks are thin. Each one claims its run (`_claim_assembly_for_writing`
or `_start_unclaimed_run`), installs the run log, and calls the steps in
`src/opendlp/service_layer/selection_run.py`: load, select, write. It opens a
UnitOfWork around each step that touches the database and holds none while the
algorithm runs. A step that fails returns a `RunFailure` (a line for the log and
the message the user sees), which the task records with `fail_run`. A run that
succeeds is finished with `record_db_selection` (database) or `complete_run`.
Both of those, and `fail_run`, lock the record first and leave a run that was
cancelled or failed meanwhile as it is. The service that starts a task creates
its `SelectionRunRecord` before sending it.

### Current Tasks

#### load_gsheet

Loads the targets and respondents from a Google Sheets spreadsheet, so the
organiser can check them before a selection. It only reads, so it does not
claim the assembly.

**Parameters:**
- `data_source` - The spreadsheet, as a `GSheetDataSource` (or a
  `CSVGSheetDataSource` in tests)
- `settings` - `sortition_algorithms` settings

**Steps:** `load_gsheet_selection_data`, then `complete_run`.

**Status tracking:** `SelectionRunRecord` with task type `load_gsheet` or
`load_replacement_gsheet`.

#### run_gsheet_select

Runs stratified selection against a Google Sheets spreadsheet and writes the
selected and remaining tabs back to it, for an initial or a replacement
selection.

**Parameters:**
- `data_source` - The spreadsheet
- `number_people_wanted` - How many to select
- `settings` - `sortition_algorithms` settings
- `test_selection` - Skip the fair algorithm
- `gen_rem_tab` - Whether to write a remaining tab
- `for_replacements` - Whether this is a replacement selection

**Steps:** `load_gsheet_selection_data`, `run_selection`,
`write_gsheet_selection`, then `complete_run` with the selected ids. The tabs
are written to Google before the record completes, so a run cancelled while
they were written keeps its status, and its log says the tabs were written.

**Status tracking:** `SelectionRunRecord` with task type `select_gsheet`,
`test_select_gsheet` or `select_replacement_gsheet`.

#### run_db_select

Runs stratified selection against the respondents held in the database, for
both an initial selection and a replacement selection.

**Parameters:**
- `assembly_id` - The assembly whose respondents and targets to use
- `number_people_wanted` - How many to select
- `settings` - `sortition_algorithms` settings, keyed on `external_id`
- `test_selection` - Skip the fair algorithm (initial selection only)
- `targets_snapshot` - Optional. When set, this is a **replacement selection**:
  the features come from the snapshot (the targets still to fill, as reviewed
  in the dialog) instead of the stored target categories, and the respondents
  already selected or confirmed are handed to the algorithm so nobody from
  their households is picked.

**Status tracking:** `SelectionRunRecord` with task type `select_from_db`,
`test_select_from_db` or `select_replacement_from_db`. A replacement run keeps
the reviewed targets in `targets_used` (each value carrying the calculated
`calculated_min`/`calculated_max` next to the used `min`/`max`, the overall
targets and how many places were `held`) and the headline arithmetic under
`settings_used["replacement"]`. Selected respondents get the run's task id as
their `selection_run_id`, which is how a later replacement round is told apart
from the initial selection.

**Steps:** `load_db_selection_data`, `run_selection`, then
`record_db_selection`. Messages for the user go to a `RunLog` (`DatabaseRunLog`
in the task, `RecordingRunLog` in a test) as they happen. The outcome is
written once, at the end:
`record_db_selection` marks the selected respondents and completes the record
in the same transaction, under the record's lock. If the run was cancelled or
failed while the algorithm ran, it marks nobody and adds a line to the log
saying the result was not saved.

#### manage_old_tabs

Lists, or deletes, the output tabs that earlier selections left in a Google
Sheets spreadsheet. A listing only reads; a delete writes, so it claims the
assembly.

**Parameters:**
- `data_source` - The spreadsheet
- `dry_run` - `True` to list the tabs, `False` to delete them

**Steps:** `manage_gsheet_old_tabs`, then `complete_run`.

**Status tracking:** `SelectionRunRecord` with task type `list_old_tabs` or
`delete_old_tabs`.

#### auto_export_respondents

Rewrites an assembly's respondent export tab in Google Sheets after its
respondents, or their schema, changed. Only runs for assemblies where an
organiser has ticked "Automatically export" on a successful Google Sheets
export.

**How it is queued:** every service that changes what the export would
contain records a domain event on the UnitOfWork:
`uow.record(events.RespondentsChanged(assembly_id))`, or
`RespondentSchemaChanged` for a change to the fields. The handler for both,
`respondent_auto_export.handle_respondents_changed`, checks in the caller's
transaction that auto-export is on and registers
`schedule_auto_export(assembly_id)` to run once that transaction has
committed. A change that rolls back queues nothing. See
[Domain events](architecture.md#domain-events-and-after-commit-side-effects).

`schedule_auto_export` sets a per-assembly `auto_export_pending:<id>` key in
Redis (`SET NX`) and queues the task with a 30-second countdown; while the key
is set, further requests are folded into the queued run. The countdown is only
a debounce: the change is already committed when the task is queued. Under
continuous change an assembly exports at most about once every 30 seconds.
`schedule_auto_export` never raises - a failure to schedule is logged and the
change that asked for it has already gone through.

**What it does:** takes a per-assembly Redis lock (re-queues itself if another
run holds it; this is its own lock, separate from the one-writing-task rule
below, because it writes a different spreadsheet), deletes the pending key, re-reads the saved config (so a run
queued before the organiser pressed "Stop automatic export" does nothing),
and writes every respondent matching the saved status filter to the saved
tab. There is no `SelectionRunRecord` and no acting user.

Deleting the pending key before the read means a change that asks for an
export after the delete gets a fresh run, and a change folded into this run
asked before the delete - and had committed before it asked - so the read
sees it. One gap remains: scheduling happens at most once, so a web or worker
process that dies between its commit and the scheduling call loses that
request, and the sheet is stale until the next change.

**Failures:** an `ExportTargetError` (sheet unshared, deleted, API error or
rate limit) is retried up to 3 times with exponential backoff and jitter.
Each attempt logs a warning with the `assembly_id`; the last one logs an
error. Nothing is shown to the organiser yet - recording failures in the
database so they can be seen in the UI, and switching auto-export off after
repeated permanent failures, are follow-up work.

**Parameters:**
- `assembly_id` - The assembly whose respondents to export
- `uow_factory` - Optional, for tests; every task takes one
- `target_factory` - Builds the Google Sheets target from a URL; tests pass a fake
- `redis_client` - Optional, for tests

#### cleanup_orphaned_tasks (Periodic)

Automatically detects and marks failed tasks as FAILED.

**Frequency:** Every 5 minutes

**Purpose:** Catches tasks that crashed without updating their status

## Dispatching a task

The service layer never imports Celery. It starts tasks through the
`TaskRunner` port in `src/opendlp/service_layer/task_runner.py`, which has one
method per task, so mypy checks every argument. Services take it as a
`task_runner=` parameter, entrypoints pass `bootstrap.get_task_runner()`, and
event handlers get it from `bootstrap.default_event_handlers()`. The real
adapter is `CeleryTaskRunner` in `src/opendlp/entrypoints/celery/runner.py`.

**A task method does not send anything.** It pickles its arguments there and
then, and returns a `Dispatch`: a function that publishes the task when called.
A task argument that cannot be pickled therefore raises in the service, inside
the request's transaction, rather than on the way to the broker. Nothing
reaches the broker until the `Dispatch` is called.

**Our id is the Celery id.** A start function sets
`record.celery_task_id = str(task_id)` and the runner publishes with
`task_id=str(task_id)`, so the record is written once. Rows from before this
have their own Celery-generated ids, which is why `status()` and `revoke()`
still read `celery_task_id` rather than deriving it.

**When the task is sent** depends on whether someone is waiting on it:

- **A task a user started** (the `start_*` functions in `sortition.py`) goes
  through `_commit_and_dispatch(uow, record, dispatch)`. It commits the
  `SelectionRunRecord` - so the worker can find it - then calls the dispatch.
  If publishing fails, it marks the record FAILED in the same unit of work and
  raises `TaskDispatchError`, whose message the route flashes. The assembly is
  not held by a task that will never run, and the organiser can try again.
- **A side effect nobody waits on** (the automatic respondent export) is sent
  from a `uow.after_commit` callback, so it only goes if the change commits,
  and a failure is logged and swallowed rather than failing someone else's
  request.

A publish can only fail on the way to Redis: Redis unreachable (Celery retries
the publish for about a second first), a misconfigured broker, or an argument
that will not pickle - and that last one is caught when the task is prepared. A
dead or stuck worker is not a dispatch failure: the publish succeeds and the
record waits in PENDING until the cleanup job fails it.

**Asking after a task:** `task_runner.status(celery_task_id)` returns a
`TaskStatus` (`state`, `value` once it has succeeded, `error` once it has
failed). It reads the stored result rather than calling `AsyncResult.get()`,
so it is safe from inside a worker. `task_runner.revoke(celery_task_id)` stops
one.

**Adding a task** means a method on `TaskRunner`, on `CeleryTaskRunner`, and on
`RecordingTaskRunner` in `tests/fakes/tasks.py` (which `BlockingTaskRunner`
inherits). Tests use the `RecordingTaskRunner` every test is given, or the
`BlockingTaskRunner` to run the task in-process; see the Mocking Policy in
[testing.md](testing.md#mocking-policy).

**Renaming a task** must leave its broker name alone. Celery names a task after
its module and function, and that name is what the broker message carries. A
message the old code queues just before a deploy is picked up by the new
worker, which rejects a name it does not know, so the run sits in PENDING until
the cleanup job fails it. When you rename the function, set
`@app.task(name=...)` to the old name - as `run_gsheet_select` and
`run_db_select` do, still answering to `...tasks.run_select` and
`...tasks.run_select_from_db` - and add it to `TestBrokerNames` in
`tests/unit/test_celery_task_runner.py`. Renaming the port method alone needs
none of this; only the Celery task's name goes over the wire.

## One writing task per assembly

Two background tasks that write to the same assembly must never run at the
same time. "Write" means changing respondent rows in the database or writing
to the assembly's selection spreadsheet. Tasks on different assemblies run
freely, and tasks that only read never block and are never blocked.

| Task | Run record task type | Writes | Guarded |
|---|---|---|---|
| `load_gsheet` | `LOAD_GSHEET`, `LOAD_REPLACEMENT_GSHEET` | nothing | no |
| `run_gsheet_select` | `SELECT_GSHEET`, `TEST_SELECT_GSHEET`, `SELECT_REPLACEMENT_GSHEET` | spreadsheet output tabs | yes |
| `run_db_select` | `SELECT_FROM_DB`, `TEST_SELECT_FROM_DB`, `SELECT_REPLACEMENT_FROM_DB` | respondent rows | yes |
| `manage_old_tabs(dry_run=True)` | `LIST_OLD_TABS` | nothing | no |
| `manage_old_tabs(dry_run=False)` | `DELETE_OLD_TABS` | spreadsheet (deletes tabs) | yes |
| `auto_export_respondents` | none | the respondent export spreadsheet | no (its own Redis lock) |

"Reset to pool" is not a task but is a bulk write to respondent rows, so it is
guarded too. The guarded set is `WRITING_TASK_TYPES` in
`domain/value_objects.py`; a task type added later must be classified there.

**The run record is the lock.** Whether a writing run is unfinished on an
assembly is already in the `selection_run_records` table, and every failure
path keeps it current: the task marks its record, the failure callback marks
FAILED, cancel marks CANCELLED, and the cleanup job marks FAILED after a
crash, a timeout, or an hour stuck in PENDING. A Redis lock was rejected
because no TTL suits a task that may run for hours, and a cancel with
terminate or a SIGKILL never releases it.

The check lives in `service_layer/writing_guard.py` and runs in three places:

1. **Submit time.** Each writing `start_*` function in
   `service_layer/sortition.py`, and `reset_selection_status`, call
   `refuse_if_writing_run_unfinished` before inserting their record. It takes
   a Postgres transaction-scoped advisory lock keyed on the assembly id
   (`UnitOfWork.lock_assembly_for_write`), then queries unfinished writing
   runs. Two concurrent submits serialise on the lock, so the second sees the
   first's PENDING record. The lock is released at commit or rollback.
2. **Worker start.** `run_gsheet_select`, `run_db_select` and
   `manage_old_tabs(dry_run=False)` call `_claim_assembly_for_writing` before
   reading any data. Under the same lock it looks for unfinished writing runs
   other than itself; if any, it marks its own record FAILED with a message
   naming the task that holds the assembly and returns. Otherwise it moves its
   record to RUNNING. It does not re-queue: a second run is almost never what
   the user wanted. A record that is no longer PENDING when the worker gets to
   it - cancelled, failed as stuck, or failed because its publish was reported
   lost but in fact arrived - is left alone and the task returns at once.
   The read-only tasks, `load_gsheet` and `manage_old_tabs(dry_run=True)`, take
   no claim, but call `_start_unclaimed_run`, which makes the same PENDING check
   before moving the record to RUNNING.
3. **The page.** A refused start raises `SelectionAlreadyRunning`, an
   `InvalidSelection` that carries the blocking run's id and type. The
   selection routes catch it and redirect into that run's progress modal with
   an explanatory flash, which is where the cancel button is.

## Task Status Tracking

Task status is stored in `SelectionRunRecord` domain objects with the following states:

- **PENDING** - Task submitted but not yet started
- **RUNNING** - Task currently executing
- **COMPLETED** - Task finished successfully
- **FAILED** - Task failed or crashed
- **CANCELLED** - A user stopped it

### Status Fields

- `status` - Current task state
- `progress` - The algorithm's current phase and how far through it is, while it runs
- `log_messages` - List of progress messages
- `error_message` - User-friendly error description
- `created_at` - Task submission time
- `completed_at` - Task completion/failure time
- `celery_task_id` - Celery task identifier

### Writing to a run record

A run record has more than one writer at once: the worker logs as it goes,
while a user can cancel it and any polling page can fail it as timed out. Each
writer used to load the record, change it and write it back, and at READ
COMMITTED a write made in between was silently lost. So no writer does that
any more. There are three kinds of write, each with its own repository method:

- **A log line** goes through `uow.selection_run_records.append_log(task_id, *messages)`,
  or, from a service that is running a task, through the `RunLog` port
  (`service_layer/run_log.py`) it was given,
  which appends in SQL without reading the record. Two writers appending at
  once both keep their lines. Never append to `record.log_messages`:
  `just check` fails if anything outside the SQL repository does.
- **Progress** goes through `set_progress(task_id, progress)`, which only
  writes while the run is RUNNING, so progress that arrives late cannot put a
  progress bar back on a finished run.
- **A change of status** (claiming a run, finishing it, cancelling or failing
  it) reads the record with `get_for_update(task_id)`, a `SELECT … FOR UPDATE`
  that waits for any other writer and re-reads the row. The writer then checks
  `record.has_finished` and leaves a finished run alone.

Writing a log line never changes the status: the claim moves a run to RUNNING
once, at the start. A worker that carries on after its run was cancelled or
failed can still add to the log, but `_update_selection_record` writes nothing
else to a finished run.

## Task Timeout Configuration

Tasks can be configured with a timeout to prevent them from running indefinitely:

```bash
# In .env or environment variables
TASK_TIMEOUT_HOURS=24
```

When a task exceeds the timeout, it is automatically marked as FAILED.

**Default:** 24 hours if not specified

A record still PENDING after `PENDING_TASK_TIMEOUT_MINUTES` (60, a constant in
`config.py`, not an environment variable) is also marked FAILED. A writing
task moves its record to RUNNING as its first act, so PENDING that long means
the worker never picked the task up, usually a Celery message lost between
submit and worker. Left alone, that record would block every other writing
task on its assembly until the 24-hour timeout.

## Task Failure Detection

OpenDLP implements multiple layers of failure detection to handle different failure scenarios:

### 1. Progress Endpoint Checks (Reactive)

When users poll for task progress, the system checks Celery task state and updates the database if the task has failed.

**Handles:**
- Tasks that failed gracefully
- Tasks that timed out
- Tasks forgotten by Celery

### 2. Celery Failure Callbacks (Proactive)

Tasks register failure callbacks that automatically update the database when a Python exception occurs.

**Handles:**
- Unhandled exceptions in task code
- Graceful failures with stack traces

### 3. Periodic Cleanup Job (Safety Net)

A scheduled task runs every 5 minutes to scan for orphaned tasks and mark them as FAILED.

**Handles:**
- Hard crashes (SIGKILL, OOM)
- Worker crashes
- Tasks that died without updating status
- Tasks still PENDING after an hour (see Task Timeout Configuration)

**Implementation:** See `../docs/task_monitoring.md` for detailed architecture and implementation plan.

## Running Background Tasks

### Development

Start Celery worker:

```bash
# Terminal 1: Start Flask app
just run

# Terminal 2: Start Celery worker
celery -A opendlp.entrypoints.celery.app worker --loglevel=info

# Terminal 3: Start Celery beat (for periodic tasks)
celery -A opendlp.entrypoints.celery.app beat --loglevel=info
```

### Production with Docker

All services are managed by Docker Compose:

```bash
docker compose -f compose.production.yaml up -d
```

Services:
- `app` - Flask application (Gunicorn)
- `app_celery` - Celery worker
- `app_celery_beat` - Celery beat scheduler
- `postgres` - PostgreSQL database
- `redis` - Redis message broker

See [docs/docker.md](docker.md) for detailed Docker setup.

## Monitoring Tasks

### View Task Status

In Flask routes or templates:

```python
from opendlp.bootstrap import get_flask_uow
from opendlp.service_layer.sortition import get_selection_run_status

with get_flask_uow() as uow:
    status = get_selection_run_status(uow, task_id)
    print(f"Status: {status.status}")
    print(f"Progress: {status.progress_percentage}%")
    print(f"Messages: {status.log_messages}")
```

### View Celery Logs

```bash
# Development
# Check terminal running celery worker

# Production (Docker)
docker compose -f compose.production.yaml logs app_celery -f
docker compose -f compose.production.yaml logs app_celery_beat -f
```

### Check Task Health

The cleanup job logs task health checks:

```bash
docker compose -f compose.production.yaml logs app_celery_beat | grep cleanup
```

## Error Handling

### User-Facing Errors

When tasks fail, users see:
- Clear error message in the UI
- Option to retry the operation
- Link to contact support if issue persists

Error messages are internationalized and use translation codes from the sortition-algorithms library. See [docs/sortition_error_translations.md](sortition_error_translations.md).

### Technical Errors

Technical details are logged but not shown to users:
- Full stack traces in Celery logs
- Celery task state information
- Database query errors
- External service failures

## Performance Considerations

### Task Concurrency

Configure worker concurrency based on server resources:

```bash
# 4 concurrent tasks
celery -A opendlp.entrypoints.celery.app worker --concurrency=4

# Auto-scale based on load
celery -A opendlp.entrypoints.celery.app worker --autoscale=10,3
```

### Memory Usage

Long-running selection tasks can use significant memory. Monitor worker memory and adjust Docker memory limits if needed:

```yaml
# compose.production.yaml
app_celery:
  mem_limit: 2g
  mem_reservation: 1g
```

### Task Retries

Tasks can be configured to retry on failure:

```python
@app.task(bind=True, max_retries=3, default_retry_delay=60)
def my_task(self):
    try:
        # Task code
        pass
    except Exception as exc:
        # Retry after 60 seconds
        raise self.retry(exc=exc)
```

## Best Practices

1. **Keep tasks idempotent** - Tasks should be safe to retry
2. **Update progress frequently** - Give users feedback on long-running tasks
3. **Handle errors gracefully** - Catch exceptions and return user-friendly messages
4. **Set reasonable timeouts** - Prevent tasks from running forever
5. **Monitor task queue depth** - Alert if too many tasks are pending
6. **Log important events** - Make troubleshooting easier

## Further Reading

- Task monitoring implementation: `../docs/task_monitoring.md`
- Celery documentation: https://docs.celeryproject.org/
- Redis configuration: https://redis.io/documentation
- Architecture decision record: `../docs/adr/0012-background-task-runner.md`
