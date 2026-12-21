# Future work: run the whole-pool address recheck as a background task

Found by the review of the address check's domain and service layer
(sc-1335, 2026-12-19). Left for later because uploading the invited addresses
after respondents have registered is rare: the list normally goes in first,
when a recheck has nobody to check. Written to be pasted into an issue.

## Problem

`recheck_pool` in `service_layer/address_check_service.py` checks every
respondent of a project again. It runs inside the web request, when the check
is switched on, when the address questions change and on every upload of the
invited addresses.

It loads every respondent, runs the matcher over all of them and writes one
UPDATE for each one that changed. The matcher alone takes about five seconds
for 2,000 respondents in the worst shape measured (30 postcodes of 1,000
addresses each). Tens of thousands of respondents would make it a request of
minutes.

While it runs it holds the lock on the project's invited addresses
(`uow.lock_invited_addresses`), so that a registration cannot match an address
that is being deleted. A registration made during a long recheck therefore
waits for it, holding a web worker. Enough of them waiting would use up the
workers.

Two smaller costs in the same function:

- It loads every selection run record of the project, with its log messages,
  only to count the completed ones. That should be a count in SQL.
- An upload also loads the whole stored list, up to 200,000 rows, to compare it
  with the file: once for the preview and again for the upload.

## What to build

- A Celery task for the recheck, started through the `TaskRunner` port and
  queued in `uow.after_commit`, as
  [Background Tasks](../../background_tasks.md#dispatching-a-task) describes. It
  needs a method on the port, on `CeleryTaskRunner` and on
  `RecordingTaskRunner`.
- The upload, the switch and the change of questions commit their own change
  and queue the recheck. They no longer return a `RecheckReport`; the screen
  shows progress and then the report.
- The task takes the invited-address lock in batches, or not for its whole
  length, so that registrations wait for one batch and not for the whole pool.

## Decisions it needs

- **Is the recheck a "writing task"?** Registering it as one
  ([One writing task per assembly](../../background_tasks.md#one-writing-task-per-assembly))
  would stop a selection starting while respondents are still being rechecked,
  and would stop a recheck starting during a selection. That also closes a gap
  the review found and left alone: a decision or recheck made while a selection
  runs is not seen by that run.
- **What does selection do while a recheck is unfinished?** Respondents not yet
  rechecked keep their old result. Refusing to start a selection is the safe
  answer, and follows from making it a writing task.
- **What the organiser sees** between the upload finishing and the recheck
  finishing: the counts are stale for that time and should say so.

## What to keep

- `recheck_pool`'s rules: decisions are kept, except a Bad that is cleared when
  the matcher's verdict changes to OK.
- One `RespondentsChanged` event when it finishes, not one per batch.
- Counts and ids in the log, never an address.
