# Project type rules as withheld permissions

Follow-up to [the archive permissions plan](../../1455-archive-permissions/plan.md),
applied to the project types of sc-1456.

Status: parked, not merged. Project types (live, template, demo or training)
were built and then set aside, so nothing this plan names about them is on
main: no `ProjectType`, no `WITHHELD_BY_PROJECT_TYPE`, no `ProjectIsTemplate`.
The code is kept at the tag `parked/1456-project-types`. The steps below are
marked done as they were on that branch. What did reach main is the general
rule this plan arrived at:
[A rule about a project's state](../../../roles-and-permissions.md#a-rule-about-a-projects-state).

## The problem

A template never holds respondents. The project types branch enforces that with
`refuse_if_template(assembly)`, called by hand after the permission check in
eight services, and through `refuse_to_go_live_unconfirmed` in the three that
put a registration page live. It is the pattern the archive work removed: a
permission is granted, then a second check beside it refuses anyway.

The costs are the same as before:

- A new service that brings in respondents has to remember the second call.
- Pages are built from `project_perms`, which knows nothing of the rule. So a
  template's pages offer Import, Add respondent and Run selection, and the
  refusal only arrives after the click. The Publish button is hidden by a
  hand-written `project_type.value == "template"` test in the template.

## The aim

- A template withholds permissions, as an archived project does. One set says
  what a template refuses, and every check and every page follows it.
- `refuse_if_template`, `TemplateTakesNoRespondents` and
  `service_layer/project_type_rules.py` go.
- No change to the signature of any permission function.
- A refusal says it is because the project is a template.

## What does not become a permission

**The demo confirmation.** A demo or training project's page goes live once the
person publishing ticks "will not collect real personal data". That depends on
an argument of the request, not on the user and the project, so no withheld set
can express it: withholding `PUBLISH_REGISTRATION` from a demo would hide
Publish altogether. It is a precondition of going live, like the readiness check
(`_source_ready_to_go_live`) that already sits beside it, and it stays one. See
step 4.

**Test submissions on a template's test page.** The submission is public: there
is no user, so no permission is asked. `submit_registration` keeps its
`assembly.takes_respondents()` check, and `Assembly.takes_respondents()` stays.

**Cloning and changing type.** `cloned_project_type`,
`_refuse_respondents_unless_demo` and `Assembly.change_type()` check the options
of one request against the rules. They are validation and stay as they are,
apart from the addition in step 3.

There is no withheld set for demo projects: nothing is refused outright on one.
The mechanism in step 2 takes one when a rule needs it.

## The withheld set

```python
WITHHELD_FROM_TEMPLATE: frozenset[ProjectPermission] = frozenset({
    P.ADD_RESPONDENTS,
    P.RUN_SELECTION,
    P.PUBLISH_REGISTRATION,
})
```

Every `refuse_if_template` call follows a check of exactly one of these:

| Service | Permission asked |
|---|---|
| `respondent_service.create_respondent` | `ADD_RESPONDENTS` |
| `respondent_service._assembly_to_import_into` | `ADD_RESPONDENTS` |
| `sortition.start_gsheet_load_task`, `start_gsheet_select_task`, `start_gsheet_replace_load_task`, `start_gsheet_replace_task`, `start_db_select_task`, `start_db_replace_task` | `RUN_SELECTION` |
| `registration_page_service.publish_registration_page`, `reopen_registration_page`, `publish_all_registration_pages` | `PUBLISH_REGISTRATION` |

Each of the three permissions also covers actions that `refuse_if_template`
does not reach today. Withholding the permission withholds those too:

| Permission | Also covers | On a template |
|---|---|---|
| `ADD_RESPONDENTS` | the upload route's own decorator | same action, no change |
| `RUN_SELECTION` | reset to pool; status moves into or out of the pool; the replacement plan | nothing to act on: a template has no respondents |
| `RUN_SELECTION` | listing and deleting old tabs in the Google Sheet | newly refused, and accepted: templates are not expected to use a Google Sheet, though nothing stops one doing so |
| `RUN_SELECTION` | **the selection settings dialog** (`update_selection_settings`, `db_settings_dialog`, `save_db_settings`) | **must stay allowed**, see step 1 |
| `PUBLISH_REGISTRATION` | unpublish, unpublish all | newly refused, see step 3 |

## Steps

### 1. Split `EDIT_SELECTION_SETTINGS` from `RUN_SELECTION` (done)

A template's selection settings are copied into every project cloned from it
(`assembly_clone_service`), so setting them up on the template is part of what
a template is for. Today they are edited under `RUN_SELECTION`. By the rule of
the archive plan, an action that stays allowed gets a permission of its own:
nothing overrides a withheld set.

- Add `ProjectPermission.EDIT_SELECTION_SETTINGS = "edit-selection-settings"`.
  Managers and admins hold every project permission, so it reaches the same
  people as before. No migration: permissions are not stored.
- Ask it in `assembly_service.update_selection_settings`, on the
  `db_settings_dialog` and `save_db_settings` routes, and for
  `selection_settings_open` in `blueprints/selection.py`. Gate the settings
  button in the Selection tab templates on it.
- Add it to `WITHHELD_WHILE_ARCHIVED`, so an archived project behaves as now.
- Tests: the grant table rows; settings refused on an archived project as
  before; a read-only member is not offered the dialog.

### 2. Withhold permissions by project type (done)

In `domain/permissions.py`, beside `WITHHELD_WHILE_ARCHIVED`:

```python
WITHHELD_BY_PROJECT_TYPE: Mapping[ProjectType, frozenset[ProjectPermission]] = {
    ProjectType.LIVE: frozenset(),
    ProjectType.TEMPLATE: WITHHELD_FROM_TEMPLATE,
    ProjectType.DUMMY: frozenset(),
}
```

Every type has a row, so a new type cannot be added without deciding what it
withholds (a unit test asserts the keys are all of `ProjectType`).

In `service_layer/permissions.py`:

- `project_permissions_for` subtracts the type's set as well as the archived
  set.
- `withheld_by_archiving` is joined by `withheld_by_project_type(user, assembly,
  permission)`, with the same meaning: the roles grant it and the type takes it
  away.
- `check_project_permission` raises, in this order: `ProjectArchived` when
  archiving withholds the permission, else `ProjectIsTemplate` when the type
  does, else `InsufficientPermissions`. Archived comes first because
  unarchiving is the first thing the user would have to do.
- The route decorator in `entrypoints/decorators.py` follows the same order.

In `service_layer/exceptions.py`:

```python
class ProjectIsTemplate(InsufficientPermissions):
    _log_message = "Project is a template, permission withheld"

    def curated_msg(self) -> str:
        return _(
            "This project is a template, and templates never hold respondents. Clone it into a live project "
            "to import respondents, run selections or publish its registration pages."
        )
```

The msgid is the one `TemplateTakesNoRespondents` uses now, so its Hungarian
proposal carries over. `TemplateTakesNoRespondents` is deleted.

Then delete the `refuse_if_template` calls in `respondent_service` and
`sortition`.

What changes for the routes: `TemplateTakesNoRespondents` is an
`InvalidSelection`, so the selection routes catch it as one. A
`ProjectIsTemplate` arrives at their `except InsufficientPermissions` handlers
instead, which show `user_msg()` since the archive work. The message the user
reads is the same sentence. To check during implementation: each route that can
raise it has such a handler and it flashes `user_msg()` (the archive plan's
step 1 converted the project-changing routes; the selection and respondent
routes were among them).

Tests: `tests/unit/test_project_types.py` asserts `ProjectIsTemplate` in place
of `TemplateTakesNoRespondents` and loses the "is an InvalidSelection" test;
`tests/unit/test_permissions.py` gains the template rows (withheld, still held,
archived wins when both apply); `tests/unit/test_exception_user_msg.py` moves
the class to the list of exceptions with their own user message; a component
test that a template's pages do not offer Import, Add respondent or Run
selection, and that a posted attempt is refused with the template sentence.

As implemented:

- `withheld_refusal(user, assembly, permission)` returns the refusal to raise
  (`ProjectArchived`, `ProjectIsTemplate` or none), so the service check and
  the route decorator share the order and neither repeats it.
- The Selection tab's Run, Test, Reset and Select replacements buttons were
  not gated on any permission, so a template (and an archived project, and a
  read-only member) was still offered them. They now ask `RUN_SELECTION`.
- `refuse_to_go_live_unconfirmed` no longer checks for a template: the
  permission check before it does.

### 3. A project with a published page does not become a template (done)

With `PUBLISH_REGISTRATION` withheld, a template's page cannot be unpublished.
That only matters if a template can have a published page, and today it can: a
live project with a published page and no respondents may be changed into a
template (`Assembly.change_type` only looks at respondents). The page would
then be live, taking registrations that are refused, with Close as the only way
out.

- `Assembly.change_type` takes `has_published_pages` beside `has_respondents`
  and refuses the change to a template with "Close or unpublish this project's
  registration pages before making it a template."
  `assembly_service.change_project_type` supplies it. The change is refused,
  not carried out by closing the pages on the admin's behalf.
- A closed page is left alone: Re-open is withheld, and a clone resets it.
- To check during implementation: that cloning with `as_template` never copies
  a page as published.
- The template branch of `_step_preview.html` keeps its explanatory note but
  its condition becomes "the type withholds publishing", in line with the
  archived note above it.

Tests: unit tests for the new refusal in `change_type` and through the service;
the CLI `set-type` shows the message.

As implemented:

- Checked: a clone never copies a page's status. `_clone_registration` builds
  each page without one, so it starts in TEST.
- The template note in `_step_preview.html` keeps its condition on the
  project's type. The archived note above it tests `assembly.is_active()` the
  same way, so the two already match.

### 4. The demo confirmation, as a precondition of going live (done)

- `project_type_rules.py` is deleted. The one rule left moves into
  `registration_page_service` beside the readiness check, as a private function
  named for what it requires, not for what it refuses, e.g.
  `_demo_confirmed(assembly, confirmed_demo)` raising
  `DemoPublishNeedsConfirmation`.
- `_load_manageable_page` already loads the assembly to check the permission.
  It returns it too, so publish and reopen do not fetch it again. The interim
  helper `_refuse_to_go_live_unconfirmed` and the `going_live` flag on
  `_bulk_status_change` (both from the merge) go: `publish_all` does the
  confirmation check itself, before calling the bulk change.

  This puts the demo check before the permission check in `publish_all` unless
  the bulk change hands back the assembly. Decide in implementation; the
  permission should be asked first.
- The save route's handler becomes `except (ProjectArchived, ProjectIsTemplate,
  DemoPublishNeedsConfirmation)`, or simply `InsufficientPermissions` plus the
  demo exception if nothing else there distinguishes them.

Tests: the existing demo publish tests in `test_project_types.py` keep passing
unchanged.

As implemented:

- The check is `_require_demo_confirmation(assembly, confirmed_demo)` in
  `registration_page_service`.
- `_load_manageable_page` keeps its return value: it has sixteen callers and
  two want the assembly. Publish and reopen fetch it from the unit of work,
  which already holds it.
- `_bulk_status_change` takes an optional `precondition`, asked of the
  assembly after the permission. `publish_all` passes the demo confirmation,
  so the permission is still asked first.
- The save route keeps naming the three refusals it sends back to the editor
  step.

### 5. Documents and catalogues (done)

- `docs/roles-and-permissions.md`: the permissions table gains
  `EDIT_SELECTION_SETTINGS`; the Project types section says a template withholds
  three permissions and points at `WITHHELD_BY_PROJECT_TYPE` in place of
  `project_type_rules.py`; "Nothing overrides the withheld set" covers both
  sets.
- `AGENTS.md` (`CLAUDE.md` is a symlink to it): the "Ask a permission, not a
  role" business rule gains a sentence, below.
- `just translate-regen`, `just translate-check`. One new msgid (step 3).

#### Say how to add a rule about a project's state

The code alone has not been enough. `WITHHELD_WHILE_ARCHIVED` was in the
codebase, and documented, when `even_if_archived` was written, and both were
there when `refuse_if_template` was. Each time the next rule was added by
someone (or some agent) who was looking at the service they were changing and
not at the permission tables. So the pattern is written down where that person
will read it.

A new section in `docs/roles-and-permissions.md`, "A rule about a project's
state", after "Adding a permission or a role". It gives the questions in the
order to ask them:

1. **Does the rule depend only on the user and the project** (its status, its
   type)? Then it is a withheld permission. Add the permission to the set for
   that state. Do not add a check beside the permission check, and do not add
   an argument that overrides one.
2. **Does the permission cover an action that must stay allowed?** Split the
   permission, so the allowed action has one of its own. Check the split with
   the table of everything the permission covers, as this plan and the archive
   plan do.
3. **Does it need its own message?** Give it a subclass of
   `InsufficientPermissions` with a `curated_msg()`, raised by
   `check_project_permission`, as `ProjectArchived` and `ProjectIsTemplate`
   are.
4. **Does the rule depend on something in the request** (a tickbox, the options
   chosen, the state of a page)? Then it is validation, not permission. It
   lives with the action's other preconditions and raises its own exception.
   The demo confirmation and the clone options are the examples.
5. **Is there no user** (a public submission)? No permission is asked. Ask the
   domain object, as `Assembly.takes_respondents()` does.

The section names the two smells to stop at: a function called `refuse_if_…`
that takes an assembly and is called straight after a permission check, and an
argument on a permission function that names a project state.

One sentence in `AGENTS.md`, on the "Ask a permission, not a role" line: a rule
about a project's state (archived, its type) is a withheld permission, never a
second check after the permission check, with a link to the new section. Agents
read that file at the start of every session, which is where the last two
rules were missed.

No `just check` rule is proposed. The smells are a naming habit and a call
order, which a checker would match by guesswork; the two documents and two
worked examples in the code are the proportionate fix. If a third rule arrives
the wrong way, that is the time for a checker.

As implemented: the new sentence of step 3 has a Hungarian proposal, marked
fuzzy like the branch's other proposals, for a Hungarian speaker to confirm.

## Deploy

No schema change and no migration. A normal rolling deploy.

## Out of scope

- A withheld set for demo projects. None is needed yet.
- The start-task and archive race noted in the archive plan.

## Decided in review

1. The selection settings get a permission of their own,
   `EDIT_SELECTION_SETTINGS` (step 1), not a place under
   `EDIT_PROJECT_DETAILS`.
2. A project with a published page is refused the change to a template
   (step 3). The pages are not closed for the admin.
3. Old tabs in a template's Google Sheet cannot be listed or deleted from the
   template. Templates are not expected to use a Google Sheet, and are not
   stopped from doing so.
4. `docs/roles-and-permissions.md` and `AGENTS.md` say how to add a rule about
   a project's state (step 5).
