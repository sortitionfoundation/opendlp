# The activity log

Every project has a log of what was done to it, by whom and when. This page is
for someone changing the code: what an entry holds, how to add an event, and
what stops one being forgotten. The reasons behind the design are in
[the plan](agent/922-activity-log/plan.md).

There is no page that shows the log yet. `service_layer/activity_log_service.py`
is what one would call.

## How an entry gets there

1. A service makes a change and records an event:
   `uow.record(ProjectArchived(assembly_id, ...))`.
2. `record_entry`, the handler registered for `ActivityEvent`, writes the entry
   in the same transaction. The change and its entry commit or roll back
   together.
3. The entry's actor is the UnitOfWork's, which the entrypoint set. See
   [Domain events](architecture.md#domain-events-and-after-commit-side-effects).
4. Reading the log turns each entry into a sentence, in the reader's language,
   with `service_layer/activity_log_text.py`.

Two kinds of entry are not events: a comment, and the removal of a comment's
text. `add_comment` and `redact_comment` write those themselves, because an
event never carries what someone typed.

## What an entry holds

| Column | Holds |
| --- | --- |
| `occurred_at`, `seq` | When it happened. `seq` settles the order of entries with the same time. |
| `actor_kind`, `actor_user_id` | `user`, `public` or `system`, and which user. The id is empty if nothing says who, or if that user has been deleted. |
| `activity_type` | What happened, such as `targets.saved`. |
| `subject_id` | The run, page, respondent, field or other thing it is about. Not a foreign key: the entry outlives its subject. |
| `details` | The event's other fields, as JSON. |
| `comment_text`, `in_reply_to` | What someone typed, and the entry it answers. |
| `personal_data` | Whether only people who may view respondents see it. |

### Rules for `details`

Entries are kept for as long as the project is, and new code reads old ones.

- **Never a respondent's name, email, answers or external ID**, and never an
  address. Refer to a respondent by `Respondent.id`. See
  [Personal Data](personal-data.md#the-activity-log).
- **Only add keys.** Do not rename one or change what it means. If the meaning
  has to change, use another `activity_type`.
- **Never change a released `activity_type`.**
- Store a changed value with `value_change(old, new)`, or `changed_values` for
  several at once. It keeps both values, or their lengths if either is over 500
  characters.
- Store a change to content - a page's introduction, a form, an email's body -
  with `length_change(old, new)`, however short it is.
- For a value that may hold personal data, such as a reply-to address, store
  the field's name with `None`: that it changed, not what to.

## What is logged

`domain/activity_events.py` has every event, with what each carries.

| Area | Types |
| --- | --- |
| The project | `project.*` |
| The team | `team.*` |
| Targets, and where their data comes from | `targets.*`, `target_source.*` |
| Respondents | `respondent.*`, `respondents.*` |
| Selection | `selection.*`, `gsheet.old_tabs_deleted` |
| Data leaving OpenDLP | `export.*` |
| Registration pages, and what they use | `registration_page.*`, `registration_image.*`, `registration_document.*`, `email_template.*` |
| Registration questions, and the headings and text among them | `respondent_field.*`, `respondent_fields.*`, `content_block.*` |
| Settings | `settings.*`, `gsheet.configured`, `gsheet.config_changed` |
| The address check | `address_check.*`, `invited_addresses.*` |
| Comments | `comment.*` |

Not logged: public registrations and the emails they send, looking at a page,
the monitor's selections, and tasks that only read. Something done in bulk is
one entry with a count, never one for each respondent.

## Adding an event

1. Add a frozen dataclass to `domain/activity_events.py` that extends
   `ActivityEvent`, named in the past tense, with an `activity_type`.
   - If it is about one thing, name the field holding its id in `subject_field`.
   - If it is about **one respondent**, set `personal_data` to `True`. A test
     fails if an event with a `respondent_id` does not.
   - If other parts of the system react to the change, extend their event too:
     `class RespondentEdited(ActivityEvent, RespondentsChanged)`. Record the one
     event, not both.
2. Record it in the service, after making the change, and only if something
   changed. Saving a form with nothing different in it leaves no entry.
3. Add a sentence to `service_layer/activity_log_text.py` with
   `@_sentence_for(YourEvent)`. It must cope with any key being missing. A test
   fails if an event has no sentence.
4. Add labels to `_FIELD_LABELS` and `_VALUE_LABELS` for new names in `changes`.
5. Test that the service records it, asserting on `uow.events`.
6. Run the `translate-catalogues` skill.

An event needs no migration: `activity_type` is a plain string, and a release
that does not know one shows "... made a change".

## The check that nothing is missed

`tests/activity_guard.py` watches the UnitOfWork of every request and task in
every test, and fails the test if a project's data changed and no
`ActivityEvent` was recorded. The failure names the tables.

### If the check fails

Find what made the change:

- **The app's code.** Record an event: see [Adding an event](#adding-an-event).
- **The test setting up its data.** Use a UnitOfWork of the test's own,
  `SqlAlchemyUnitOfWork(postgres_session_factory)`, not
  `bootstrap(session_factory=postgres_session_factory)`. The check watches what
  `bootstrap` builds, because routes, tasks and CLI commands get theirs from it.
- **The app saving what was already there.** The check reads the SQL, so it
  cannot tell that nothing changed. Call
  `activity_guard.expect_unchanged("table_name")` in the test.

If the change really should not be logged, list it in `tests/activity_guard.py`
with the reason:

- a table's columns in `QUIET_COLUMNS`, for bookkeeping such as `updated_at`;
- a table in `MADE_ON_FIRST_USE`, if its row is only created with defaults when
  first needed;
- a new table in `PROJECT_TABLES`, or in `NOT_WATCHED` in
  `tests/unit/test_activity_guard.py`. A test fails until it is in one of them.

### What it cannot see

- It asks whether *an* event was recorded, not whether it was the right one.
- It sees only what a test exercises, and not a service that a test calls with a
  UnitOfWork of its own. So test each service's events with `uow.events` too.
- Work done as `Actor.public()` is let through, since registrations are not
  logged.
- The browser (BDD) tests run the server in another process, out of its reach.

## Reading the log

All in `activity_log_service.py`:

- `list_activity` - a page of entries as sentences, filtered by type, subject or
  user. Entries flagged as personal data are left out for someone without
  `VIEW_RESPONDENTS`.
- `has_happened` - whether something was ever done to the project, or to one
  thing in it.
- `last_updated` - when each of several projects was last worked on, and by
  whom. By default only the team's own work counts.

## Backfilled entries

`opendlp projects backfill-activity-log` writes entries for what happened before
the log existed, from the project, its selection runs and its registration
pages. Each has `"backfilled": true` in its `details`. They say less than others:

- "an unknown user" created an older project, or cancelled a run that someone
  else had started, because nothing recorded which user it was;
- an edit to a registration page does not say what changed;
- every failed run is put down to "something went wrong".

See [Command Line Interface](cli.md#projects).
