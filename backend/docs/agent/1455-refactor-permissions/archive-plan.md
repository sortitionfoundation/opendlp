# Archive permissions without `even_if_archived`

Follow-up to [the archiving plan](../1379-archive-project/plan.md) and
[PR #512](https://github.com/sortitionfoundation/opendlp/pull/512) (sc-1455).

Status: plan, reviewed and agreed. Nothing is implemented.

## The problem

An archived project withholds the permissions in `WITHHELD_WHILE_ARCHIVED`
(`domain/permissions.py`). That part is good: one rule, in one place, and every
check and every page built from `project_perms` follows it.

But some permissions cover two actions, one that an archived project should
refuse and one it should allow. PR #512 dealt with those by passing
`even_if_archived=True` at the call site. Fourteen call sites now do. The worst
are publish and reopen (commit 67118c01): the permission is withheld, the call
overrides the withholding, and then `_refuse_if_archived` refuses again by hand.

If this pattern stays, the next project state will bring `even_if_X`.

## The aim

- Remove `even_if_archived` completely.
- Keep `WITHHELD_WHILE_ARCHIVED` as the only statement of what an archived
  project refuses.
- Let anyone who can edit respondents go on doing so while the project is
  archived (the right to rectification).
- Tell a user when a refusal is caused by archiving, wherever it is raised.

## Decisions already made

| Question | Decision |
|---|---|
| Does unpublish go with publish or with close? | With publish. It moves a page to test mode, where it takes test submissions, and archiving closes test pages to stop that. |
| Is editing page URLs while archived still needed? | Yes. Slug reuse will only check non-archived projects, so no edit is needed to free an address. But if another project takes the address in the meantime, the archived project must change its own before it can be unarchived. |
| Who may edit respondents while archived? | Everyone who holds `EDIT_RESPONDENTS`, confirmation callers included. |
| Should an edit on an archived project trigger the automatic Google Sheets export? | Yes. The exported copy should be corrected too. |
| Is the full edit (eligibility, consent and the other flags, derived fields) allowed, or only contact details? | The full edit. |
| One generic refusal message, or keep each route's own wording? | Generic. Controls for a refused action are normally not shown, so the message is a backstop, for example when a page was open as someone else archived the project. |
| Which route handlers flash `user_msg()`? | Only those on routes that change a project. Handlers on view and export routes keep their own message. |
| The names `CLOSE_REGISTRATION`, `EDIT_REGISTRATION_URLS` and `CANCEL_TASK` | Agreed. |

## Every current use, and what happens to it

| Use | Sites | Today | Change |
|---|---|---|---|
| Publish, reopen, publish all | `registration_page_service.py:925, 972, 1054` | `PUBLISH_REGISTRATION` overridden, then refused by `_refuse_if_archived` | Ask `PUBLISH_REGISTRATION` plainly. It is withheld, so the ordinary refusal applies. |
| Unpublish, unpublish all | `registration_page_service.py:941, 1054` | `PUBLISH_REGISTRATION` overridden, allowed | Ask `PUBLISH_REGISTRATION` plainly. Now refused while archived. |
| Close, close all | `registration_page_service.py:957, 1054` | `PUBLISH_REGISTRATION` overridden, allowed | Ask the new `CLOSE_REGISTRATION`, which is not withheld. |
| Change page URLs | `registration_page_service.py:690` | `EDIT_REGISTRATION` overridden | Ask the new `EDIT_REGISTRATION_URLS`, which is not withheld. |
| Cancel a task | `sortition.py:842`; routes `gsheet_selection.py:247, 414, 575`, `db_selection.py:227` | `RUN_SELECTION` overridden | Ask the new `CANCEL_TASK`, which is not withheld. |
| Tab clean-up progress modal | `gsheet_selection.py:362` | `RUN_SELECTION` overridden on a GET | Drop the decorator. See step 3. |
| Telling "withheld by archiving" from "never held" | `permissions.py:121`, `decorators.py:124` | Calls `has_project_permission(..., even_if_archived=True)` | A private helper. See step 5. |

## The permissions after the change

Three new members of `ProjectPermission`:

| Permission | Covers | Withheld while archived |
|---|---|:-:|
| `CLOSE_REGISTRATION` | close one registration page, or all of them | no |
| `EDIT_REGISTRATION_URLS` | change a registration page's URL and short URL | no |
| `CANCEL_TASK` | cancel a pending or running task | no |

Three existing ones narrow:

| Permission | Covers after the change | Withheld while archived |
|---|---|:-:|
| `PUBLISH_REGISTRATION` | publish, unpublish and reopen pages, one or all | yes |
| `EDIT_REGISTRATION` | as now, without the page URLs | yes |
| `RUN_SELECTION` | as now, without cancelling | yes |

And one leaves the withheld set:

| Permission | Change |
|---|---|
| `EDIT_RESPONDENTS` | No longer in `WITHHELD_WHILE_ARCHIVED`. |

Who holds the new ones: project managers and admins, and nobody else. Both are
granted `frozenset(ProjectPermission)`, so they pick up new members without an
edit to the grant tables. The test tables and the docs table still need a row
each. Permissions are not stored, so there is no migration.

The rule in words changes from "an archived project can't be changed" to: an
archived project is frozen, except for what a data subject can ask for
(erasure and rectification), taking things down (closing a page, cancelling a
task), freeing an address, the team, and unarchiving.

## Steps

Each step is one commit and leaves the tests passing.

### 1. `InsufficientPermissions` gets a user message separate from its log message (done)

Today `InsufficientPermissions` is a `CuratedMessage`, so `user_msg()` returns
`str(e)`: "Insufficient permissions". Its `action` and `required_role`
arguments are never passed (the subject of a future work note, which this
step answers and removes).
Most routes ignore the exception's message and flash a string of their own, so
a `ProjectArchived` raised by a service is shown as "You don't have permission
to modify this project".

Change:

- `InsufficientPermissions(permission=None)` takes the refused
  `ProjectPermission` or `GlobalPermission` and keeps it as `.permission`.
  `action` and `required_role` go.
- `str(e)` is for the logs: English, untranslated, naming the permission, for
  example `Insufficient permissions: publish-registration`.
- `curated_msg()` is overridden to return the message for the user:
  "You don't have permission to do this." It never names the permission.
- `ProjectArchived` overrides `curated_msg()` with its existing message, and
  its `str()` says `Project archived, withheld: publish-registration`.
- `check_project_permission` and `check_global_permission` pass the permission.
- Route handlers that catch `InsufficientPermissions` from a service that asks
  a withheld permission flash `e.user_msg()` instead of their own string.

Scope of the last point: there are about 100 such handlers in
`entrypoints/`, with about 20 different hand-written messages. This step
converts the handlers on routes that change a project (the ones a withheld
permission can reach). Handlers on view and export routes keep their own
message.

As implemented, "routes that change a project" includes the team, archive,
unarchive and cancel routes, although no withheld permission reaches them, so
that every route that changes a project answers a refusal the same way. Two
places that showed `str(e)` now show `user_msg()` instead, because `str(e)`
names the permission: the dev tools' service runner (`dev.py`) and
`add_categories_from_columns` in `targets.py`.

The converted routes lose their specific wording ("You don't have permission
to edit the schema") for the one generic sentence. That is accepted: a user
rarely sees a refusal, because a control for something they may not do is
normally not on the page. The message is a backstop, for example for someone
who had a page open when another user archived the project. Hand-written
messages that no handler uses any more leave the catalogues.

### 2. Split closing from publishing (done)

- Add `CLOSE_REGISTRATION`.
- `close_registration_page` and `close_all_registration_pages` ask it.
- `publish_`, `unpublish_`, `reopen_registration_page` and the publish-all and
  unpublish-all bulk calls ask `PUBLISH_REGISTRATION`, with no override.
  `_bulk_status_change` takes the permission as an argument in place of
  `refuse_while_archived`.
- Delete `_refuse_if_archived`, `CannotPublishWhileArchived` and its handler at
  `backoffice_registration.py:606`. A refused publish now raises
  `ProjectArchived`, which step 1 makes the route show.
- Templates: the Close control asks `CLOSE_REGISTRATION`; Publish, Unpublish
  and Reopen ask `PUBLISH_REGISTRATION`. Check each control in
  `assembly_registration.html` and `assembly_registration_list.html`, as some
  are gated on `assembly.is_active()` today.
- Correct the comment in `close_registration_page`. Archiving closes pages
  while the project is still active, so it never needed an exemption.

As implemented:

- The save route answers `ProjectArchived` in the place where it answered
  `CannotPublishWhileArchived`: the message, and back to the step the post came
  from, not to the dashboard.
- The preview step's Publish, Unpublish, Re-open and Close controls were not
  gated on a permission at all, so a read-only member was shown them. Each now
  asks its permission. The pages list's row menu offers Close only with
  `CLOSE_REGISTRATION` (`registration_page_rows` takes `project_perms`).
- The sentence "This project is archived. Unarchive it to publish or reopen its
  registration pages." stays in the two templates that explain why a page is
  shut. Only the exception that repeated it is gone.

Behaviour change: unpublishing is refused on an archived project. Nothing is
published on one in normal use, so nobody should notice.

### 3. Split cancelling from running (done)

- Add `CANCEL_TASK`.
- `cancel_task` in `sortition.py` and the five cancel routes ask it.
- `manage_tabs_progress` (`gsheet_selection.py:362`) loses its
  `RUN_SELECTION` decorator. It is a GET that only reports progress. Its three
  siblings (`selection_progress_modal`, `replacement_progress_modal`,
  `db_selection_progress_modal`) have no such decorator and rely on
  `get_assembly_with_permissions`, which this route also calls.
- Templates: the Cancel button in each progress modal asks `CANCEL_TASK`.

Behaviour change: on an active project, someone who can view the project but
not run a selection can now poll the tab clean-up progress, as they already can
for the other three modals. `get_assembly_with_permissions` and
`get_assembly_gsheet` both ask `VIEW_PROJECT`, so someone with no role on the
project is still refused.

As implemented, the Cancel buttons were not gated on a permission before, and
the three Google Sheets progress routes did not pass `project_perms`; they do
now. "Delete These Tabs" in the tab clean-up modal asks `RUN_SELECTION`, so a
read-only member watching the progress is not offered it.

Why cancelling must work on an archived project: archiving waits only for
writing tasks, so a reading task (loading a sheet, listing tabs) can still be
running afterwards.

### 4. Split the page URLs from the rest of registration editing (done)

- Add `EDIT_REGISTRATION_URLS`.
- `update_registration_page` asks it, through `_load_manageable_page`, which
  loses its `even_if_archived` argument.
- The domain rule stays as it is: `RegistrationPage.update_slugs()` lets a
  published or closed page change its address only while the project is
  archived. That is a rule about state, not about who is asking.
- The route already limits an archived project's editor to the URLs
  (`urls_only`, `backoffice_registration.py:340`). Have it ask
  `EDIT_REGISTRATION_URLS in project_perms` for the Edit URLs control.

### 5. Remove `even_if_archived` (done)

No caller passes it after steps 2 to 4.

- Remove the argument from `project_permissions_for`, `has_project_permission`,
  `check_project_permission`, `require_project_permission_for` and both
  `require_project_permission` decorators.
- Add a private `_granted_by_roles(user, assembly)` in
  `service_layer/permissions.py`: the grants before anything is withheld.
  `project_permissions_for` is that minus `WITHHELD_WHILE_ARCHIVED` when the
  project is archived.
- Add `withheld_by_archiving(user, assembly, permission) -> bool` for the two
  places that choose between `ProjectArchived` and the plain refusal
  (`check_project_permission` and the route decorator).

### 6. Editing respondents on an archived project (done)

- Remove `EDIT_RESPONDENTS` from `WITHHELD_WHILE_ARCHIVED`.
- The three template gates on `EDIT_RESPONDENTS` in
  `assembly_view_respondent.html` were checked. Lines 20 and 314 are the two
  Edit buttons. Line 128 passes the status moves on offer, which the route
  builds with `status_transitions_open_to(project_perms, ...)`; that comes back
  empty on an archived project, because `RUN_SELECTION` and
  `RECORD_CONFIRMATIONS` stay withheld. A test asserts the page offers no status
  move, and another that one posted anyway is refused as archived.
- The edit's required change note is written by `apply_edit`, not through
  `COMMENT_ON_RESPONDENTS`, so it works with comments withheld.
- The edit records `RespondentsChanged`, so the automatic Google Sheets export
  runs. That is intended.
- Reword the archived banner to say respondents can still be corrected.

### 7. Documentation and catalogues (done)

- `docs/roles-and-permissions.md`: three new rows, three reworded rows, and
  the "An archived project can't be changed" section rewritten around the rule
  in words above, with no mention of `even_if_archived`.
- The comment above `WITHHELD_WHILE_ARCHIVED`.
- `CLAUDE.md`: no change needed; it points at the roles doc.
- The service docs badges in `templates/backoffice/service_docs/_registration.html`
  for close and for the URL update.
- `docs/personal-data.md`: say that rectification, like erasure, works on an
  archived project.
- Run the `translate-catalogues` skill. New or changed strings: the generic
  refusal, the banner. Removed: the `CannotPublishWhileArchived` message, and
  the hand-written refusals that step 1 replaces.

As implemented:

- `CLAUDE.md` needed no change.
- The Hungarian catalogue lost the 20 or so hand-written refusals that step 1
  replaced. The one sentence that replaces them, "You don't have permission to
  do this.", is translated ("Nincs jogosultságod ehhez a művelethez."), modelled
  on the wording of the ones it replaces; a Hungarian speaker should confirm
  it. The reworded banner sentence has no Hungarian yet, as its previous wording
  had none either.
- `docs/agent/1425-archiving-ux/plan.md` still names `CannotPublishWhileArchived`.
  It records what was built then, so it is left as it is.

## Tests

Unit:

- `tests/unit/domain/test_permissions.py`: a row for each new permission in
  the role by permission table.
- `tests/unit/test_permissions.py::TestAnArchivedProject`: `STILL_HELD` gains
  `CLOSE_REGISTRATION`, `EDIT_REGISTRATION_URLS`, `CANCEL_TASK` and
  `EDIT_RESPONDENTS`. The two `even_if_archived` tests go; tests for
  `withheld_by_archiving` replace them. A confirmation caller keeps
  `EDIT_RESPONDENTS` on an archived project and nothing else that changes it.
- `tests/unit/test_archived_project.py`: closing allowed; publishing,
  reopening, unpublishing and the two bulk calls refused with
  `ProjectArchived`; URLs editable; cancelling allowed; editing a respondent
  allowed and recording `RespondentsChanged`; commenting and status moves
  still refused.
- Exceptions: `user_msg()` and `str()` of `InsufficientPermissions` and
  `ProjectArchived`, and that `user_msg()` never contains a permission name.

Component and integration:

- `test_archive_project.py`: a publish posted to an archived project is
  answered with the archived message, not the generic one. The respondent page
  offers Edit, and saving an edit works. The tab progress modal answers a
  read-only member.
- One test per converted route family that a refusal flashes `user_msg()`.

BDD:

- `edit-respondent.feature`: the archived scenario flips. A project manager is
  offered both "Edit" and "Delete personal data", and still no selection
  settings. Add a step that makes an edit and sees it saved.
- Run `just build-all` first, then the BDD suite on its own.

## Deploy

No migration and no schema change. Safe for a normal rolling deploy.

## Not in this work

- Slug reuse across archived projects, and the clash check on unarchiving
  (the second sc-1455 PR).
- Unverified, worth a look separately: starting a writing task checks
  `RUN_SELECTION` before it takes the assembly lock, so an archive that commits
  between the two might let a task start on an archived project.
