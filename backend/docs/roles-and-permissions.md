# Roles and permissions

Who can do what, and how to ask.

A **permission** is one thing a person may do: edit the targets, record a
confirmation, manage invites. A **role** is a named bundle of permissions. Code
asks a permission, never a role; the tables in `domain/permissions.py` say
which roles grant which permissions, and are the only place that does.

## The three global roles

| Role | Create projects | Sees | Invites and user management | Site admin UI |
|---|---|---|---|---|
| `admin` | yes — and becomes project manager of what they create | every project | yes | yes |
| `organiser` | yes — and becomes project manager of what they create | only projects they hold a role on | no | no |
| `user` | no | only projects they hold a role on | no | no |

"Sees" is what a user may open. What the Your projects home page *lists* is
narrower and the same for everyone: the projects they hold a role on. An
admin finds every other project in the Projects tab of Site Admin
(`/admin/projects`, which asks `SEE_ALL_PROJECTS`), the first tab and the one
Site Admin opens on.

**No non-admin role sees every project.** Creating a project is not the same
permission as reading everyone else's; an organiser has the first and not the
second. This is what distinguishes `organiser` from the `global-organiser` it
replaced, which was "admin without user management" and could read the whole
system.

## The project roles

Held per project, in `user_assembly_roles`. The code values below are what the
database stores; the interface shows the labels in
[language.md](language.md#roles), so `assembly-manager` appears on the page as
"Project Manager":

- **assembly-manager** — every project permission, including managing the team
- **confirmation-caller** — view the project and its respondents, edit
  respondents, record confirmations, comment on respondents
- **read-only** — "Read Only (all data)": view the project and its respondents,
  change nothing
- **read-only-no-personal-data** — "Read Only (no personal data)": view the
  project and counts of its respondents, never a respondent

## The permissions

Two enums in `domain/permissions.py`. Their values are kebab-case strings, so
they could be stored later.

### `ProjectPermission` — held on one project

Read-only (no personal data) holds the first two rows and nothing else.

| Permission | Covers | Manager | Caller | Read-only |
|---|---|:-:|:-:|:-:|
| `VIEW_PROJECT` | the project itself: details, settings, targets, registration set-up, team | ✓ | ✓ | ✓ |
| `VIEW_RESPONDENT_STATISTICS` | counts of respondents — never one respondent | ✓ | ✓ | ✓ |
| `VIEW_RESPONDENTS` | anything about an individual respondent | ✓ | ✓ | ✓ |
| `EDIT_PROJECT_DETAILS` | title, question, dates, data sources, Google Sheets and CSV config | ✓ | | |
| `ARCHIVE_PROJECT` | archive and unarchive | ✓ | | |
| `MANAGE_TEAM` | add, change the role of, and remove team members | ✓ | | |
| `EDIT_TARGETS` | targets, target data sources, derived fields, target checks | ✓ | | |
| `EXPORT_TARGETS` | export the targets | ✓ | | |
| `EDIT_RESPONDENT_FIELDS` | the respondent field schema | ✓ | | |
| `EDIT_RESPONDENTS` | edit a respondent | ✓ | ✓ | |
| `ADD_RESPONDENTS` | add or import respondents | ✓ | | |
| `DELETE_RESPONDENTS` | delete respondents, including by importing with "replace existing" | ✓ | | |
| `EXPORT_RESPONDENTS` | export respondents; download the selected and remaining | ✓ | | |
| `COMMENT_ON_RESPONDENTS` | comment on a respondent | ✓ | ✓ | |
| `RECORD_CONFIRMATIONS` | move a respondent among selected, confirmed and withdrawn | ✓ | ✓ | |
| `RUN_SELECTION` | run, replace and reset selections; moves into or out of the pool | ✓ | | |
| `EDIT_SELECTION_SETTINGS` | the selection settings | ✓ | | |
| `CANCEL_TASK` | cancel a pending or running task | ✓ | | |
| `EXPORT_REPORTS` | export the dashboard; download a selection report | ✓ | | |
| `EDIT_REGISTRATION` | registration pages, images, documents, email templates, auto-reply | ✓ | | |
| `EDIT_REGISTRATION_URLS` | a registration page's URL and short URL | ✓ | | |
| `PUBLISH_REGISTRATION` | publish, unpublish and reopen registration pages | ✓ | | |
| `CLOSE_REGISTRATION` | close registration pages | ✓ | | |

### `GlobalPermission` — held everywhere

| Permission | Covers | Admin | Organiser | User |
|---|---|:-:|:-:|:-:|
| `CREATE_PROJECT` | create or clone a project | ✓ | ✓ | |
| `SEE_ALL_PROJECTS` | list every project | ✓ | | |
| `CHANGE_PROJECT_TYPE` | change a project's type (live, template, demo or training) after it is created | ✓ | | |
| `MANAGE_USERS` | the users pages of Site Admin, and the user services | ✓ | | |
| `MANAGE_INVITES` | invites, in Site Admin and the CLI | ✓ | | |
| `VIEW_SIGNUP_SURVEYS` | read signup survey answers | ✓ | | |
| `USE_DEV_TOOLS` | the dev pages | ✓ | | |

An admin also holds **every project permission on every project**, whether or
not they have a role there. That is data in `GLOBAL_ROLE_GRANTS`
(`project_permissions_everywhere`), not a special case in the checks.

### Three tiers of reading

Read Only (no personal data) holds `VIEW_PROJECT` and
`VIEW_RESPONDENT_STATISTICS` but not `VIEW_RESPONDENTS`, so asking the wrong one
shows someone a respondent they may not see:

- **anything that returns an individual respondent asks `VIEW_RESPONDENTS`**;
- **anything that returns counts asks `VIEW_RESPONDENT_STATISTICS`** — a page
  that shows both project data and counts asks `VIEW_PROJECT` for the page and
  computes the counts only if the statistics permission is held;
- a page that shows respondents among other things — the selection modal's
  list of who was selected, the Respondents tab — leaves them out without
  `VIEW_RESPONDENTS`;
- whoever holds `VIEW_RESPONDENTS` also holds `VIEW_RESPONDENT_STATISTICS`, and
  a test says so.

## Ask a permission, not a role

```python
from opendlp.domain.permissions import GlobalPermission, ProjectPermission
from opendlp.service_layer.permissions import has_global_permission, has_project_permission

has_project_permission(user, assembly, ProjectPermission.EDIT_TARGETS)
has_global_permission(user, GlobalPermission.CREATE_PROJECT)
```

`project_permissions_for(user, assembly)` and `global_permissions_for(user)`
return the whole set. Nothing outside `domain/permissions.py` and
`service_layer/permissions.py` compares `user.global_role` or an
`AssemblyRole`: `just check` fails on a comparison anywhere else, unless the
function is listed in `ROLE_COMPARISONS_ALLOWED` in
`scripts/check_architecture.py` with the reason it treats the role as data — a
filter, a count, the last-manager rule.

**In services**, refuse with one of:

```python
# check, then do
@require_project_permission(ProjectPermission.EDIT_TARGETS)
def create_target_category(uow, user_id, assembly_id, ...): ...

# when the service needs the loaded objects, or picks the permission at run time
user, assembly = require_project_permission_for(uow, user_id, assembly_id, ProjectPermission.EDIT_TARGETS)
check_project_permission(user, assembly, permission)
check_global_permission(user, GlobalPermission.MANAGE_USERS)
```

The decorator reads `uow`, `user_id` and `assembly_id` by name, so a keyword
call is checked as surely as a positional one, and it raises `TypeError` when
it decorates a function without them. `user_id` must be the user **acting**:
some services take the user being acted on in that parameter, and must not
wear the decorator (see
[future_work/service_actor_argument.md](agent/future_work/service_actor_argument.md)).

A refusal raises `InsufficientPermissions`, whose `user_msg()` is generic; the
refused permission, user and project go to the log, not to the person refused.

**In routes**, use `require_project_permission(ProjectPermission.X)` or
`require_global_permission(GlobalPermission.X)` from `entrypoints/decorators.py`.
The service check stays as well — the CLI and the dev blueprint reach services
directly, without passing a route.

**In templates**, ask membership. A project page's route passes
`project_perms = project_permissions_for(current_user, assembly)`; `perms`, the
global set, is injected into every context by `inject_permissions`:

```jinja
{% if ProjectPermission.EDIT_TARGETS in project_perms %}...{% endif %}
{% if GlobalPermission.CREATE_PROJECT in perms %}...{% endif %}
```

`ProjectPermission` and `GlobalPermission` are Jinja globals, so imported
macros can use them too. Anonymous visitors get empty sets, so a template never
has to guard on `current_user.is_authenticated` first; and `project_perms` is
empty unless the route passes it, so a page that forgets shows no controls
rather than every control.

**The tests are the specification.** `tests/unit/domain/test_permissions.py`
writes out every role × permission grant as a table, and fails when a
permission is added without a row. `tests/unit/test_permissions.py` crosses
every global role with every project role through the resolver.

## Adding a permission or a role

- **A permission**: add the member, then decide its grants in the tables in
  `domain/permissions.py` and in the test tables. The test that an assembly
  manager and an admin hold every project permission is where giving a manager
  less gets decided, visibly. Then ask it where the action happens.
- **A role**: add the `AssemblyRole` member, its entry in
  `PROJECT_ROLE_GRANTS`, and its label. A new enum value is not a schema change
  but has the same deploy constraint as one: the release that writes it must
  come after the release that can read it.

## A rule about a project's state

A project's state is its status (archived or not) and its type. When a state
should stop something, ask these in order:

1. **Does the rule depend only on the user and the project?** Then it is a
   withheld permission. Add the permission to the set for that state
   (`WITHHELD_WHILE_ARCHIVED`, or the type's row of `WITHHELD_BY_PROJECT_TYPE`,
   in `domain/permissions.py`). The check that already asks the permission then
   refuses, and every page built from `project_perms` stops offering the
   action. Do not add a second check beside the permission check, and do not
   add an argument that lets a call past one.
2. **Does the permission cover an action that must stay allowed?** Split it, so
   the allowed action has a permission of its own. List everything the
   permission covers before deciding: that is how the selection settings were
   found under `RUN_SELECTION` when templates came to withhold it.
3. **Should the refusal say why?** Give it a subclass of
   `InsufficientPermissions` with its own `curated_msg()`, returned by
   `withheld_refusal()`, as `ProjectArchived` and `ProjectIsTemplate` are.
4. **Does the rule depend on something in the request** - a tickbox, the
   options chosen, the state of a page? Then it is validation, not permission.
   It lives with the action's other preconditions and raises its own exception.
   The demo confirmation before a page goes live
   (`_require_demo_confirmation`) and the clone options are the examples.
5. **Is there no user**, as on a public registration page? No permission is
   asked. Ask the domain object, as `Assembly.takes_respondents()` does for a
   test submission to a template's page.

Two things to stop at when writing or reviewing: a function named
`refuse_if_…` that takes an assembly and is called straight after a permission
check, and an argument on a permission function that names a project state.
Both have been written here before and taken out again; see
[the plans](agent/1455-refactor-permissions/).

## Project types

Every project has a type, chosen when it is created (Live is preselected) and changed afterwards
only by admins (`CHANGE_PROJECT_TYPE`), on the Project details page or with
`opendlp projects set-type`:

| Type | For | What it allows |
|---|---|---|
| Live | a real project, with real personal data | everything; its respondents are never cloned |
| Template | a starting point for live projects | no respondents by any route: no imports, no adding them, no selections, no published registration page, no test submissions. Its selection settings stay editable, as a clone takes them. Clones into a live project |
| Demo or training (`dummy`) | demos, trainings and trying things out | made-up respondents, which may be cloned into another demo. Every page warns not to use real personal data, and putting a registration page live asks to confirm it collects none |

- A live project never becomes a demo or training project on the page, since a demo's respondents
  may be cloned. The command line allows it with `--confirm-no-real-personal-data`, for demos
  made before there were types.
- A project with respondents never becomes a template, and neither does one with a published
  registration page: close or unpublish it first.
- A template withholds `ADD_RESPONDENTS`, `RUN_SELECTION` and `PUBLISH_REGISTRATION` from
  everyone, admins included: its row of `WITHHELD_BY_PROJECT_TYPE` (`domain/permissions.py`).
  So the checks that ask those permissions refuse, with `ProjectIsTemplate`, and the pages do
  not offer the actions. A test submission to a template's page has no user to ask a permission
  of, so the submission service asks `Assembly.takes_respondents()`.
- The demo confirmation is a precondition of going live, asked in `registration_page_service`
  beside the readiness check. The rules for changing type are in `Assembly.change_type()`.
  The pages and the command line follow all of them alike.

## Things worth knowing

**Read Only (no personal data) is not anonymisation.** It withholds
respondents' records, not every fact about them. Counts of a small group can
point to one person, and tell a viewer who knows them that person's values for
the other targets — which may be special category data. Watching the live
dashboard across a single registration does the same for any group size. There
is no minimum count or cell suppression: a minimum before any statistics show
protects only the first few registrations, and suppression protects a snapshot
but not a live page, while the targets tab needs exact numbers to be any use.
So the role is described honestly where it is chosen, and is for people trusted
with the project who have no need for names and contact details. If it is ever
wanted for people outside the organising team, that is when statistical
disclosure control would earn its cost. See
[the plan](agent/718-permissions/plan.md#small-counts) and
[personal data](personal-data.md#who-can-see-a-respondent).

**A project keeps a manager.** Someone who cannot manage every team can neither
remove a project's only manager nor change them to another role
(`CannotRemoveLastAssemblyManager`). Whoever holds `MANAGE_TEAM` on every
project — an admin, today — can do both, because they can put a manager back.
The Team card hides the bin and the pencil that would be refused.

**An archived project is frozen.** It withholds the permissions in
`WITHHELD_WHILE_ARCHIVED` (`domain/permissions.py`) from everyone, admins
included: `EDIT_PROJECT_DETAILS`, `EDIT_TARGETS`, `EDIT_RESPONDENT_FIELDS`,
`ADD_RESPONDENTS`, `COMMENT_ON_RESPONDENTS`, `RECORD_CONFIRMATIONS`,
`RUN_SELECTION`, `EDIT_SELECTION_SETTINGS`, `EDIT_REGISTRATION` and
`PUBLISH_REGISTRATION`. What stays:

- looking, and every export;
- what a data subject can ask for: `EDIT_RESPONDENTS` (correcting someone's
  details) and `DELETE_RESPONDENTS` (erasing them);
- taking things down: `CLOSE_REGISTRATION` and `CANCEL_TASK`;
- `EDIT_REGISTRATION_URLS`, so a page's address can be given up, or moved out of
  the way of one another project took in the meantime, before unarchiving. An
  archived project allows this even on a page that was published;
- the team, and `ARCHIVE_PROJECT` itself, which archiving and unarchiving ask.

`project_permissions_for()` leaves the withheld ones out, so every check and
every page built from `project_perms` follows without asking about the status.
Archiving waits for any writing task to finish, and closes test pages as well
as published ones. A view that is not built from `project_perms` asks
`assembly.is_active()` itself.

**Nothing overrides a withheld set.** There is no argument that lets one call
past the archived set or a project type's. When part of what a permission
covers should stay allowed, split the permission: that is why closing a page is
not `PUBLISH_REGISTRATION`, cancelling a task is not `RUN_SELECTION`, a page's
URLs are not `EDIT_REGISTRATION`, and the selection settings, which a template
keeps, are not `RUN_SELECTION`. A new project state that withholds things works
the same way, with a set of its own: see
[A rule about a project's state](#a-rule-about-a-projects-state).

**A refusal has two messages.** `InsufficientPermissions` carries the refused
permission: `str(e)` names it, for the logs, and `e.user_msg()` is the sentence
for the user, which never does. A refusal caused only by the archiving raises
`ProjectArchived`, a subclass whose `user_msg()` says the project is archived
and to unarchive it first; one caused only by the project's type raises
`ProjectIsTemplate`, which says that. `withheld_refusal()` is how the checks
tell them from a plain refusal, archiving first. The route decorator answers
either with its message and the project page, and a route that catches `InsufficientPermissions` from a
service that changes a project flashes `e.user_msg()`, so the reason reaches
the user either way. See [the archiving plan](agent/1379-archive-project/plan.md)
and [the plan that split the permissions](agent/1455-refactor-permissions/archive-plan.md).

**Adding members can leak account existence.** A project manager searching for
a colleague matches on a *full email address only*; partial search over email
and name needs `MANAGE_USERS`. The endpoint therefore still confirms "does this
exact address have an account?" to any project manager, which is the minimum a
member-adding UI can leak. See [personal data](personal-data.md).

**A project can be orphaned.** If the last user holding assembly-manager on a
project is disabled, nobody but an admin can manage it. That is accepted: an
admin can always reassign the role. There is no automatic transfer.

**`created_by_user_id` is nullable.** Projects created before the column
existed have no recorded creator, and it is set to NULL if that user's row is
ever deleted outright. It stores only a UUID, so a GDPR erasure — which blanks
the user's details but keeps the row — needs no extra work here.

**Open signup makes `CREATE_PROJECT` a public boundary.** When open signup
is on, anyone on the internet can create an account, and at present that
account is an `organiser` — so it can create projects straight away. That is
current policy, not a fixed rule: it may change, for example to give new
accounts `user` until someone grants more. Either way, the one place that
decides is the signup role default (`user_service.py`, and
`_registration_role_args` in the auth blueprint), and the one permission that
guards our compute is `CREATE_PROJECT`.

**Disabled users** are stopped at sign-in; the permission checks do not look at
`is_active`. See [account lockout](account-lockout.md).
