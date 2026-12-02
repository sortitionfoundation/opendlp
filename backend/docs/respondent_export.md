# Respondent Export

Organisers can export an assembly's respondents from the Respondents page via
the **Export** button, which opens a modal (loaded with HTMX).

## Destinations

- **CSV download** — generated in memory and streamed as an attachment. No file
  is written to disk or long-term storage, consistent with the GDPR
  requirements in `CLAUDE.md`.
- **Google Sheets** — written into a worksheet of an existing spreadsheet via
  `gspread`, using the same service account as the selection Google Sheets
  workflow. The organiser supplies the spreadsheet URL and worksheet name; these
  are saved to the `AssemblyExportGSheet` model, under the `RESPONDENTS` export
  kind, and pre-filled on later exports. The service account must have edit access to the sheet (share it with
  the service-account email shown in the modal).

## Filtering

Exports cover either all respondents, a single `selection_status`, or the
combined `SELECTED`-or-`CONFIRMED` set. `DELETED` respondents are never
exported.

An export can also be narrowed to one selection round: the respondents a
single selection run picked (`selection_run_id`), such as the third
replacement round. The round filter combines with the status filter. It is
offered in the export modal once anyone has been selected, and the CSV route
takes it as `?round=<run id>`. The automatic Google Sheets export has no round
filter: it rewrites the tab with every round, so an export with the automatic
box ticked and a round chosen is refused rather than narrowed once and then
widened again by the next change.

## Columns

The export is the richer inverse of CSV import:

1. the id column (the assembly's configured `csv_id_column`, else `external_id`);
2. every field in the assembly's field schema, in schema order (fixed fields,
   attributes and derived fields);
3. any leftover attribute keys not in the schema, sorted;
4. internal columns: `selection_status`, `source_type`, `registration_page`,
   `selection_run_id`, `selection_round`, `created_at`, `updated_at`;
5. `view_url`, the absolute URL of the respondent's page in OpenDLP.

`registration_page` is the current `url_slug` of the registration page the
respondent signed up through, so an organiser can match it to a page in
OpenDLP. It is the slug the page has now, not the one it had at sign-up; that
is deliberate, as the column is for finding the page. It is blank for
respondents who did not come from a registration page (CSV import, manual
entry).

`selection_round` names the run in `selection_run_id` as the selection page
names it in the run history ("Initial selection", "Replacement selection
(round 3)"), in the language of whoever runs the export (the default language
for the automatic export). It is blank for respondents no selection run holds:
the pool, and anyone moved back to it.

`view_url` is built from the `APPLICATION_URL` setting, not with `url_for`,
because the automatic export runs in a Celery worker with no Flask app or
request to take the host from. It is blank when `APPLICATION_URL` is unset. The
path is written out by hand in `respondent_view_url`, so it must follow the
`respondents.view_respondent` route; the e2e test in
`tests/e2e/test_respondent_export.py` follows the exported link to catch drift.

## Re-importing an exported file

CSV import recognises and skips the internal columns and `view_url` above, so an exported file
re-imports cleanly (skipped columns are reported in the import status). A fresh
import always lands respondents in `POOL`. `stay_on_db` is honoured when
creating a new record but must never be silently overwritten on an existing one.

## Design

The export machinery lives behind an abstract target so CSV and Google Sheets
share the same tabular-data builder:

- `service_layer/respondent_export_service.py` — `build_respondent_table`,
  `resolve_status_filter`, `export_respondents`, `export_respondents_to_gsheet`.
- `adapters/tabular_export.py` — `TabularData`, `AbstractTabularExportTarget`,
  `CsvExportTarget`, `ExportTargetError`.
- `adapters/gsheet_export.py` — `GSheetExportTarget` (gspread).

The two targets are wired differently on purpose. The **CSV target is
constructed inline** in the blueprint: it is pure in-memory work with no external
service, so it is fully exercised by the normal tests and needs no seam. The
**Google Sheets target is injected** through an app factory
(`gsheet_export_target_factory`, registered in `flask_app.py`): writing to it
calls the real Google Sheets API, so tests override the factory with
`FakeGSheetExportTarget` (in `tests/fakes/google.py`) and no real Google access is
needed.

When a Google Sheets write fails — most commonly because the sheet has not been
shared with the service account — `GSheetExportTarget` raises `ExportTargetError`
(wrapping the underlying `gspread` exception) so the blueprint can flash a
controlled "share the sheet with …" message instead of returning a 500.
