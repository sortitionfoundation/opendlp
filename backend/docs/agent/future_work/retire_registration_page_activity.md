# Future work: stop keeping a second log on the registration page

Decided while planning the activity log (sc-922): see
[Q14 in the plan](../922-activity-log/plan.md#q14-what-happens-to-registrationpageactivity).
Written to be pasted into an issue. **Do not start until** the activity log is
live and its backfill has run in production and been checked.

## Problem

Once the activity log lands, a change to a registration page is recorded twice:
in the log, and in `RegistrationPage.activity`, a JSON list on the page. The
list is never displayed. It stores English sentences, and it is lost when the
page is deleted.

It cannot simply be dropped, because the page asks it two things:

- `has_ever_been_published()`, which decides whether a page may be deleted
  (`can_be_deleted()`);
- `last_published_at()`.

## Options

1. **Ask the activity log.** No new columns. But the domain object cannot reach
   a repository, so both answers have to be passed in, and whether a page may
   be deleted then depends on the log and its backfill being complete.
2. **Two columns on the page**, `first_published_at` and `last_published_at`,
   set by `publish()` and filled in from the JSON by the migration.

The plan's Q14 described option 1. Option 2 looks better: it keeps the rule in
the domain object, and keeps the plan's own principle that the log is a record
for people and nothing works out its state from it.

## What the change would be (option 2)

Split across two releases, as
[Writing Migrations for Zero Downtime Deploys](../../deploy.md#writing-migrations-for-zero-downtime-deploys)
explains:

1. Add the two columns, nullable. Fill them from the `PUBLISH` entries in
   `activity`. `publish()` sets them. Keep writing `activity`, as the old code
   still reads it during the deploy.
2. Once that release is out everywhere, fill in any page the old code published
   during the deploy, and read the columns instead. Stop writing `activity`, and
   remove `_append_activity`, `record_edit`, `record_clone`,
   `RegistrationPageActivity` and `RegistrationPageAction`.
3. Drop the `activity` column in the release after that.

## What to check first

- Every kind of page change has an event in the activity log, so nothing is
  recorded only in `activity`.
- `reopen()` and cloning a page: confirm what each should do to the two dates.
- The backfill reads `activity`, so it must have run everywhere before the
  column is dropped.
