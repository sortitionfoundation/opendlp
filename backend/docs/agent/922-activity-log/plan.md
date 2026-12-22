# Activity log: data and service layers

Status: **built** (2026-12-22, all six phases). Shortcut epic sc-891,
story sc-922. Every question in [Questions](#questions) has a
decision; the one still to be confirmed with the team is
[Q7](#q7-public-registrations-and-their-auto-reply-emails), and the work did
not wait for it.

Builds on [the event bus plan](../event-message-bus/plan.md), phases 1 and 2 of
which are built. Its [Carried forward](../event-message-bus/plan.md#carried-forward-to-the-activity-log-plan)
section is the starting point here, and its decisions are referred to as
EB-D1 to EB-D13. Earlier notes: [922-activity_log_notes.md](../future_work/922-activity_log_notes.md).

The UI is out of scope. This plan covers what gets recorded, how it is stored,
and the service functions a UI will call.

## What changed in the 2026-12-22 review

- **Permissions** (718, 1455) replaced `can_view_assembly` and
  `can_manage_assembly`. Q12 and [Service functions](#10-service-functions)
  now ask `ProjectPermission`s, and say what an archived project withholds.
- **A role that must not see respondents exists**: Read Only (no personal
  data). The old Q12 answer, "anyone who can view the project reads the whole
  log", would break it. New [Q21](#q21-a-personal-data-flag-on-entries) adds the
  flag.
- **A third coarse event**, `RegistrationQuestionsChanged` (1446), is recorded
  beside `RespondentSchemaChanged` in most field services. Granular events now
  need more than one base class ([Events](#2-events)).
- **A mistake in the first draft**: it made `RespondentsChanged` itself an
  `ActivityEvent`, though it has no `activity_type` and is still recorded on
  its own. The coarse events now stay outside the log.
- **The address check** (1335) added seven writes to log, and a new
  export of personal data. See the [second slice](#second-slice).
- **The actor is less work than it looked**: routes get their UnitOfWork from
  `bootstrap.get_flask_uow()`, which can set it once for all of them.

Found while working through the answers: backfilled entries (Q13) are inserted
after newer ones, so the timeline is now ordered by `occurred_at` and then
`seq`, not by `seq` alone ([The entry](#3-the-entry)).

## Summary

- One table, `activity_log_entries`, one row per thing that happened to a
  project. Each row holds **who** (an actor), **what** (a stable type string
  and a small JSON payload of ids, counts and non-personal values), **to what**
  (an optional subject id) and **when**. No personal data about respondents.
- Rows are written by **one generic event handler**, inside the transaction of
  the change, so a change and its entry commit together or not at all (EB-D3).
  Services keep doing what the event bus plan set up: `uow.record(event)`.
- Events become **granular** (`RespondentEdited`, `TargetsSaved`,
  `SelectionCompleted`…). The two coarse auto-export events become base
  classes (as does `RegistrationQuestionsChanged`), and dispatch walks the
  class hierarchy (settling EB-D5), so auto-export and the generated
  registration forms keep working without each site recording extra events.
- The **actor** is set once by the entrypoint on the UnitOfWork, not threaded
  through every service. A loggable event recorded with no actor set raises,
  so a forgotten entrypoint fails its first test.
- Entries are stored as data and **turned into sentences when read**, in the
  reader's language. Nothing English is stored.
- **Comments** are entries of their own: on the project, or replying to an
  entry.
- **"Last updated"** is a query on the log, not a column, and counts team
  activity only.
- **Reads of personal data**: every export and download (data leaving OpenDLP)
  is logged here, because it helps erasure. Page views are not. See
  [Auditing reads](#auditing-reads).
- Entries about one respondent, and comments, are **flagged**, and hidden from
  anyone without `VIEW_RESPONDENTS` (Q21).
- Over 100 write functions are in scope. 35 functions record a coarse event
  today, and about two dozen take no actor. Inventory in [Appendix A](#appendix-a-what-writes-to-a-project-today).

## Use cases, and what each needs from the log

| Use case | What the log must hold |
| --- | --- |
| Who ran the selection? | `SelectionStarted` with the user, the run id and the run type; `SelectionCompleted` / `Failed` / `Cancelled` after it. The run record keeps the detail. |
| How did we drift from the original targets? | Every change to targets with old and new numbers; each replacement run, pointing at its run record, whose `targets_used` already snapshots the numbers it used with the calculated ones beside them; the comments left on runs, targets and the log. |
| Who updated the project last, and when? | Every team action carries its time and user. A query, [Last updated](#last-updated-and-auto-archive). |
| Auto-archive after X months idle | The same query, across projects. |
| Has X been done? (auto-reply on? page published? panel exported? confirmation emails sent?) | Entries filterable by type, and by subject (this page, this run). |
| Leave a comment with no change | A comment entry. |
| Who has taken a copy of the personal data? | Exports and downloads logged, with what was exported and where to. |

The "drift" question is the hardest, and most of its data exists already, in
`SelectionRunRecord.targets_used` and in the `comment` fields on target
categories and values and on run records. The log's job there is to be the
**timeline that joins them up**: which edits happened between which runs, and
by whom. It should point at the run record, not copy its snapshot.

## What exists today

### Logs already in the database

| Log | Scope | Written by | Read by | Notes |
| --- | --- | --- | --- | --- |
| `Respondent.comments` (JSON) | one respondent | domain methods: create, edit, status change, select, reset, delete; free comments | the respondent page | Free text. **Not blanked by `delete_personal_data()`**, so a comment that names someone survives their erasure. |
| `RegistrationPage.activity` (JSON) | one page | `_append_activity` / `record_edit` / `record_clone` | `has_ever_been_published()`, `last_published_at()`; nothing displays it | Stores English sentences. Lost when the page is deleted. Image and document changes stopped being recorded when they became project-scoped (830). |
| `SelectionRunRecord` | one run | `sortition.start_*`, `selection_run`, tasks | selection pages, reports | Holds `user_id`, `comment`, `targets_used`, `selected_ids`, `remaining_ids`, log lines. Also used for reset to pool. |
| `RespondentEmailSendRecord` | one email | `email_send_service` | – | Holds the recipient address: personal data. |
| `two_factor_audit_log` | one user | 2FA services | admin pages | Not project-scoped. A precedent for the table shape. |
| `Assembly.updated_at` | project | archive, unarchive, data sources, details edit | – | Moved by 4 of ~110 write paths. Useless as "last updated" today. |
| `Assembly.created_by_user_id`, `created_at` | project | creation | – | Enough to backfill a "project created" entry. |

### Events

`domain/events.py` has three events, each carrying only `assembly_id`:

| Event | Recorded in | Handlers |
| --- | --- | --- |
| `RespondentsChanged` | 14 places | auto-export |
| `RespondentSchemaChanged` | 14 places | auto-export |
| `RegistrationQuestionsChanged` | 18 places, 11 of them just before a `RespondentSchemaChanged` | `form_order.mark_questions_changed`, then `registration_form_sync.regenerate_generated_forms` |

`uow.record()` runs
handlers synchronously in the transaction; `uow.after_commit()` holds external
side effects until the commit.

### Gaps that matter here

- About two dozen write functions take no actor ([Appendix A](#c-writes-that-take-no-actor)).
  Most are system work (Celery, public registration) or helpers called from a
  service that does know the user.
- `submit_registration` records its event **after** its own `uow.commit()`.
  An activity entry written there would sit uncommitted until the route's
  block exits. None is written there (Q7), so it is left alone.
- `check_and_update_task_health` marks runs failed from inside **GET** routes.
  That is a system action triggered by a read, and should be logged as the
  system, not as whoever loaded the page.
- `get_or_create_selection_settings` and `get_or_create_csv_config` write on
  read. Creating a default row is not something a reader of the log cares
  about; they should not log.

## Proposed design

### 1. The flow

```
service ── uow.record(RespondentEdited(assembly_id, respondent_id)) ──┐
                                                                       │ dispatch by class hierarchy
              ┌────────────────────────────────────────────────────────┤
              ▼                                                        ▼
  respondent_auto_export.handle_respondents_changed       activity_log.record_entry
  (matches the RespondentsChanged base class)             (matches the ActivityEvent base class)
              │                                                        │
   uow.after_commit(schedule_export)                 uow.activity_log.add(entry) — same transaction
```

### 2. Events

```python
@dataclass(frozen=True)
class ActivityEvent(Event):
    """An event that appears in a project's activity log."""

    #: Stored in the log. Never change it once released: old rows carry it.
    activity_type: ClassVar[str]
    #: Whether only people who may view respondents see the entry (Q21).
    personal_data: ClassVar[bool] = False
    assembly_id: uuid.UUID


@dataclass(frozen=True)
class RespondentsChanged(Event):                  # unchanged: not an ActivityEvent
    assembly_id: uuid.UUID


@dataclass(frozen=True)
class RespondentEdited(ActivityEvent, RespondentsChanged):
    activity_type: ClassVar[str] = "respondent.edited"
    personal_data: ClassVar[bool] = True
    respondent_id: uuid.UUID
    fields: tuple[str, ...]                        # field names, never values
```

- The generic handler stores every dataclass field except `assembly_id` in the
  entry's `details`, with `subject_id` taken from a field the class names
  (`subject_field: ClassVar[str] = "respondent_id"`). No per-event handler code.
- `activity_type` is an explicit string so a class can be renamed without
  orphaning old rows (Q4).
- An event that should not reach the log (a coarse event recorded on its own,
  or something internal) simply is not an `ActivityEvent`. This is needed:
  `recheck_pool` and `switch_off_address_check` record a bare
  `RespondentsChanged` as a side effect of an action that has an entry of its
  own.
- A change to a field records one event with three bases:
  `RespondentFieldAdded(ActivityEvent, RegistrationQuestionsChanged,
  RespondentSchemaChanged)`.
- Base-class dispatch: `_handlers_for` collects the handlers for every class in
  `type(event).__mro__`, **each handler once**, as auto-export is registered for
  two of the bases. A few lines, and the depth guard is unchanged. The order of
  the bases is the order the handlers run in.

### 3. The entry

Domain, `domain/activity_log.py`:

```python
class ActorKind(Enum):
    USER = "user"
    PUBLIC = "public"
    SYSTEM = "system"


@dataclass(frozen=True)
class Actor:
    kind: ActorKind
    user_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ActivityLogEntry:
    assembly_id: uuid.UUID
    activity_type: str
    actor: Actor
    occurred_at: datetime
    subject_id: uuid.UUID | None = None
    details: Mapping[str, Any] = field(default_factory=dict)
    comment_text: str = ""
    in_reply_to: uuid.UUID | None = None
    personal_data: bool = True
    entry_id: uuid.UUID = field(default_factory=uuid.uuid4)
```

Table `activity_log_entries`:

| Column | Type | Notes |
| --- | --- | --- |
| `id` | UUID PK | |
| `seq` | `BIGINT GENERATED ALWAYS AS IDENTITY` | Settles the order of entries with the same `occurred_at`. Not the order of the timeline by itself: a backfilled entry is inserted long after it happened. |
| `assembly_id` | UUID, FK `assemblies.id` `ON DELETE CASCADE`, not null | A project's log goes with the project. |
| `occurred_at` | timestamptz, not null | Set in Python at `record` time, not `now()`, which is fixed for the whole transaction. |
| `actor_kind` | `String(20)`, not null | Plain string, not `EnumAsString` (Q4). |
| `actor_user_id` | UUID, FK `users.id`, nullable | `ON DELETE` behaviour is Q19. |
| `activity_type` | `String(100)`, not null | e.g. `selection.started`. |
| `subject_id` | UUID, nullable | The respondent, run, page, target category, team member or comment the entry is about. No FK: subjects live in several tables, and some are deleted (a page, a target category) while the entry must stay. |
| `details` | JSON, not null, default `{}` | Ids, counts, enum values, non-personal before/after values. |
| `comment_text` | Text, not null, default `''` | Free text a person wrote. A column of its own so it can be found and redacted (Q11). |
| `in_reply_to` | UUID, FK `activity_log_entries.id`, nullable | A comment replying to an entry. |
| `personal_data` | Boolean, not null, default true | Shown only to people with `VIEW_RESPONDENTS` (Q21). The handler copies it from the event class. True unless something says otherwise, so a mistake hides an entry rather than showing it. |

Indexes: `(assembly_id, occurred_at DESC, seq DESC)` for the timeline; `(assembly_id, activity_type)`
for "has X been done"; `(assembly_id, actor_kind, occurred_at DESC)` for last
updated; `(subject_id)` for "everything about this run / page".

Rules for `details`, so old rows keep rendering:

- Only add keys; never change what a key means. A change that cannot be made by
  adding becomes a new `activity_type`.
- Readers tolerate missing keys and unknown types ("Something changed",
  with the type shown to admins).
- Never a respondent's name, email, answers or **external ID** (an external ID
  can be an email or a name: [personal_data_leak.md](../future_work/personal_data_leak.md)).
  Respondents are referred to by `Respondent.id`.

Repository `uow.activity_log`: `add(entry)`, `list_for_assembly(assembly_id,
*, types=(), subject_id=None, actor_user_id=None, before=None, limit=50,
include_personal_data)`, with `include_personal_data` required so no caller
forgets it; `last_team_activity(assembly_ids) -> dict[uuid, (datetime, user_id)]`,
`exists(assembly_id, activity_type, subject_id=None)`. The cursor `before` is an
`(occurred_at, seq)` pair.

#### Before and after values

One helper in `domain/activity_log.py`, `value_change(old, new)`, makes what is
stored for a changed value (Q15):

- normally `[old, new]`;
- `{"old_length": 1840, "new_length": 2015}` when either side is text over 500
  characters (`MAX_LOGGED_TEXT`).

The page intro, form HTML, thank-you page and auto-reply body always use the
lengths, through a second helper, `length_change(old, new)`. They can be very
long, and may name a contact person. The renderer tells the two shapes apart and
says "changed the intro (1,840 to 2,015 characters)". Fields that may hold
personal data (reply-to, respondent fields) record their name only, as before.

### 4. The actor

The entrypoint says who is acting when it builds the
UnitOfWork, and the handler reads it from there (Q1).

```python
uow = bootstrap.get_flask_uow()          # a route: acts as current_user when someone is signed in
uow.act_as(Actor.public())               # the registration form, whoever is signed in
uow.act_as(Actor.system())               # a Celery job with no user
uow.act_as(Actor.user(record.user_id))   # a task, once it has read its run record
```

- `get_flask_uow()` makes the UnitOfWork for almost every route (193 calls), so
  setting the actor there covers them all. Celery, the CLI, the public
  registration form and the few users of `get_flask_uow_factory()` call
  `act_as` themselves.
- `uow.actor` defaults to `None`. Recording an `ActivityEvent` with no actor
  raises `MissingActorError`. Every entrypoint that writes is exercised by some
  test, so a missing actor shows up at once.
- A task a user started is logged as that user (EB-D9), with `"via": "task"`
  in the details where it helps the sentence ("…, run in the background").
- `check_and_update_task_health` switches to `Actor.system()` for the entries
  it writes, whatever the request's actor.
- Nothing records an entry as `PUBLIC` yet, because registrations are not logged
  (Q7). The registration form still sets it, so that nothing done there is ever
  put down to whoever happens to be signed in.
- The all-zeros author UUID on registration comments gets a named constant
  (carried forward from the event bus plan) and stays as it is.

### 5. Rendering

Entries are rendered when read, by `service_layer/activity_log_text.py`: one
function per `activity_type`, returning a translated sentence built from
`details`, with the actor's display name and links to subjects resolved at
read time. So:

- the sentence is in the reader's language, and wording can be improved
  without touching stored rows;
- a renamed page or category shows its current name, with the name at the
  time kept in `details` for when the subject has gone;
- an erased respondent shows as "a deleted respondent", because the name was
  never stored.

This is service-layer work for the UI story, but the shape of `details` has to
be designed with it, so phase 1 includes the renderer for the first slice and
its tests. The ruled-out alternative, storing English as `RegistrationPage.activity`
does, cannot be translated afterwards.

### 6. Comments

- `activity_log_service.add_comment(uow, user_id, assembly_id, text, in_reply_to=None)`
  records `CommentAdded`; the text goes in `comment_text`, limited to 2,000
  characters.
- A reply hangs off any entry, so "why did you drop the 18–24 minimum?" can sit
  next to the target change it asks about.
- Comments are immutable except for redaction (Q11).
- Existing comment fields stay where they are: the run's start comment, target
  category and value comments, respondent comments. Entries point at them; the
  renderer shows them. The run comment is the one worth surfacing in the
  timeline, so `SelectionStarted` carries `has_comment` and the renderer reads
  the run.

### 7. Last updated and auto-archive

- `last_team_activity(assembly_ids)` is one query over the
  `(assembly_id, actor_kind, occurred_at)` index, returning the latest
  `actor_kind = 'user'` entry per project and its user.
- Team activity only by default (Q9). A busy registration page should not stop
  an abandoned project from looking idle, and the system's own exports even
  less so.
- No denormalised `last_activity_at` column on `assemblies` for now. Writing it
  from the handler would put an update of the project row into every write,
  including every public registration: a hot row, for a number that one
  indexed query gives. Add it if the project list ever needs it at scale.
- `Assembly.updated_at` stays as it is and keeps meaning "the project's own
  fields changed". It should not be pressed into meaning more.
- Auto-archive itself is out of scope (Q10). The log gives it what it needs.

### 8. Personal data and erasure

- The log holds ids, counts and non-personal values (EB-D10). Erasing a
  respondent leaves every entry valid; the renderer shows "a deleted
  respondent".
- That is not the same as holding **no personal data**. "Respondent 1234 was
  moved to withdrawn on Tuesday" is about one person for as long as their
  record exists, and the renderer puts their name to it. Those entries are
  flagged, and hidden from anyone without `VIEW_RESPONDENTS` (Q21).
- Team members appear as `actor_user_id`. They are users, already shown on the
  Team card to the same readers.
- Two places personal data could get in, both named in Q11 and Q15:
  - **comment text**, which people type and may name a respondent;
  - **before/after values** of free-text project fields such as the reply-to
    address, which record the field name only, and page and email content,
    which records lengths only.
- `docs/personal-data.md` gains a short section saying what the log holds and
  that comment text is the one free-text column. It also holds the reason given
  for a redaction.
- The table goes into `_delete_all_test_data()` and
  `delete_all_except_standard_users()`, before `assemblies` and `users`.

### 9. Keeping it complete

The log is only useful if nothing writes to a project without an entry. A new
service that forgets `uow.record(...)` would go unnoticed. So (Q17):

- A test-only SQLAlchemy `before_commit` listener, installed by a fixture for
  the integration, e2e and BDD suites. If the session has new, dirty or
  deleted rows in a project-scoped table and no `ActivityEvent` has been
  recorded on the UoW, it fails the test, naming the table.
- An allow-list for writes that are deliberately silent: the run record's
  progress updates, `get_or_create_*`, auto-export's title/URL refresh,
  `questions_updated_at`, regenerated registration forms (1446 D6), public
  registrations (Q7), rate-limit counters.

This catches the omission in the first test that exercises the new code,
which a grep-based checker in `just check` could not.

### 10. Service functions

`service_layer/activity_log_service.py`:

| Function | Permission | Returns |
| --- | --- | --- |
| `list_activity(uow, user_id, assembly_id, *, filters, before, limit)` | `VIEW_PROJECT`; flagged entries only with `VIEW_RESPONDENTS` | entries with rendered sentences, and the next cursor |
| `add_comment(uow, user_id, assembly_id, text, in_reply_to=None)` | `COMMENT_ON_PROJECT` (new) | the entry |
| `redact_comment(uow, user_id, entry_id, reason)` | `REDACT_PROJECT_COMMENTS` (new) | – |
| `last_updated(uow, user_id, assembly_ids)` | filtered to what the user can see | `{assembly_id: (when, who)}` |
| `has_happened(uow, user_id, assembly_id, activity_type, subject_id=None)` | as `list_activity` | bool |

The two new permissions go in `ProjectPermission` and `PROJECT_ROLE_GRANTS`
(`domain/permissions.py`) and in `docs/roles-and-permissions.md` (Q12).

## Event catalogue

The first slice is EB-D11. **Fields** leaves out `assembly_id`, which every
event has. Every event with a `respondent_id`, and `CommentAdded` and
`CommentRedacted`, is flagged as personal data (Q21). Old and new values are
subject to the [length limit](#before-and-after-values). **Base** marks the auto-export base class it extends (RC =
`RespondentsChanged`, RSC = `RespondentSchemaChanged`). Today's call sites are
in [Appendix A](#appendix-a-what-writes-to-a-project-today).

### First slice (EB-D11)

| Area | Event (`activity_type`) | Fields | Base | Actor |
| --- | --- | --- | --- | --- |
| Project | `ProjectCreated` (`project.created`) | `how`: blank / gsheet / targets CSV / respondents CSV | | user |
| | `ProjectCloned` (`project.cloned`) | `source_assembly_id`, `source_title`, `copied`: list of parts, `respondent_count` | RC if respondents copied | user (CLI: the admin named) |
| | `ProjectDetailsChanged` (`project.details_changed`) | `changes`: `{field: [old, new]}` for title, question, first event date, number to select; field name only for reply-to | | user |
| | `TargetsRecalculated` (`targets.recalculated`) | `category_count` — recorded alongside the above when `number_to_select` moved them | | user |
| | `DataSourcesChanged` (`project.data_sources_changed`) | old and new of the three sources | | user |
| | `ProjectArchived` / `ProjectUnarchived` | `pages_closed`: page ids | | user |
| Targets | `TargetsSaved` (`targets.saved`) | per category: added / removed / renamed; per value: `[old_min, old_max] → [new_min, new_max]`, percentage changes | RSC if derived fields renamed/deleted | user |
| | `TargetsImported` (`targets.imported`) | `mode` (replace/add), category and value counts | | user |
| | `TargetsDeleted` (`targets.deleted`) | `category_count` | | user |
| | `TargetSuggestionAccepted` (`targets.suggestion_accepted`) | category/value ids and names, old and new min/max; `all: bool` | | user |
| Respondents | `RespondentsImported` (`respondents.imported`) | `added`, `skipped`, `replaced_existing`, `source` (CSV/gsheet) | RC | user |
| | `RespondentCreated` (`respondent.created`) | `respondent_id` | RC | user |
| | `RespondentEdited` (`respondent.edited`) | `respondent_id`, `fields` (names only) | RC | user |
| | `RespondentStatusChanged` (`respondent.status_changed`) | `respondent_id`, `from`, `to` | RC | user |
| | `RespondentDeleted` (`respondent.deleted`) — personal data erased | `respondent_id` | RC | user |
| | `RespondentsReset` (`respondents.reset`) | `count`, `run_id` | RC | user |
| | `AllRespondentsDeleted` (`respondents.all_deleted`) | `count` | RC | user |
| Selection | `SelectionStarted` (`selection.started`) | `run_id`, `task_type`, `test: bool`, `has_comment`, `address_check_left_out: bool` | | user (monitor: system) |
| | `SelectionCompleted` (`selection.completed`) | `run_id`, `selected_count` | RC for DB selections | user via task |
| | `SelectionFailed` (`selection.failed`) | `run_id`, `reason`: error / timed out / stuck / lost worker | | user via task, or system |
| | `SelectionCancelled` (`selection.cancelled`) | `run_id` | | user |
| | `OldTabsDeleted` (`gsheet.old_tabs_deleted`) | `run_id`, `count` | | user via task |
| Export | `AutoExportTurnedOn` / `AutoExportTurnedOff` | `kind`, `spreadsheet_id` | | user |
| | `AutoExportFailed` (`export.auto_failed`) | `kind`, `reason`. Only the first failure after a success (Q8) | | system |
| | `AutoExportRecovered` (`export.auto_recovered`) | `kind`. The first success after a failure | | system |
| | `DataExported` (`export.done`) — see [Auditing reads](#auditing-reads) | `what` (respondents / selected / remaining / targets / dashboard / invited addresses), `status_filter`, `round_run_id` when one selection round is exported, `count`, `destination` (CSV download / Google Sheet), `spreadsheet_id`, `run_id` | | user |
| Registration pages | `RegistrationPageCreated` / `Duplicated` / `Deleted` / `Renamed` | `page_id`, `name` (and `source_page_id`) | | user |
| | `RegistrationPageEdited` (`registration_page.edited`) | `page_id`, `parts`: lengths for intro / form / thank-you, old and new for style and settings | | user |
| | `FormGenerationTurnedOn` / `Off` | `page_id`. Regenerating the form is not logged (1446 D6) | | user |
| | `MultiplePagesAllowed` / `Disallowed` | | | user |
| | `RegistrationPagePublished` / `Unpublished` / `Closed` / `Reopened` | `page_id`, `bulk: bool`, `reason` code | | user |
| | `AutoReplyTurnedOn` / `Off`, `AutoReplyTemplateChanged` | `page_id`, `template_id` | | user |
| Team | `TeamMemberAdded` / `RoleChanged` / `Removed` | `user_id` (subject), `role`, `old_role` | | user |
| Comments | `CommentAdded` (`comment.added`), `CommentRedacted` | `in_reply_to` / redacted entry id | | user |

### Second slice

| Area | Events |
| --- | --- |
| Respondent fields | `RespondentFieldAdded` / `Changed` / `Deleted`, `ChoiceOptionAdded` / `Changed` / `Removed`, `FormItemsReordered`, `SchemaUpdatedFromHeaders` (all RSC and `RegistrationQuestionsChanged`; derived fields RSC only); `FieldTypesGuessed`, `ContentBlockAdded` / `Changed` / `Deleted` (`RegistrationQuestionsChanged` only) |
| Derived fields and target sources | `DerivedFieldCreated` / `Changed` / `Recomputed` (RC), `LargeMappingUploaded`, `TargetSourceConfigured`, `FieldAdopted`, `TargetResynced`, `TargetSourceUnlinked` |
| Settings | `SelectionSettingsChanged` (`changes` as old/new — all non-personal), `GSheetConfigured` / `GSheetConfigChanged` (URL and tab names), `CSVConfigChanged` |
| Registration assets | `RegistrationImageAdded` / `Deleted` / `AltTextChanged`, `RegistrationDocumentAdded` / `Deleted` / `Relabelled`, `EmailTemplateCreated` / `Changed` (old and new subject, body length) / `Deleted` — restoring what 830 dropped |
| Address check | `AddressCheckTurnedOn` / `Off`, `AddressCheckQuestionsChanged` (field keys), `InvitedAddressesReplaced` (`stored`, `added`, `removed`), `InvitedAddressesDeleted` (`count`), each with the recheck's counts where it ran one; `AddressCheckDecided` / `DecisionCleared` (`respondent_id`, `decision` — RC, flagged). Counts and ids only, never an address or the reviewer's note. Must land before `FF_ADDRESS_CHECK` is switched on anywhere. |
| Emails | `RespondentEmailed` (when `send_templated_email` gets a caller). Auto-replies are not logged (Q7) |
| Respondent comments | `RespondentCommentAdded` (`respondent_id`) — the event bus plan noted it records nothing today |

## Auditing reads

Should reads of personal data be audited? The answer is to **split it** (Q16). Some reads are events in a project's life and belong in this log; most
are not, and need a different store if we want them.

What the inventory found (2026-12-01): 16 places reveal or send respondent data, and **none
records the read**. Request logs carry the path but **not the user id**, so
today nobody can answer "who looked at this person's record?".

### Data leaving OpenDLP: log it here, in the first slice

Every CSV download and Google Sheets export (respondents, selected panel,
remaining pool, invited addresses; manual and auto), and writes of Selected/Remaining tabs to the
organiser's own sheet.

- These create **copies we cannot erase**. `personal-data.md` already says the
  organiser must erase from them by hand, and offers the "Deleted" filter to
  help. A log of who took which copy, when, of what, is what they need to do
  that. This is a direct help with erasure, not just an audit.
- They are rare (a few per project), so volume is no issue.
- They are actions a team member chose to take, so they read naturally in the
  timeline: "Sam downloaded the selected panel (30 people) as a CSV".

Implementation note: the download routes have no transaction that commits
today beyond the read. They become writes, which is fine, and the
completeness guard does not apply to them (nothing project-scoped changes).

### Viewing pages: not in this log

Viewing the respondents list, one respondent, the edit form, or the selected
panel in the selection page.

- **Volume.** Hundreds of page views a day on a busy project. In the timeline
  they would drown the changes; the use cases in this plan are about changes.
- **Different readers and retention.** An access log answers "has anyone
  looked at Jo's record who shouldn't have?". Its reader is closer to a data
  protection officer than an assembly manager, and it should be kept for a
  fixed period (say 12 months), not for the life of the project.
- **It is itself personal data about team members.** That needs saying in
  `personal-data.md` and possibly in the privacy notice.
- **GDPR does not require it.** Article 5(1)(f) and 32 require appropriate
  security, and access logging is good evidence of it, but nothing mandates a
  per-record access trail for a system like this.

If we want it, the shape is a separate `personal_data_access` table (actor,
project, what kind of view, respondent id or page number, when), written by a
small decorator on the routes in the inventory, with a Celery beat job that
deletes rows past retention. That is not planned (Q16).

**What this work does instead:** bind `user_id` into the structlog context in
`before_request`, so the request log can answer the question within the log
retention period. Read the id from the session, so that a request which never
needs the user doesn't load them.

## Questions

Each question lists the options, the recommendation, and what was decided on
2026-12-22.

### Q1. How does the actor reach the log entry?

- **A. On the UnitOfWork**, set by the entrypoint (`get_flask_uow()` for
  routes, `uow.act_as(...)` elsewhere); the handler reads `uow.actor`. Services don't change
  signature. Missing actor raises.
- **B. On every event**, as an `actor: Actor` field. Explicit and easy to see
  in a test, but about two dozen functions need an actor threaded through first, every
  event construction gets longer, and services already pass `user_id` around
  for permission checks — a second copy of the same fact.
- **C. A `contextvars` variable** set per request/task. Least code, but
  invisible, and leaks between tests unless every test resets it.

**Recommend A.** The entrypoint already decides which UnitOfWork to build, and
it is the one place that knows whether this is a user, the public or a job.
Unit tests set the actor on `FakeUnitOfWork` once, in its fixture.

**Decided:** A.

### Q2. Granular events: subclasses of the coarse ones, or record both?

- **A. Subclass.** `RespondentEdited(RespondentsChanged)`; dispatch walks the
  MRO. Each site records one event. Settles EB-D5 as "base-class dispatch".
- **B. Record both** at each site: the coarse event for auto-export and a
  granular one for the log. Exact-type dispatch stays, but every site gains
  an event, field changes would record three, and they can drift apart.

**Recommend A**, with the coarse events left outside `ActivityEvent` and a
field change inheriting from both of the ones it needs ([Events](#2-events)).

**Decided:** A, to be tried. If base-class dispatch turns out awkward, B is the fallback.

### Q3. One generic handler, or one per event?

- **A. Generic**: the handler serialises the event's fields into `details`.
  Adding an event is a dataclass and a renderer function.
- **B. Per event**: each event type gets a handler that builds the entry.
  More control, three times the code.

**Recommend A**, with an escape hatch: an event may define
`activity_details() -> dict` if it needs to reshape its fields.

**Decided:** A.

### Q4. How is the activity type stored?

- **A. Plain string** with an explicit `activity_type` class variable, unknown
  values tolerated on read.
- **B. `EnumAsString`.** Its `process_result_value` raises on an unknown value,
  so during a deploy the old code would crash reading a row the new code wrote.
  Every new event would need the two-release split from `docs/deploy.md`.

**Recommend A.** Same reasoning for `actor_kind`, though new kinds will be rare.

**Decided:** A.

### Q5. Store sentences or data?

- **A. Data**, rendered at read time in the reader's language.
- **B. English sentences**, as `RegistrationPage.activity` does.

**Recommend A.** B can never be translated and fixes the wording forever.

**Decided:** A.

### Q6. How fine-grained are respondent entries?

- **A. One entry per single-respondent action** (create, edit, status change,
  delete), pointing at the respondent; **one entry per bulk action** with a
  count. The detail stays in `Respondent.comments` (EB-D10).
- **B. Bulk and project-level only**; single-respondent actions only in
  `Respondent.comments`.

**Recommend A.** Confirmation callers changing statuses is exactly the
"has this been done" trail. The UI can collapse runs of them ("Alex changed
the status of 14 respondents").

**Decided:** A.

### Q7. Public registrations and their auto-reply emails

A project can take thousands of registrations.

- **A. One entry per registration** (and one per auto-reply sent). Complete,
  but most of a busy project's log would be registrations.
- **B. None.** The respondents table and `RespondentEmailSendRecord` already
  hold this; the log records the page opening and closing.
- **C. A daily summary** written by a beat job ("42 people registered on the
  English page").

**Recommend B for now**, with C as a follow-up if people want it in the
timeline. Registrations are not something the team did, and they are excluded
from "last updated" anyway (Q9). If you'd rather have A, it is cheap: the
event is already being recorded.

**Decided:** B for now, **to be checked with the team**. A and C are written up in
[activity_log_registrations.md](../future_work/activity_log_registrations.md).

### Q8. Auto-export runs

Auto-export can run every minute while registrations come in.

- **A. Log every run.** Noise.
- **B. Log turning it on and off, and failures**, collapsing repeated failures
  to the first after a success. The config row already holds the last export.
- **C. B plus a "recovered" entry** after a run of failures.

**Recommend C.** "It stopped working on Tuesday and started again on Thursday"
is what someone looking at a stale sheet needs.

**Decided:** C.

### Q9. What counts as "last updated"?

- **A. Team actions only** (`actor_kind = user`).
- **B. Anything**, including registrations and system jobs.
- **C. Return both**, and let each caller choose.

**Recommend A for auto-archive and the project list**, with the query taking
the actor kinds as a parameter so C is free if it's ever wanted.

**Decided:** A, with the actor kinds as a parameter of the query.

### Q10. Auto-archive: in this work?

Needs a beat job, a threshold, and a warning to the team before it happens.
Archived projects are now frozen (1379, 1455), which it would have needed.

**Recommend out of scope.** This plan delivers the query. A separate story
decides the threshold (6 months? 12 after the first event date?) and whether to
warn first.

**Decided:** Out of scope.

### Q11. Comments: editing, deleting, and personal data in them

- **A. Immutable.** Simple, and a true audit trail. But a comment that names a
  respondent can never be removed, which conflicts with erasure.
- **B. Editable and deletable by their author.** Friendly, but the trail is
  then whatever people chose to leave.
- **C. Immutable, but a manager or admin can redact** one: the text is blanked,
  the row stays, and a `CommentRedacted` entry says who did it and why.

**Recommend C.** It matches "blank the details, keep the row". Comment text is
also a column of its own, so an erasure request can search it.

Related, found while looking: `Respondent.delete_personal_data()` does not
blank that respondent's comments. A comment like "spoke to Jo, she's moving to
Leeds" survives erasure. That's a pre-existing gap, now written up in
[address_check_notes_survive_erasure.md](../future_work/address_check_notes_survive_erasure.md).
The two should be settled alike.

**Decided:** C.

### Q12. Who can read the log, and who can comment?

Permissions are now asked by name, so this is which ones to ask, and which
roles hold them.

- Read: **A.** anyone with `VIEW_PROJECT`, with the flagged entries (Q21) left
  out for those without `VIEW_RESPONDENTS`; **B.** a new `VIEW_ACTIVITY_LOG`,
  held by managers and admins only (EB-D9 named managers as the reader).
- Comment, with a new `COMMENT_ON_PROJECT`: **A.** managers and confirmation
  callers, the same as `COMMENT_ON_RESPONDENTS`; **B.** managers only;
  **C.** everyone, read-only roles included.
- Redact, with a new `REDACT_PROJECT_COMMENTS`: managers (and admins).

**Recommend read A, comment A.** With the flagged entries left out, what
remains is no more than the project's own pages show the same person.
Read-only means "changes nothing", and a comment is a change.

On an **archived** project: `COMMENT_ON_PROJECT` is withheld, as
`COMMENT_ON_RESPONDENTS` is. `REDACT_PROJECT_COMMENTS` stays, because removing
personal data must always be possible; that is why it is a permission of its
own.

**Decided:** Read A, comment A, redact as described.

### Q13. Backfill existing projects?

- **A. No backfill.** Logs start on release day. Honest, but every existing
  project's log opens empty.
- **B. One-off CLI backfill** from what exists: project created (`created_at`,
  `created_by_user_id`), each selection run and reset (run records, with user
  and status), each registration page action (`RegistrationPage.activity`,
  author and action). Marked `"backfilled": true`.
- **C. Union at read time** of the log and the old sources. No migration, but
  every reader carries the old shapes forever.

**Recommend B**, as a CLI command run once after deploy, idempotent (it skips
anything already backfilled). It covers "who ran the selection" for projects
running today, which is the use case people will try first.

**Decided:** B.

### Q14. What happens to `RegistrationPage.activity`?

- **A. Keep it**, and record page events in the log as well. Two records of
  the same thing for a while.
- **B. Stop writing it**, and derive `has_ever_been_published()` and
  `last_published_at()` from the log. One record, but those two answers then
  depend on the backfill being right.

**Recommend A now, B later** as its own small story, once the backfill has run
in production and been checked.

**Decided:** A now. B is written up in
[retire_registration_page_activity.md](../future_work/retire_registration_page_activity.md).

### Q15. How much before/after detail?

- **A. Old and new values for non-personal fields** (title, question, dates,
  number to select, target numbers, selection settings, data sources), field
  names only for anything that may hold personal data (reply-to name and
  address, respondent fields).
- **B. Field names only, everywhere.** Smaller, and the drift question can't
  be answered from the log alone.

**Recommend A.** The target numbers are the heart of the drift question.

**Decided:** A, with a limit on length:

- **Content is never stored**, however short: the page intro, form HTML,
  thank-you page and auto-reply body. The entry says which part changed and its
  old and new length.
- **Any other text over 500 characters** on either side is recorded by its old
  and new length instead of its value. That is the general rule, so a new field
  needs no decision of its own.

See [Before and after values](#before-and-after-values).

### Q16. Reads of personal data

- **A. Exports and downloads in this log now; no page-view log** (but bind
  `user_id` into request logs).
- **B. A plus a separate `personal_data_access` table** for page views, with
  retention, in a later phase of this story.
- **C. Everything in this log**, page views included.
- **D. No read auditing.**

**Recommend A**, with B as a separate story if a customer or a DPO asks for it.
Reasoning in [Auditing reads](#auditing-reads).

**Decided:** A, including putting `user_id` in the request logs.

### Q17. How do we stop new code forgetting to log?

- **A. A test-time `before_commit` guard** ([Keeping it complete](#9-keeping-it-complete)).
- **B. A static check in `just check`**, like `check_uow_convention.py`: flag
  service functions that call a repository write method and never
  `uow.record`. Brittle: writes happen through domain methods and dirty
  tracking, which it can't see.
- **C. Review only.**

**Recommend A.** It needs an allow-list, which is itself useful documentation
of what is deliberately not logged.

**Decided:** A.

### Q18. Project-scoped only?

Site-level events (accounts, invites, global role changes, 2FA) have no
project. Making `assembly_id` nullable would let one table serve both.

**Recommend project-scoped only**, `assembly_id NOT NULL`. A site log has a
different reader (admins), and `two_factor_audit_log` already covers part of
it. (The versions of the terms a user agreed to, 1226, are on the user as well.)
A team membership change *is* project-scoped and is in the first slice.

**Decided:** Project-scoped only.

### Q19. What happens to entries when a user is deleted?

Nothing deletes users today; accounts are disabled. But other tables differ:
`selection_run_records.user_id` and `two_factor_audit_log.performed_by` are
`SET NULL`, most others `CASCADE`.

- **A. `SET NULL`.** The entry stays and reads "a deleted user". Consistent with
  the run records.
- **B. `RESTRICT`.** Deleting a user who has acted on any project fails, which
  forces whoever builds user deletion to decide.
- **C. `CASCADE`.** Loses the audit trail. No.

**Recommend A**, and a line in `personal-data.md` that users should be blanked,
not deleted, to keep the trail useful.

**Decided:** A.

### Q20. Which selection tasks are logged?

- Real selections and replacements: yes.
- Test selections: **recommend yes**, flagged `test: true`, filtered out of
  "last updated" only if you want. "Did anyone test it first?" is a fair audit
  question.
- Google Sheet loads and listing old tabs: **recommend no**. They change
  nothing; the run record keeps them.
- Deleting old tabs: yes, it changes the organiser's sheet.
- The monitor project's runs: no; they are pruned anyway.

**Decided:** As recommended. Test selections are logged, and count as team activity in
"last updated".

### Q21. A personal data flag on entries

Read Only (no personal data) may see the project and counts, "never a
respondent". So some entries must be hidden from that role. Read Only (all
data) holds `VIEW_RESPONDENTS` and sees everything.

Never saving personal data in the log does not remove the need: an entry that
points at one respondent is about that person, and is shown with their name.
And comments are free text.

**How to mark them:**

- **A. A `personal_data` column**, copied from the event class when the entry is
  written. The query filters on it, so pages stay full and the cursor works. An
  entry whose type the running code doesn't know is still filtered correctly.
- **B. No column**: work it out from `activity_type` when reading. Nothing to
  store, and changing our mind about a type applies to old entries too. But the
  query needs the list of types, and comments can only be all or nothing.
- **C. No flag**: the role can't see the log at all (Q12 read B, or the log
  asks `VIEW_RESPONDENTS`). Simplest, but it hides "who ran the selection" and
  "who changed the targets", which that role may know.

**Recommend A**, defaulting to true.

**What is flagged:** every entry with a respondent as its subject, address
check decisions included, and every comment. Bulk entries ("30 people
selected", "412 respondents imported") are counts, which the role may see.

**Comments** are the judgement call. Hiding them all is safe but loses "we
dropped the 18-24 minimum because…" for that role. The alternative is a box
the author ticks, which relies on people judging it correctly. **Recommend
hiding them all to start with**; the column means a tick box can be added later
without a migration.

**The name.** `personal_data` is what you called it and reads well. Strictly the
flag means "about a respondent": every entry holds personal data about the team
member who acted. The column comment and the docs should say so.

**Decided:** A, defaulting to true, with every comment hidden from people without
`VIEW_RESPONDENTS`.

## Phases

Branch `922-activity-log` off `main`. Each numbered step is a commit that
leaves the suite green. ✅ marks a finished step.

1. ✅ **Plumbing.** No visible change.
   1. ✅ `Actor`, `ActorKind` (with a labels dict), `ActivityLogEntry` in
      `domain/activity_log.py`, with `value_change` and `length_change` (Q15).
      Unit tests.
   2. ✅ Table, ORM mapping, migration (new table only: backwards compatible), and
      `ActivityLogRepository` with its fake. Test-data cleanup functions.
      Contract tests run against both.
   3. ✅ Base-class dispatch in `UnitOfWorkEvents._handlers_for`. Unit tests,
      including that auto-export still fires for `RespondentsChanged` itself,
      and that a handler registered for two of an event's bases runs once.
   4. ✅ `ActivityEvent` base class; `uow.actor` and `act_as`; `MissingActorError`;
      the generic handler, registered for `ActivityEvent`.
   5. ✅ Every entrypoint sets its actor: `get_flask_uow()` for the routes, and
      `act_as` in public registration, Celery tasks and the CLI. It changes no
      behaviour yet.
   6. ✅ `activity_log_service`: `add_comment`, `redact_comment`, `list_activity`,
      `last_updated`, `has_happened`; the two new permissions; renderer skeleton.
   7. ✅ `user_id` in the request logs (Q16).
2. ✅ **First slice of events** (EB-D11), one commit per area: project, team,
   targets, respondents, selection, exports, registration pages. Each converts
   its call sites, adds renderers and tests, and turns the coarse
   `RespondentsChanged(assembly_id)` calls in that area into the granular
   subclass, except in `submit_registration`, which is not logged (Q7).
   See [where the code departs from this plan](#where-the-code-departs-from-this-plan).
3. ✅ **Completeness guard** (Q17) and its allow-list. Expect it to find the gaps
   phase 2 missed; fix them in the same step.
4. ✅ **Second slice**, the address check first if its UI is close. Done before
   the guard, so that the guard has everything to check.
5. ✅ **Backfill CLI** (Q13). It makes each entry from its event class, so that the
   personal data flag is right: nothing it writes is about one respondent. The
   old page activity is English text, so only the action, author and time are
   carried over, not the sentence.
6. ✅ **Docs.** `docs/architecture.md` (base-class dispatch, the actor), a new
   `docs/activity-log.md` for the event catalogue and the rules for `details`,
   `personal-data.md`, `roles-and-permissions.md`, `AGENTS.md` (one line: a new
   write records an `ActivityEvent`; the guard enforces it).

Then the UI, as its own story.

Migration: one new table, so `update` not `update-with-downtime`. The new
`activity_type` values are strings read leniently, so later releases add event
types without the two-release split.

Translatable strings arrive in phase 1.6 and phase 2 (the renderers and actor
labels), so the `translate-catalogues` skill applies to those commits.

## Where the code departs from this plan

Found while building it. `domain/activity_events.py` is what is true; the
[event catalogue](#event-catalogue) above is what was planned.

- The actor is checked by the handler that writes the entry, not by
  `uow.record`. So a `FakeUnitOfWork` without handlers needs no actor.
- A clone records `ProjectCloned` and no `ProjectCreated`. It is not a
  `RespondentsChanged`: a clone has no export set up, so there is nothing to
  react.
- Creating or cloning a project makes someone its manager without a
  `TeamMemberAdded`; the first entry already says who.
- Values that are not logged (reply-to, for one) appear in `changes` as `null`,
  so the entry says that they changed.
- Selection events carry `task_type` in place of `test: bool`, and there is an
  extra failure reason, `blocked`. A selection from the database records
  `SelectionCompleted` beside a bare `RespondentsChanged`. Deleting old tabs
  logs its end, not its start.
- The automatic export failing is read from the log itself (the latest of
  failed, recovered and turned on), so no column was needed. It is recorded
  when the last retry fails, and carries no reason.
- Renaming a registration page is a `RegistrationPageEdited`, not an event of
  its own. A page's events carry its name, so an entry about a deleted page
  still says which. Archiving a project records a `RegistrationPageClosed` for
  each page it closes, with `cause` saying so.
- The second slice has fewer event types than planned. A change to a choice
  option is a `RespondentFieldChanged` whose `changes` holds the options before
  and after. `RespondentFieldsAdded` covers both a CSV's columns and the
  standard fields. A target and its derived field changing together is one
  `TargetSourceConfigured`, beside the bare events the auto-export and the
  generated forms react to.
- Images are logged by id only, and a document by its label: a file name could
  name someone. A template's reply-to is named and not shown, as elsewhere.
- `RespondentEmailed` is not there: nothing calls `send_templated_email`.
- The guard (`tests/activity_guard.py`) reads the SQL a UnitOfWork runs rather
  than listening for `before_commit`, so it also sees bulk updates. It covers
  component tests too, where it compares what the fake repositories hold before
  and after. It watches a UnitOfWork built with its event handlers, as
  `bootstrap` does, and not one a test builds to set up its data. The BDD
  suite's server is a separate process, so the guard does not reach it.
  It found one gap: putting the targets in another order was not logged.
- The backfill is `opendlp projects backfill-activity-log`. A project created
  since the log began is skipped. The records do not say who created an older
  project, or which user cancelled a run someone else started, so those entries
  read "an unknown user"; so does any entry whose user has since been deleted.
  Every failed run is put down to "something went wrong".
- Comments and their redaction are written straight to the log by
  `activity_log_service`: nothing else reacts to them.

## Testing

| Level | What |
| --- | --- |
| Unit | Domain objects; base-class dispatch; the generic handler turns each event into the expected entry; missing actor raises; each service records the expected event (asserting on `uow.events`, as now); each renderer, including unknown types and missing keys; a value at and over the 500 character limit, and page content recorded by length only; permission checks on the service functions; every event with a `respondent_id` is flagged as personal data. |
| Contract | `ActivityLogRepository` real and fake: ordering by `occurred_at` then `seq` (an entry inserted late but dated earlier sorts by its date), filters, cursor paging, leaving out flagged entries, `last_team_activity` across several projects. |
| Integration | Against Postgres: a change and its entry commit together; an exception rolls both back; entries from one transaction keep their order; a Celery task's entries carry the starting user; the completeness guard fails on a write with no event. |
| E2E | A route that edits targets leaves an entry naming the logged-in user; a public registration on a project leaves none (Q7 B); a CSV download leaves `export.done`. (Integration, until there is a UI: Read Only (no personal data) gets no flagged entry.) |
| BDD | One scenario per slice once a UI exists. Before that, none: nothing is visible. |

## Risks

- **Every write gets slower by one insert**, inside the transaction. Bulk
  actions record one event, so it's one insert per request in practice. The
  exception would be a per-respondent event inside a loop; the plan avoids it
  (`bulk_mark_as_selected` records `SelectionCompleted` once, not per person).
- **A handler bug fails every write** (accepted in EB-D3). The generic handler
  is small and has no branches per event, which helps.
- **The actor default in `get_flask_uow()` could be wrong for a route** where a
  signed-in user does something as the public. The registration form is the one
  case today, and sets its own. Elsewhere a missing actor raises.
- **A new event about a respondent could forget its flag.** The class default is
  false, so a unit test checks every `ActivityEvent` that has a `respondent_id`.
- **`details` shapes ossify.** Once an entry is stored, its keys are forever.
  The renderer tests pin each shape; the "add keys only" rule is in the docs.
- **Free-text comments are the one personal-data hole.** Mitigated by
  redaction and a searchable column; not closed.

## Found along the way

Not part of this work. Each could become a `future_work/` note; say which you
want.

- `celery/tasks.py:load_gsheet` returns `loaded.people` as its Celery result,
  so a Google Sheet's personal data sits in the Redis result backend until the
  result expires. Written up in
  [gsheet_people_in_redis.md](../future_work/gsheet_people_in_redis.md).
- `Respondent.delete_personal_data()` leaves the respondent's comments, which
  may name them (Q11). Since written up in
  [address_check_notes_survive_erasure.md](../future_work/address_check_notes_survive_erasure.md).
- `email_template_service.assign_auto_reply_template` changes a page without
  `record_edit`, unlike its neighbours.
- `assembly_clone_service.clone_assembly` copies respondents without recording
  `RespondentsChanged`. Harmless today (a new project has no auto-export
  configured) but it would become a log gap.
- `Assembly.update_details()` and `Assembly.set_reply_to()` have no callers
  outside the tests.

## Out of scope

- The UI for browsing, filtering and commenting.
- Auto-archive (Q10).
- Public registrations and auto-reply emails in the log
  ([activity_log_registrations.md](../future_work/activity_log_registrations.md)).
- Retiring `RegistrationPage.activity`
  ([retire_registration_page_activity.md](../future_work/retire_registration_page_activity.md)).
- A page-view access log (Q16 B).
- A site-wide (non-project) audit log (Q18).
- Persisting events for replay, or an outbox. The log is a record for people,
  not an event store; nothing rebuilds state from it.

## Appendix A: what writes to a project today

Taken 2026-12-01, brought up to date 2026-12-22. RQC is
`RegistrationQuestionsChanged`. "Event" is what it records now; "Actor" whether it takes the
acting user. All paths under `src/opendlp/service_layer/` unless shown.

### a. By area

| Area | Functions | Event today | Actor | Other log today |
| --- | --- | --- | --- | --- |
| Project | `assembly_service`: `create_assembly`, `update_assembly_reporting_changes` / `update_assembly`, `set_data_sources`, `archive_assembly`, `unarchive_assembly`; `project_creation_service.create_project*` (4); `assembly_clone_service.clone_assembly` | none | yes | page CLOSE on force-archive; `record_clone` |
| Team | `user_service`: `grant_user_assembly_role`, `change_user_assembly_role`, `revoke_user_assembly_role`, `assign_assembly_role` | none | yes, except `assign_assembly_role` | none |
| Targets | `target_service`: `create_target_category`, `add_target_value`, `update_target_value`, `delete_targets_for_assembly`, `relink_target_value_to_percentage`, `save_all_targets`, `recalculate_minmax_for_assembly`; `target_csv_import.import_targets_from_csv`; `target_suggestions.accept_suggestion` / `accept_all_suggestions` | RSC from `save_all_targets` only when derived fields change | yes, except recalculation | suggestions append to the value comment |
| Respondents | `respondent_service`: `create_respondent`, `import_respondents_from_csv` / `_rows`, `reset_selection_status`, `delete_respondent`, `update_respondent`, `add_respondent_comment`, `transition_respondent_status`; `assembly_service.delete_respondents_for_assembly`; `registration_submission_service.submit_registration` (+ dev variant) | RC everywhere except `add_respondent_comment` | yes, except registration (public) | respondent comments; reset writes a run record |
| Respondent fields | `respondent_field_schema_service` (19 functions), `derivation_service` (4), `target_source_service` (4) | RSC and RQC on most; RQC alone on `guess_field_types` and content blocks; RSC alone on derived field changes; RC on recomputes; none on `upload_large_mapping`, `adopt_field` | yes, except 5 schema helpers | none |
| Settings | `assembly_service`: `add_assembly_gsheet`, `update_assembly_gsheet`, `update_selection_settings`, `update_csv_config`, `get_or_create_*` (2); `export_gsheet_config.save_export_gsheet_config`; three `export_*_to_gsheet`; `respondent_export_service.disable_auto_export`; `respondent_auto_export.run_auto_export` | none | yes, except the config upsert and the auto-export run | none |
| Address check | `address_check_service`: `set_address_check_questions`, `enable_address_check`, `disable_address_check`, `recheck_pool`; `address_review_service`: `decide_address_check`, `clear_address_check_decision`; `invited_address_service`: `replace_invited_addresses`, `delete_invited_addresses` | RC from rechecks, switching off and decisions | yes | respondent comments for decisions |
| Registration pages | `registration_page_service` (about 20 functions, `set_allow_multiple_registration_pages` and `set_auto_generate_form` among them), `registration_document_service` (3), `registration_image_service` (3), `email_template_service` (4) | none | yes | page activity on most page functions; none on assets, templates, delete |
| Emails | `email_send_service.send_registration_auto_reply`, `send_templated_email` (no callers) | none | no | `RespondentEmailSendRecord` |
| Selection | `sortition.start_*` (7), `cancel_task`, `check_and_update_task_health`; `selection_run`: `start_unclaimed_run`, `claim_assembly_for_writing`, `record_db_selection`, `fail_run`, `complete_run`; tasks `_on_task_failure`, `prune_monitor_run_records` | RC from `record_db_selection` | `start_*` and cancel yes; the rest no (the run record holds the user) | run records |

### b. Called from public, unauthenticated routes

`POST /register/<slug>`: `submit_registration` (and through its event, the
auto-export task), `send_registration_auto_reply`.

### c. Writes that take no actor

`user_service.assign_assembly_role`; `target_service.recalculate_minmax_for_assembly`,
`release_links_before_deleting_all`, `relink_fields`;
`respondent_field_schema_service`: `populate_schema_from_headers`,
`apply_reconciliation`, `update_schema_from_headers`, `delete_derived_field`,
`rename_derived_field`; `form_order.mark_questions_changed` and
`registration_form_sync.regenerate_generated_forms` (event handlers);
`address_check_service.switch_off_address_check`;
`export_gsheet_config.save_export_gsheet_config`;
`respondent_auto_export.run_auto_export`;
`registration_submission_service.submit_registration` (+ dev variant);
`email_send_service.send_registration_auto_reply`, `send_templated_email`;
`selection_run`: `start_unclaimed_run`, `claim_assembly_for_writing`,
`record_db_selection`, `fail_run`, `complete_run`;
`sortition.check_and_update_task_health`; tasks `_on_task_failure`,
`prune_monitor_run_records`; `db_utils.seed_database`.

Under Q1 A none of these needs a new parameter: the helpers are called by a
service whose entrypoint set the actor, and the rest are system or public
work whose entrypoint sets that.

### d. Reads that reveal respondent personal data

| Kind | Where | Guard |
| --- | --- | --- |
| Pages | respondents list (25 per page), one respondent, edit form, selected panel in the selection page and progress modal | `VIEW_RESPONDENTS` (edit form: `EDIT_RESPONDENTS`) |
| Downloads (CSV) | respondents export, selected panel, remaining pool | `EXPORT_RESPONDENTS` |
| Service only, no route yet | invited addresses (`invited_addresses_table`), address review queue | `EXPORT_INVITED_ADDRESSES`, `REVIEW_ADDRESS_CHECK` |
| Google Sheets | manual respondents export, auto-export (Celery, no user), Selected/Remaining tabs written by gsheet selection | manage, or none for auto-export |
| Redis | `load_gsheet` task result | manage at the route |
| Email | registration auto-reply | public |
| Dev only | `/backoffice/dev/service-docs/execute` | admin, non-production |
