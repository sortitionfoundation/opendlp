# 1167 — Which round picked a respondent

Status: **implemented**. Story sc-1167: "I want to be able to easily identify
and download replacements. At the moment they go into the 'selected' group and
I don't know who is who." The two requirements agreed on the story:

1. export the respondents selected in a given round (for example "replacement
   round 3");
2. a column in the Respondents list that says which round each person was
   selected in.

## 1. What was already there

- A respondent picked by a database selection carries `selection_run_id`, the
  task id of the run that picked them (`Respondent.mark_as_selected`, through
  `bulk_mark_as_selected` in `selection_run.complete_run`). It stays through
  confirmation and withdrawal, and is cleared by a manual move into or out of
  the pool, by a reset to the pool and by deleting the person's details.
- The selection page names every run by its place in the history
  (`service_layer/selection_history.name_history`): "Initial selection",
  "Replacement selection (round 3)", "(previous)" for runs before a reset or a
  later initial selection. Replacement rounds are numbered from one within each
  era.
- A completed run's window lists the people it selected, with a CSV download.
- The respondent export carried the raw `selection_run_id` (a UUID) and nothing
  readable. The Respondents list had a status filter and no way to see or pick
  a round.

## 2. Decisions

- **One naming.** A round is named exactly as the selection history names its
  run, so the Respondents tab, the export and the selection page agree. No
  second, shorter scheme.
- **Column.** "Selected in", after Status. The run's name links to that run on
  the selection page (`selection.view_assembly_selection` with
  `current_selection`), where the run's own window and downloads are. People no
  run holds show a dash.
- **Filter.** A "Selected in" select beside the status filter, shown once
  anyone has been selected (or while a round is chosen). Its first option is
  "All respondents"; then every run that holds someone, oldest first, each with
  its count. Runs nobody points at any more are left out. The query parameter
  is `round=<run id>`. Status and round combine; each select, the pagination
  and the Export button keep the other's value. A value that is not a UUID
  matches no one, as an unknown status does.
- **Export column.** Every export gains `selection_round` beside
  `selection_run_id`, including the downloads from a run's window, which go
  through the same table. The import skips it like the other export-only
  columns (`INTERNAL_IMPORT_SKIP_COLUMNS`). The name is in the exporting
  user's language; the automatic export runs in the default language.
- **Export filter.** The export modal offers "Selected in" once anyone has been
  selected, preselected from the Respondents tab; the CSV route takes
  `?round=<run id>`. It applies to a CSV download and to a one-off Google
  Sheets export.
- **Automatic export takes no round.** The automatic Google Sheets export
  rewrites the tab whenever respondents change, with the saved status filter
  only. A round chosen with the automatic box ticked is refused, in the route
  and in `export_respondents_to_gsheet`, rather than exporting one round now
  and every round on the next change. The modal starts from all respondents
  while the automatic export is on. Saving a round with the automatic export
  would need a new column on `AssemblyExportGSheet`; out of scope.
- **Google Sheets selections.** Runs that select from Google Sheets do not
  write respondents in the database, so they never appear in the column or the
  filter.

## 3. What changed

| Layer | Change |
|---|---|
| Repository | `get_by_assembly_id_paginated` and `get_by_assembly_id_statuses` take an optional `selection_run_id`; `count_by_selection_run(assembly_id)` counts respondents per run in one query. SQL and fake, held together by contract tests. |
| Service | `selection_history.selection_rounds(summaries, counts)` lists the runs that hold respondents with their names; `respondent_service.get_selection_rounds(uow, assembly_id)` reads both. `get_respondents_for_assembly_paginated` takes `selection_run_id`. The export functions take `selection_run_id`, and `respondent_export_table` names each run. |
| Routes | `view_assembly_respondents` reads `round`, passes the round options and names. `export_respondents_csv`, `export_modal` and `run_export` take the round. |
| Templates | `backoffice/assembly_respondents.html` (column, filter, links keep both filters), `backoffice/respondents/export_modal.html` (round select with a hint). |
| Docs | `docs/respondent_export.md` (filter and column). |

No migration: `respondents.selection_run_id` already exists.

## 4. Tests

- Contract: `tests/contract/test_respondent_repo.py::TestSelectionRunFiltering`.
- Unit: `test_selection_history.py::TestSelectionRounds`,
  `test_respondent_service.py` (filter by run, `get_selection_rounds`),
  `test_respondent_export_service.py` (the column, the round filter, the
  automatic export refusing a round).
- Component: `test_backoffice_respondents.py::TestRespondentsSelectedInRound`,
  `test_respondent_export.py::TestExportBySelectionRound`.
- BDD: `features/export-respondents.feature`, "Organiser finds and downloads
  the people one replacement round picked".
- The recorded `respondent-field-spec.json` fixture lists `selection_round`
  among the columns the import ignores.

## 5. Not in this change

- The respondent's own page still shows the run id under "Selection run ID:";
  it could show the run's name too.
- Respondent history (comments) in the export, raised on the story as an
  alternative, is not needed for these two requirements.
