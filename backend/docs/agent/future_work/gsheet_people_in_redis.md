# Future work: loading a Google Sheet leaves respondents' data in Redis

Found while planning the activity log (sc-922). Written to be pasted into an
issue.

## Problem

`load_gsheet` in `entrypoints/celery/tasks.py` checks that a project's Google
Sheet can be read before a selection. It returns what it loaded:

```python
return True, loaded.features, loaded.people, loaded.already_selected, report
```

Celery pickles a task's return value into its result backend, which is our
Redis. So `loaded.people` and `loaded.already_selected` - every respondent in
the sheet, with whatever columns the organiser put there - are stored in Redis
each time someone presses the button to check their spreadsheet.

Nothing sets `result_expires`, so Celery's default applies and each result is
kept for a day.

**Nothing uses either value.** `sortition._process_final_result` copies `people`
onto `LoadRunResult`, ignores `already_selected`, and no route or template reads
`LoadRunResult.people`. The screens use `features` and the report.

## Why it matters

- Caching personal data in Redis is allowed by our rules in
  [personal-data.md](../../personal-data.md), as Redis is not long-term storage.
  But this copy serves no purpose, nobody chose it, and that page doesn't
  mention it.
- Erasing someone does not reach it. For up to a day after they are erased, or
  removed from the sheet, their details are still there.
- A Redis dump or backup taken in that time holds the whole sheet.

`run_db_select` and `run_gsheet_select` return the selected people's external
IDs, which can be an email address or a name: see
[personal_data_leak.md](personal_data_leak.md). The same question applies to
them, but those values are used.

## What to do

1. **Return only what is used**: `(success, features, report)`. Remove `people`
   from `LoadRunResult`.
2. The shape of the result changes, and a result written by the old worker may
   be read by the new web process during a deploy, or the other way round. Have
   `_process_final_result` accept both lengths for one release.
3. Consider setting `result_expires` explicitly to an hour or two for all tasks.
   The run record in the database is what the pages read once a run is
   finished, so little depends on the result lasting. Check
   `get_selection_run_status` before choosing.
4. If (1) is not done soon, say in `personal-data.md` that the copy exists.

## Tests

- The task's return value has no `People` in it.
- `_process_final_result` reads the old shape and the new one.
