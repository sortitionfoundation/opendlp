# Make the stored `assemblies.data_source` the truth

Turned up while working on `720-all-projects-table`. Written to be pasted into
an issue.

## Problem

Where a project's data lives is answered in two places that can disagree:

- `Assembly.data_source` (a `DataSource` enum: `UNDECIDED`, `OPENDLP`,
  `GSHEET`), added by migration `6c497e53fc43`. The comments call it "a
  statement of intent" - what the organiser said.
- `assembly_service.determine_data_source(gsheet, csv_status, stored)`, which
  works the answer out at read time:

  ```python
  if gsheet:                              return "gsheet", True
  if csv_status and csv_status.has_data:  return "csv", True
  return _STORED_DATA_SOURCES.get(stored, "csv"), False
  ```

  The data wins; the stored choice only counts before there is any.

So `assembly.data_source` looks like a fact but is not one, and any code that
reads it directly gets the wrong answer for many projects. Two reasons:

1. **Existing rows were never backfilled.** The migration added the column
   with `server_default=""`, and its docstring says every existing project gets
   `UNDECIDED`. Every project created before it - every Google Sheets project
   among them - reads as `UNDECIDED`, which `determine_data_source` maps to
   `"csv"`.
2. **Nothing keeps it in step with the data.** It is set on project creation
   (`project_creation_service.py`), by the data source dialog's save
   (`blueprints/data_source.py`) and by CSV uploads of targets and respondents
   (`data_source.py`, `respondents.py`). These add data without setting it:
   - registration sign-ups (`registration_submission_service.py`)
   - targets created by hand or derived (`target_service.py`)
   - `derivation_service.py`, and the Celery task in `celery/tasks.py` that
     records `RespondentsChanged`

   The unit test `determine_data_source(None, status, stored=GSHEET) ==
   ("csv", True)` in `tests/unit/test_data_source_service.py` covers exactly
   this disagreement.

### What it costs

- **No database queries by location.** "Just the Google Sheets projects" or
  "just the OpenDLP projects" cannot be a `WHERE data_source = ...`; it needs
  the gsheet configs and the target and respondent counts for every assembly,
  then a pass in Python. The All projects table
  (`service_layer/project_listing.py`) works out each row's location only after
  the page is fetched, so it cannot filter or sort by location in SQL. With a
  trustworthy column it could, along with any report or CLI command that wants
  the split.
- **A trap for readers.** Anyone reading the domain model will reasonably
  assume `assembly.data_source` is where the data lives.
- **Repeated loading.** `targets.py`, `respondents.py`, `selection.py`,
  `target_sources.py` and `respondent_field_schema.py` each fetch the gsheet
  config and CSV status (errors ignored with `contextlib.suppress`) and then
  call `determine_data_source` - much of what `get_assembly_nav_context`
  already does. `stored_data_source()` exists only to feed it.
- **Two vocabularies.** The function returns the strings `"gsheet"` / `"csv"`;
  the domain uses `DataSource.GSHEET` / `DataSource.OPENDLP`, translated by
  `_STORED_DATA_SOURCES`. Templates, `get_tab_enabled_states`,
  `AssemblyListing` and `ProjectRow` take the string.

## What `determine_data_source` still does that the column cannot

The `locked` half of its answer - "can the location still change?" - depends
on whether data exists, not on what anyone said. The data source dialog's save
relies on it (`location = nav.data_source if nav.data_source_locked else ...`
in `blueprints/data_source.py`). However well the column is kept, that
question still needs the data, so the function shrinks rather than vanishes.

## Proposal

1. **Backfill with a data migration.** Set `GSHEET` where an `assembly_gsheets`
   row exists, otherwise `OPENDLP` where the assembly has any target categories
   or respondents. Leave the rest `UNDECIDED`. It writes only values the
   running release already knows, to a column it already reads, so it should be
   backwards compatible - check against
   [Writing Migrations for Zero Downtime Deploys](../../deploy.md#writing-migrations-for-zero-downtime-deploys).
   A gsheet config is never deleted anywhere, so "has a gsheet config ⇒
   `GSHEET`" stays true once it is true.
2. **Keep the column in step on every write.** Every path that adds a gsheet
   config, a target category or a respondent must leave `data_source` set
   (an `UNDECIDED` project becomes `OPENDLP` when OpenDLP data arrives). Better
   to do it in one place - the domain, or a handler - than in each of the
   writers listed above. A handler on `RespondentsChanged` covers respondents,
   but targets raise no equivalent event, so that needs deciding. A test that
   walks each writer and checks the column afterwards would stop a new writer
   slipping past.
3. **Read the column.** Replace the location half of `determine_data_source`
   with `assembly.data_source`, and keep the rest as something like
   `is_data_source_locked(gsheet, csv_status)`. Drop `stored_data_source()`.
   Move the callers from the `"gsheet"` / `"csv"` strings to the enum while at
   it, or decide explicitly to leave that for later.
4. **Then** add location filtering to the repositories (`list_filtered`, the
   paged listing) as plain column filters.

Independent of all this, the five blueprints that rebuild the nav context by
hand could use `get_assembly_nav_context`. That is worth doing whether or not
the rest goes ahead.

## Questions to settle

- Should a project with neither data nor a choice stay `UNDECIDED` after the
  backfill, or become `OPENDLP` (which is what it already behaves as)? Leaving
  it `UNDECIDED` keeps "nobody has said" distinguishable, at the cost of
  location queries treating `UNDECIDED` as OpenDLP.
- Can a Google Sheets project gain OpenDLP data (e.g. a registration page)? If
  so, step 2 needs a rule for which wins, matching today's "gsheet config wins".
