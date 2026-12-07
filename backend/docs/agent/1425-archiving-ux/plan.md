# 1425 — Archiving from the home page, a clear status, and the gaps the first round left

Status: **implemented (first part)**. The second round on archiving, after
[1379](../1379-archive-project/plan.md). Built on the All projects work
([720](../720-all-projects-table/plan.md)), which made Your projects
member-only and moved the archive confirmation into `_archive_dialog.html`.

**Not in this change:** stopping edits to an archived project. That follows
separately, once the rules for what stays editable are settled.

## 1. What was built

### Registration pages stay shut while the project is archived

- `publish_registration_page`, `reopen_registration_page` and
  `publish_all_registration_pages` raise `CannotPublishWhileArchived` (a
  `CuratedMessage`) while the project is archived. Permissions are checked
  first, so someone who may not manage the page still hears that.
- Closing and unpublishing stay allowed: they take a page *out* of service.
- The registration editor's preview step offers neither Publish nor Re-open on
  an archived project and says why instead
  (`#archived-publish-note`). A post that gets there anyway comes back to the
  preview step with the same reason as a flash.

### Your projects: Active / Archived

- **One address.** `/backoffice/dashboard` lists the viewer's active projects,
  `/backoffice/dashboard?show=archived` their archived ones (member-only, as
  720 made it). Any other `show` value is the active view.
- **The toggle** is a new component, `components/toggle_group.html`, with a
  showcase entry (Components → Toggle Group). Its segments are links, not a
  form: choosing one loads that view, so it is navigation, a `<nav>` named
  "Show projects" with `aria-current="page"` on the selected link. The
  selected segment is filled with `--color-primary-action`, the other is
  `--color-body-text` on a `--color-borders-dividers` track
  (`.toggle-group` in `main.css`).
- **The old address** `/backoffice/projects/archived` answers 301 to
  `/backoffice/dashboard?show=archived`, with the rest of its query string, as
  the old `/assembly/…` URLs do. The Archived projects button is gone; All
  projects (admins) and Create project stay. `archived_projects.html` and
  `user_service.get_user_archived_assemblies` are removed.
- The archived view's cards show the status tag; its empty state says how a
  project is unarchived.

### The project card and its menu

- **Stretched link.** A link cannot hold a button, so the card
  (`components/project_card.html`) is now a plain container: the title is its
  only link, and the link's `::after` covers the card (`.project-card__link`
  in `main.css`). The hover border and shadow are CSS rather than inline
  handlers, and the card shows the focus ring while the title is focused
  (`:has(:focus-visible)`). Tab reaches the title, then the ⋮ button.
- **The menu**, for those who may archive the project (`ARCHIVE_PROJECT`):
  a 24×24 `icon_more_vert` button with a grey hover ground (`.icon-button`),
  above the stretched link. One item: *Archive project* on an active card,
  *Unarchive project* on an archived one. It is the WAI-ARIA menu button
  (`menuButton`), extended by `projectRow`, now shared by the All projects
  table and the cards; `projectRow` gained `openUnarchive` / `cancelUnarchive`
  beside the archive pair.
- **The confirmations** are rendered with each card, not fetched: the menu
  has a single item, the dialog is small, and rendering it in place keeps the
  focus handling of `projectRow` as it is in the table. They sit outside the
  menu's z-index layer so they open over the whole page.
  - Archive: `archive_dialog`, which says how many published pages archiving
    will close. `list_your_projects` counts them for every card in one query.
  - Unarchive: a new `_unarchive_dialog.html` — "Unarchive this project?",
    *Keep it archived* / *Unarchive project*, the action primary and focused,
    as archiving is, since both can be undone. It says the registration pages
    stay as they are.
- **Coming back.** Both forms post `return_to=dashboard` and
  `return_query` (`show=archived` or empty). The route rebuilds the address
  from that one known value (`_list_return_url`, which also serves All
  projects), so the form cannot send anyone elsewhere. The flash is the usual
  "Project archived" / "Project unarchived".
- `project_listing.list_your_projects(uow, user_id, status)` returns
  `ProjectCard`s: the project, whether the viewer manages it, and its
  published pages count.

### Project details: the Status row

- **The badge** is a dot variant of the `tag` component,
  `tag(text, colour, dot=true)`: a pill with a 1px border in the colour's
  border token and a dot in the text colour. Green "Active" uses the success
  tokens; grey "Archived" uses the subtle panel ground with
  `--color-disabled-borders`. modal.html's `status_badge` describes task
  progress, so it was not reused.
- **The pencil** (`icon_pencil`, accessible name "Change status") sits at the
  end of the row for managers only (`project_details/_status_control.html`,
  which replaces `_archive_control.html`). It opens the row the way the rows
  edited in place above it open (Figma 7247-10658): a status dropdown holding
  the status as a badge, with a tick and a red X. The dropdown is a menu
  button whose items, Active and Archived, are `menuitemradio`s. The tick takes
  a changed status to its confirmation (Archive on an active project, Unarchive
  on an archived one); an unchanged status, the X or Escape close the row. The
  behaviour is the `statusEdit` Alpine component (`status-edit.js`), which
  carries `menuButton`'s state. The banner on an archived project keeps its
  own Unarchive button, which acts at once, as before.

### Project details: the Registration link card

- When the page the card shows is closed, a grey "Closed" tag and "Registration
  is closed. These links tell visitors so." stand above the links (a closed
  page's address leads to the registration-closed page).
- When the project is archived, the card says "This project is archived.
  Unarchive it to publish or reopen its registration pages." — the same words
  the refusal uses.

## 2. Decisions

- The card menu on the Archived view has one item, *Unarchive project*, with a
  confirmation like archiving's.
- One dashboard address with `?show=archived`; the old Archived projects
  address redirects there.
- The Status row's pencil opens a status dropdown, as the design draws it
  (7247-10658); the tick then opens the same Archive / Unarchive confirmation
  as the card, replacing the Archive project button there. (The first version
  opened the confirmation straight from the pencil.)
- The registration-status chips drawn on the cards in the design (open, test
  mode, closed…) are not part of this change.

## 3. Tests

- Unit: `test_registration_page_service.py`
  (`TestArchivedProjectKeepsItsPagesShut`), `test_registration_page_multi.py`
  (bulk publish refused), `test_project_listing.py` (`TestListYourProjects`),
  `test_user_service.py`, `test_exception_user_msg.py`.
- Component: `test_backoffice_registration_view.py`
  (`TestArchivedProjectLifecycle`), `test_archive_project.py` (the Status row,
  the archived view, the toggle, the redirect, the card and its menu, coming
  back to the same view), `test_project_details_page.py` (the closed note).
- JS: `project-row.test.js` (the unarchive confirmation's focus handling),
  `status-edit.test.js` (the status dropdown, the tick, the X and Escape).
- BDD: `backoffice-assembly.feature` — archiving from a card's menu and
  unarchiving from the Archived view, with the toggle; no menu for a reader.
  The existing archive scenarios go through the Status row: the pencil, the
  dropdown, Archived and the tick, once with the keyboard alone.

## 4. Follow-up

- Prevent edits while a project is archived (a separate change).
