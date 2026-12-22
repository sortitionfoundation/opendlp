# 720 — Your projects shows your own; admins get All projects

Status: **implemented**. As projects pile up, the backoffice home page lists
only the projects the viewer is a member of, and admins get a separate All
projects table with pagination, sorting, filters and row actions.

Later changes: the search box, the sortable column headers and the home page
without its All projects button are in
[1453-project-search](../1453-project-search/plan.md).

## 1. Decisions

- **Your projects lists your own, for everyone.** The home page
  (`backoffice.dashboard`) lists the active projects the viewer holds a role on.
  Before, an admin got every active project there. Organisers and users see no
  change.
- **Archived projects follows.** It is the archived side of Your projects, so it
  too lists only the viewer's own archived projects, admins included. (It is
  now the Archived view of Your projects, `?show=archived`; see
  [1425-archiving-ux](../1425-archiving-ux/plan.md).) Every
  archived project is in All projects with the Archived status filter.
- **No feature flag.** Only admins' home page changes, and the way to the rest
  is one button away.
- **`get_user_assemblies` is unchanged.** It answers what a user may *see* (an
  admin: everything) and is used for that elsewhere, such as the title
  uniqueness check. The lists use the new
  `user_service.get_user_member_assemblies(uow, user_id, status)`.
- **Where it lives:** All projects is the Projects tab of Site Admin,
  `GET /admin/projects` (`admin.list_projects`, template
  `admin/projects.html`). It is the first tab, before Users and Invites, and
  `/admin/` lands on it. It is drawn like the other two: the Site Admin
  header and tabs, the filter section, the table and the pagination. The dashboard's "All projects" button and its empty-state link
  lead there. The row actions stay with the other project routes in the
  backoffice blueprint and come back to the tab.
- **Who may open All projects:** whoever holds `GlobalPermission.SEE_ALL_PROJECTS`,
  today admins. The route uses
  `require_global_permission(GlobalPermission.SEE_ALL_PROJECTS)`, so anyone else
  gets a 403, as the other permission-guarded pages do; the service checks again
  with `check_global_permission` and raises `InsufficientPermissions`.
- **Columns:** Title (a link, with a "Member" tag when the viewer holds a role on
  the project) · Status (Active / Archived, the `tag` component and
  `assembly_status_labels`) · Registration · Data source (OpenDLP / Google
  Sheets, the glossary's spelling) · Respondents · Created, and a ⋮ menu.
  Left out: last updated as a column (it is a sort option), updated by and
  tags (neither is recorded yet).
- **Registration, with several pages:** the liveliest page speaks for the
  project — Published if any page is published, else Test if any page is in
  test, else Closed if it has pages, else "No page". A project taking
  registrations through one of four language pages is taking registrations.
  `registration_page.summarise_registration()`.
- **Respondents** counts as the data source card does: every respondent except
  deleted ones (`count_by_assembly_id`'s rule), test submissions included.
- **Row actions:** Archive (opens the same confirmation as the project's own
  page, which says when it will also close published registration pages) or
  Unarchive, and "Add me as Project Manager" when the admin holds no role on the
  project. Archive is the dialog's default action, as on the project page.
  Adding yourself sends no email.

## 2. Query parameters

All on `GET /admin/projects`, so a view can be bookmarked or shared.
Unknown values fall back to the default rather than failing
(`entrypoints/all_projects_params.py`).

| Parameter | Values | Default |
|---|---|---|
| `status` | `active`, `archived`, `all` | `active` |
| `registration` | `published` (has a published page), `unpublished` (has none), empty | any |
| `member` | an email; projects that user holds any role on, case ignored | none |
| `sort` | `created`, `updated`, `title` (case ignored) | `created` |
| `dir` | `asc`, `desc` | `desc` for the dates, `asc` for title |
| `page` | 1… | 1 |
| `per_page` | 1–100 | 20 |

Ties are broken by id, so pages never overlap or skip a project.

## 3. How it works

- **Repository:** `AssemblyRepository.list_page(AssemblyListQuery, limit,
  offset) -> (assemblies, total)` does the filtering, ordering and paging in
  two queries (the page and the count). The published filter and the member
  filter are subqueries on `registration_pages` and on `user_assembly_roles`
  joined to `users`.
- **The facts beside each row are fetched for the whole page at once**, one
  query each, however many rows: `assembly_gsheets.get_by_assembly_ids`,
  `target_categories.count_by_assembly_ids`, `respondents.count_by_assembly_ids`,
  `registration_pages.statuses_by_assembly_ids`. The data source comes from
  `assembly_service.determine_data_source`, fed with those counts, so it agrees
  with the project's own page. Nothing loads an `Assembly`'s respondents
  (`create_detached_copy` does, which is why the rows are plain `ProjectRow`s).
- **Service:** `service_layer/project_listing.list_all_projects()` returns a
  `ProjectPage` of `ProjectRow`s. Paging out of range falls back to page 1 and
  20 per page, as the admin users list does.
- **Fakes:** the fake assembly repository is given the fake registration pages
  so it can answer the published filter as the SQL subquery does. The contract
  tests run every new method against both.
- **Row actions come back to the same view.** The archive, unarchive and add-me
  forms post `return_to=projects` and the page's query string. The route
  rebuilds the URL from the known parameters only (`AllProjectsParams`), so the
  form cannot send anyone to another address.
- **The ⋮ menu** is the WAI-ARIA menu button (`menuButton`), extended by the
  `projectRow` Alpine component with the archive confirmation. The
  confirmation is `project_details/_archive_dialog.html`, shared with the
  project details page.
- **Add me as Project Manager** (`POST /backoffice/project/<id>/add-me`) goes
  through `grant_user_assembly_role`, and flashes "You are now a Project Manager
  of …".

## 4. Tests

- Contract (fake and SQL): `list_page` filters, sorts, ties and paging; the four
  bulk methods.
- Unit: `test_project_listing.py` (permission, the facts, paging, the query
  string), `test_user_service.py` (member lists).
- Component: `test_all_projects.py` (who may open it, the table, filters in the
  URL, the empty state, the row actions and their way back, the home page);
  `test_admin_user_management.py` (`/admin/` lands on the Projects tab, which
  comes first).
- BDD: `features/all-projects.feature`.
