# 1453 — Projects tab: search by title or registration URL

Status: **implemented**. Site Admin → Projects (`/admin/projects`) gets one
search box that finds a project by its title or by the address of any of its
registration pages, so an admin whose slug clashes can find the project that
holds it. Sorting moves from two selects to the column headers, and the home
page loses its All projects button.

## 1. Decisions

- **One search box, `q` in the URL.** Labelled "Search", placeholder "Search
  by title or registration URL". It sits in the filter card after Status and
  Registration, before the team member picker; "Clear all" then "Apply
  filters" close the card. The design's placeholder says "title, email or
  registration URL"; email is left out (see below).
- **What it matches:** case ignored, anywhere in the text, the project title
  or the `url_slug` or `short_url_slug` of any of its registration pages.
  `%` and `_` are characters to find, not wildcards.
- **A pasted address finds its page.** A registration page is served at
  `<site>/register/<url_slug>` (its thank-you page, images and documents
  under it) and at `<site>/r/<short_url_slug>`
  (`REGISTRATION_PATH_PREFIXES` in `blueprints/registration.py`). A search
  without spaces that holds either prefix searches for the path segment after
  it; the scheme, host, query and fragment are ignored. The box keeps what was
  pasted.
- **Bad values are no search.** `q` is trimmed; one longer than 200
  characters, or holding a NUL (which Postgres cannot take in a string), is
  dropped, so a shared or bookmarked URL never fails. `is_filtered` counts it,
  so no match shows "No projects match these filters." "Clear all" clears it.
- **Email stays the team member picker.** The picker puts a user id, not an
  address, in the URL, so that no email address ends up in a query string. A
  free-text email search would break that rule, so it is not merged into the
  search box. Open question for the team: keep the picker, or accept emails
  in the URL?
- **Sorting is on the headers.** Title, Created and Updated are links in
  their `<th>`. The sorted column turns the other way; another column starts
  in its own default (newest first for the dates, A to Z for the title). The
  links keep the filters and go back to page 1. The sorted header carries
  `aria-sort` and an up or down arrow with an "Ascending" / "Descending"
  tooltip; the others carry no `aria-sort`, as the APG sortable table does.
  `sort` and `dir` in the URL are unchanged; the filter form carries them,
  and `per_page`, in hidden fields.
- **Columns:** Title · Status · Registration · Data source · Respondents ·
  Created · Updated · Actions. Updated is the project's `updated_at`, already
  on the row: no extra query.
- **Project type is left out.** Project types are parked.
- **The home page has no All projects button.** Site Admin, in the account
  menu, opens on the Projects tab. The empty state for an admin with no
  projects says every project is under the Projects tab of Site Admin, and
  links there.

## 2. How it works

- `AssemblyListQuery.search` (`service_layer/repositories.py`).
- SQL (`SqlAlchemyAssemblyRepository.list_page`): `title ILIKE` or an
  `EXISTS` on `registration_pages` for the project matching either slug, all
  through `icontains(..., autoescape=True)`. Still two queries, the page and
  the count.
- Fake (`tests/fakes/repositories/assemblies.py`): the same rule over the fake
  registration pages. The contract tests run both.
- `AllProjectsParams` (`entrypoints/all_projects_params.py`): reads `q`
  (`search`), turns a pasted address into its slug in `list_query()`, and
  gives the template `aria_sort(column)`, `sort_args(column)` (the header
  link) and `form_kept_args()` (the hidden fields).
- `table_head` (`components/table.html`) takes `sort_href` and `aria_sort`
  per column, for any table sorted by the server.

## 3. Tests

- Contract: `TestListPage` search tests (title, either slug, a project with
  two matching pages listed once, other filters kept, wildcards literal).
- Unit: `TestAllProjectsSearch`, `TestAllProjectsSortHeaders` in
  `test_project_listing.py`.
- Component: `test_all_projects.py` — the search box and its label, a search
  narrowing the table, a pasted address, header links and `aria-sort`, no
  Sort by / Order selects, the Updated column, and the home page without the
  button.
- BDD: `features/all-projects.feature` reaches the tab through the account
  menu, finds a project by a pasted registration address, and sorts by the
  Title header.
