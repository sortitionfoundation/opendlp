# Fine-grained permissions: plan

Status: **implemented** (2026-12-02). Ticket 718. Every phase is done, each on its own stacked branch.

Builds on [ideas.md](ideas.md) (the sketch) and
[issues-noted.md](issues-noted.md) (the fail-open decorator), and replaces the
capability functions described in
[../../roles-and-permissions.md](../../roles-and-permissions.md).

All questions so far (Q1–Q21) are answered; the answers are recorded in
[Decisions](#decisions) and folded into the design. Nothing is open. Questions
referred to in the body look like **(Q21)**.

## Summary

- Two enums of fine-grained permissions: `GlobalPermission` (things outside any
  project: create a project, manage users) and `ProjectPermission` (things
  inside one project: edit targets, run a selection).
- Roles become **named sets of permissions**, hardcoded in one module. Global
  roles (`admin`, `organiser`, `user`) map to global permissions, and may also
  grant project permissions on _every_ project, which is how `admin` keeps
  "can do anything". Project roles (`assembly-manager`, `confirmation-caller`,
  `read-only`) map to project permissions.
- One resolver answers "what may this user do on this project?" by combining
  what their global role grants everywhere with what their role(s) on this
  project grant. `has_project_permission(user, assembly, P.X)` is that set
  membership test. The resolver is the **one seam** that organisations, roles in
  the database, or per-user grants would later replace.
- Phase 1 changes no behaviour at all: the existing permission matrix in
  `tests/unit/test_permissions.py` re-runs unchanged against the new
  implementation, as that file always intended.
- Two deliberate behaviour changes come after the refactor, each in its own
  commit or PR: **confirmation callers may comment on respondents** (Phase 2),
  and a **second read-only role that sees respondent statistics but no
  respondent's personal data** (Phase 5, a follow-on over two releases).
- The fail-open service decorator from [issues-noted.md](issues-noted.md) is
  fixed first, in its own PR (Phase 0).
- No library.

## Decisions

From three rounds of review.

| #   | Question                                             | Decision                                                                                                                                                                                                                                                                              |
| --- | ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Q1  | "Project" or "Assembly" in new names                 | **Project**: `ProjectPermission`, `has_project_permission`. Existing `assembly` identifiers stay as they are.                                                                                                                                                                         |
| Q2  | Two enums or one                                     | **Two**: `GlobalPermission` and `ProjectPermission`, two check functions.                                                                                                                                                                                                             |
| Q3  | Granularity                                          | **B**: permissions derived from today's call sites, now 19 project / 6 global (after Q15 and the statistics permission).                                                                                                                                                              |
| Q4  | Pass the `Assembly` or its id                        | **The `Assembly`**, so organisations and feature gating need no signature change.                                                                                                                                                                                                     |
| Q5  | Read-only and personal data                          | **A in the main work** (no change), **C as follow-on**: a new project role that sees no personal data. See [Phase 5](#phase-5--a-read-only-role-without-personal-data-follow-on).                                                                                                     |
| Q6  | Callers commenting                                   | **Callers may comment on respondents.** A behaviour change, made after the refactor.                                                                                                                                                                                                  |
| Q7  | How admin gets everything                            | **Data**, not a short-circuit: admin's grants list every permission.                                                                                                                                                                                                                  |
| Q8  | What a denied user sees                              | **Generic translated message**; the permission is logged, not shown.                                                                                                                                                                                                                  |
| Q9  | Enforcement patterns, actor argument                 | **Keep both patterns; leave actor arguments alone** in this work. Options written up in [future_work/service_actor_argument.md](../future_work/service_actor_argument.md).                                                                                                            |
| Q10 | Templates                                            | **Pass the permission set**; templates test membership.                                                                                                                                                                                                                               |
| Q11 | Library                                              | **None now.**                                                                                                                                                                                                                                                                         |
| Q12 | Open signup role                                     | **The code is right; fix the doc.** Open signup gives `organiser`. The doc says so as current policy, open to change. Phase 0.                                                                                                                                                        |
| Q13 | `just check` guard on role comparisons               | **Yes**, in Phase 4.                                                                                                                                                                                                                                                                  |
| Q14 | Phase 0 separate and first                           | **Yes**, its own PR before the main work.                                                                                                                                                                                                                                             |
| Q15 | The specific splits                                  | **As recommended**: selection-result downloads fold into `EXPORT_RESPONDENTS` (the selection report, which holds counts only, into `EXPORT_REPORTS`); publishing stays separate from editing registration; respondent fields stay separate from targets; `MANAGE_USERS` is not split. |
| Q16 | A comment form for callers                           | **Grant the permission only.** The form belongs to a future epic; written up in [future_work/respondent_comment_form.md](../future_work/respondent_comment_form.md).                                                                                                                  |
| Q17 | Names for the two read-only roles                    | **As proposed**: `read-only` stays and is labelled "Read Only (all data)"; new `read-only-no-personal-data`, "Read Only (no personal data)". The new role **does** see respondent statistics — see [Three tiers of reading](#three-tiers-of-reading).                                 |
| Q18 | Existing read-only members                           | **Keep personal data access**; they become "Read Only (all data)". The add-member default stays Confirmation Caller.                                                                                                                                                                  |
| Q19 | No-personal-data role and the team list              | **Sees it.** The personal data this role withholds is respondents'; team members need to see who else is on the team.                                                                                                                                                                 |
| Q20 | Name of the statistics permission                    | **`VIEW_RESPONDENT_STATISTICS`**, sharing the word with the dashboard ("a project's statistics tab").                                                                                                                                                                                 |
| Q21 | Small counts                                         | **Accept, with explicit warnings**, and no minimum-count threshold for now. See [Small counts](#small-counts).                                                                                                                                                                        |
| Q22 | Reorder reversed `(assembly_id, user_id)` parameters | **No.** Asked during Phase 0: eight `assembly_service` functions have the order reversed, with ≈115 call sites. Binding by name makes the order harmless to the decorator; the list is recorded in [future_work/service_actor_argument.md](../future_work/service_actor_argument.md). |
| Q23 | Cloning respondents                                  | **Open.** Raised in Phase 2: a clone with respondents copies them into a project the cloner manages. It now asks `VIEW_RESPONDENTS` on the source, which every role holds, so nothing changed. `EXPORT_RESPONDENTS` would match "copies them somewhere else" better, but would stop callers and read-only organisers cloning respondents, which they can do today. |

## What exists today

Checked against the code on `main` at `f63021a2`.

### Roles

- `GlobalRole`: `ADMIN`, `ORGANISER`, `USER` (`domain/value_objects.py:10`),
  stored on `users.global_role`.
- `AssemblyRole`: `ASSEMBLY_MANAGER`, `CONFIRMATION_CALLER`, `READ_ONLY`
  (`domain/value_objects.py:52`), stored per row in `user_assembly_roles` as an
  `EnumAsString` column. The `(user_id, assembly_id)` index is **not unique**,
  so nothing stops a user holding two roles on one project.
  `User.get_assembly_role()` returns the first it finds; the capability
  functions effectively take the union. The resolver below takes the union
  deliberately.
- `user.assembly_roles` is a mapped relationship, so every check works off the
  `User` object without another query.

### Capability functions (`service_layer/permissions.py`)

| Function                                      | Rule today                 | Uses in `src/` (files) |
| --------------------------------------------- | -------------------------- | ---------------------- |
| `can_view_assembly(user, assembly)`           | admin, or any role on it   | 39 (12)                |
| `can_manage_assembly(user, assembly)`         | admin, or assembly-manager | 100 (26)               |
| `can_edit_respondent(user, assembly)`         | admin, manager, caller     | 7 (2)                  |
| `can_call_confirmations(user, assembly)`      | admin, manager, caller     | 2 (1)                  |
| `can_manage_assembly_members(user, assembly)` | = `can_manage_assembly`    | 4 (2)                  |
| `can_create_assembly(user)`                   | admin, organiser           | 6 (3)                  |
| `can_see_all_assemblies(user)`                | admin                      | 5 (2)                  |
| `can_administer_site(user)`                   | admin                      | 7 (1)                  |
| `has_global_admin(user)`                      | admin                      | 20 (4)                 |

`can_manage_assembly` is doing most of the work, and it means very different
things at different call sites: archive the project, upload respondents, run a
selection, delete a registration image, comment on a respondent, download the
selected CSV. That is the problem the sketch is solving.

### How checks are enforced

1. **Service decorator** `require_assembly_permission(func)`
   (`service_layer/permissions.py:206`) on 17 services (`sortition.py`,
   `dashboard_stats.py`, `*_export_service.py`, `target_checking.py`,
   `replacement_targets.py`). Reads `args[0..2]` positionally, so a keyword call
   **skips the check silently** — see [issues-noted.md](issues-noted.md).
2. **Inline checks** in most services: `load_user_and_assembly(...)` or
   hand-rolled `uow.users.get` / `uow.assemblies.get`, then
   `if not can_x(user, assembly): raise InsufficientPermissions(...)`. Several
   services have a local `_ensure_manage_permission` / `_ensure_view_permission`
   helper (`derivation_service`, `target_source_service`,
   `respondent_field_schema_service`, `registration_page_service`).
3. **Route decorators** in `entrypoints/decorators.py`:
   `require_assembly_management` (≈40 routes), `require_create_assembly`,
   `require_admin` (17 admin routes). `require_admin` still goes through
   `require_global_role` and `get_role_level`.
4. **Route-computed booleans for templates**: routes pass `can_manage_project`,
   `can_edit`, `can_manage_team`, `can_check_gsheet_access`... into templates
   (`backoffice.py`, `selection.py`, `respondents.py`,
   `respondent_field_schema.py`, `targets.py`, `target_sources.py`). Global
   capabilities reach templates as `perms.*` via `inject_capabilities`.
5. **Raw role comparisons left in `src/`** outside `permissions.py`:
   - CLI: `cli/users.py:136`, `cli/invites.py:37,151`, `cli/projects.py:134`
     (`global_role != GlobalRole.ADMIN`).
   - `user_service.py:557` (admin cannot change own role), `:821-825` (stats
     counts — reporting, not a permission check), `:873`, `:961` (last-manager
     rule — about the role itself, legitimately).
   - Seed data, forms and signup defaults — assigning roles, not checking them.
6. **Dead or test-only code**: the service-layer `require_global_role` has no
   caller in `src/`; `User.has_global_admin()` and `User.can_access_assembly()`
   in `domain/users.py` are only called from tests.

### Respondent comments today

Relevant to Q6. `respondent_service.add_respondent_comment` (manage only) is
**called by no route** — only by its unit tests — and the respondent page has no
"add a comment" form. Comments do get written, though: editing a respondent and
changing their status both _require_ a comment, and confirmation callers can
already do both. So callers already leave notes, but only as part of a change.
Granting the permission (Q6) therefore changes nothing visible until a form
exists, which is future work (Q16).

### Respondent counts today

Relevant to the statistics tier (Q17). Respondent counts are shown in four
places, and the functions computing them do **no permission check of their
own** — they rely on the route having checked first:

| Where                                        | Computed by                                                                                                     | Guarded by today                                      |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| Dashboard tab: stat tiles, table, pie charts | `dashboard_stats.get_assembly_dashboard_summary` / `_report` (counts and category names only — checked)         | decorator, `can_view_assembly`                        |
| Targets tab: respondent counts per value     | `target_respondent_helpers.build_respondent_counts`, `respondent_service.get_respondent_attribute_value_counts` | the route's earlier `get_targets_for_assembly` (view) |
| Registration tab: registrations per page     | `uow.respondents.count_by_registration_page_and_status` in `backoffice_registration.py`                         | the route's earlier view check                        |
| Respondents tab: counts by status            | `uow.respondents.count_by_status` in `respondents.py`                                                           | the page itself (view)                                |

The selection report (`selection_report.py`) is also counts only: pool,
selected and target figures per category value.

### Inconsistencies left alone (Q9)

- Services take the actor three ways, and `user_id` means the actor in project
  services but the _target_ in `grant_user_assembly_role` and friends. Written
  up in [future_work/service_actor_argument.md](../future_work/service_actor_argument.md),
  including why it matters once the decorator binds by name.
- `InsufficientPermissions` messages name a role or a function name; replaced
  by a generic message (Q8).

## Proposed design

### Where things live

| What                                          | Where                          | Why                                                                                                     |
| --------------------------------------------- | ------------------------------ | ------------------------------------------------------------------------------------------------------- |
| `GlobalPermission`, `ProjectPermission` enums | `domain/permissions.py` (new)  | Plain values, like `GlobalRole`. Domain must not import service layer.                                  |
| Role definitions (role → permissions)         | `domain/permissions.py`        | Pure data and pure functions; unit-testable with no fakes.                                              |
| Resolver and `has_*_permission`               | `service_layer/permissions.py` | Replaces the `can_*` functions in place, so the "one file to replace" promise in the current doc holds. |
| Service decorator                             | `service_layer/permissions.py` | As now, rewritten.                                                                                      |
| Route decorators                              | `entrypoints/decorators.py`    | As now.                                                                                                 |

No translated labels for permissions: nothing shows them (Q8).

### Permissions

Enums with string values, so they could be stored later without a mapping
table. Names are verbs on the thing, imperative, `UPPER_SNAKE`. Values are
`kebab-case`, matching `AssemblyRole` values.

The list is derived from the call sites as they are, at the granularity of "a
distinct action a different kind of person might plausibly be allowed or
denied". A permission nothing checks is a promise the code does not keep, so
the wider wish list in [ideas.md](ideas.md) waits until there is code to guard.

#### `ProjectPermission`

The ticks are **today's behaviour**, which is what Phase 1 must reproduce. The
one planned change is marked ➕.

| Permission                   | Covers today's call sites                                                                                                                                             | Manager | Caller | Read-only |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :-----: | :----: | :-------: |
| `VIEW_PROJECT`               | `get_assembly_with_permissions`, settings reads, team list, email template reads, registration page list, target reads — **nothing about respondents**                |    ✓    |   ✓    |     ✓     |
| `VIEW_RESPONDENT_STATISTICS` | dashboard summary/report, counts on the targets and registration tabs — **counts, never individuals** (name: Q20)                                                     |    ✓    |   ✓    |     ✓     |
| `EDIT_PROJECT_DETAILS`       | `update_assembly*`, `edit_field`, data sources, gsheet config, CSV config                                                                                             |    ✓    |        |           |
| `ARCHIVE_PROJECT`            | archive / unarchive                                                                                                                                                   |    ✓    |        |           |
| `MANAGE_TEAM`                | add, change role, remove members; candidate search (`can_manage_assembly_members`)                                                                                    |    ✓    |        |           |
| `EDIT_TARGETS`               | target categories/values, target sources, derivations, accept suggestions, `check_targets_detailed`, delete all targets                                               |    ✓    |        |           |
| `EXPORT_TARGETS`             | `target_export_service`                                                                                                                                               |    ✓    |        |           |
| `EDIT_RESPONDENT_FIELDS`     | `respondent_field_schema_service` writes                                                                                                                              |    ✓    |        |           |
| `VIEW_RESPONDENTS`           | respondent list, single respondent, comment authors — **anything that returns respondents' personal data**                                                            |    ✓    |   ✓    |     ✓     |
| `EDIT_RESPONDENTS`           | `update_respondent` (`can_edit_respondent`)                                                                                                                           |    ✓    |   ✓    |           |
| `ADD_RESPONDENTS`            | `create_respondent`, CSV/GSheet import (`_assembly_to_import_into`), upload routes                                                                                    |    ✓    |        |           |
| `DELETE_RESPONDENTS`         | `delete_respondent`, `delete_respondents_for_assembly`                                                                                                                |    ✓    |        |           |
| `EXPORT_RESPONDENTS`         | `respondent_export_service`, auto-export toggle, download selected / remaining                                                                                        |    ✓    |        |           |
| `COMMENT_ON_RESPONDENTS`     | `add_respondent_comment`                                                                                                                                              |    ✓    |   ➕   |           |
| `RECORD_CONFIRMATIONS`       | status transitions among selected/confirmed/withdrawn (`can_call_confirmations`)                                                                                      |    ✓    |   ✓    |           |
| `RUN_SELECTION`              | all `start_*_task`, replacement, cancel, reset to pool, pool transitions, manage tabs, selection settings writes, `check_db_selection_data`, `build_replacement_plan` |    ✓    |        |           |
| `EXPORT_REPORTS`             | `export_dashboard_report*`, download selection report                                                                                                                 |    ✓    |        |           |
| `EDIT_REGISTRATION`          | registration pages, images, documents, email templates, auto-reply, starter form                                                                                      |    ✓    |        |           |
| `PUBLISH_REGISTRATION`       | `_bulk_status_change` (open / close pages)                                                                                                                            |    ✓    |        |           |

#### Three tiers of reading

Reading a project splits three ways, and **the lines between them are what
Phase 5 relies on**:

| Tier                         | What it returns                                                               | Example                                                  |
| ---------------------------- | ----------------------------------------------------------------------------- | -------------------------------------------------------- |
| `VIEW_PROJECT`               | the project itself: details, settings, targets, registration set-up, team     | the Details tab; target categories and their bands       |
| `VIEW_RESPONDENT_STATISTICS` | counts of respondents, by status or by attribute value — never one respondent | dashboard tiles, table and pie charts; counts on Targets |
| `VIEW_RESPONDENTS`           | anything about an individual respondent                                       | the respondent list and record; comment history          |

Today every role holding one holds all three, so putting a read in the wrong
tier changes nothing and no test notices — until Phase 5 creates a role with
the first two and not the third. So from Phase 2 on:

- **A read that returns any individual respondent's data asks
  `VIEW_RESPONDENTS`**, even where it also needs `VIEW_PROJECT`.
- **A read that returns counts asks `VIEW_RESPONDENT_STATISTICS`.** Where a
  page shows both project data and counts (the targets tab), the route asks
  `VIEW_PROJECT` for the page and `VIEW_RESPONDENT_STATISTICS` before computing
  the counts. No role lacks the statistics yet, so there is no "page without
  counts" variant to build; if one is ever needed, the template already has a
  permission to test.
- The count helpers in [Respondent counts today](#respondent-counts-today) keep
  doing no check of their own (Q9: no signature changes in this work); it is
  their callers that must ask.
- A unit test asserts every role granting `VIEW_RESPONDENTS` also grants
  `VIEW_RESPONDENT_STATISTICS`: whoever can see the individuals can see the
  totals.

Counts of small groups can point at an individual (one respondent aged 16–17
in a small district). That is accepted for this role, with explicit warnings,
and no minimum-count threshold — see [Small counts](#small-counts) (Q21).

Noted, out of scope: callers can edit any field of any respondent, not only
selected ones.

#### `GlobalPermission`

| Permission            | Covers today's call sites                                                                     | Admin | Organiser | User |
| --------------------- | --------------------------------------------------------------------------------------------- | :---: | :-------: | :--: |
| `CREATE_PROJECT`      | `can_create_assembly`, `require_create_assembly`, clone                                       |   ✓   |     ✓     |      |
| `SEE_ALL_PROJECTS`    | `can_see_all_assemblies` (list every project)                                                 |   ✓   |           |      |
| `MANAGE_USERS`        | admin user pages, `user_service` admin functions, 2FA reset, user export, partial user search |   ✓   |           |      |
| `MANAGE_INVITES`      | `invite_service`, admin invite pages, CLI invites                                             |   ✓   |           |      |
| `VIEW_SIGNUP_SURVEYS` | `signup_survey_service`                                                                       |   ✓   |           |      |
| `USE_DEV_TOOLS`       | `dev` blueprint pages                                                                         |   ✓   |           |      |

Admin's grants also list **every `ProjectPermission`, on every project** (Q7).

`administer_site` in templates today means "show the admin nav"; it becomes
"holds `MANAGE_USERS` or `MANAGE_INVITES`".

### Role definitions

```python
# domain/permissions.py (sketch)

@dataclass(frozen=True)
class GlobalRoleGrants:
    global_permissions: frozenset[GlobalPermission]
    # Project permissions this role holds on every project, whether or not
    # the user has a role there. Admin: all of them. Everyone else: none.
    project_permissions_everywhere: frozenset[ProjectPermission]

GLOBAL_ROLE_GRANTS: Mapping[GlobalRole, GlobalRoleGrants] = {...}
PROJECT_ROLE_GRANTS: Mapping[AssemblyRole, frozenset[ProjectPermission]] = {...}
```

`project_permissions_everywhere` replaces the `if admin: return True` at the
top of every `can_*` function today, and would give a "view every project"
support role for free if we ever want one.

A unit test asserts every `ProjectPermission` is granted to `ASSEMBLY_MANAGER`
and to `ADMIN`, and every `GlobalPermission` to `ADMIN`, so a new permission
cannot be added and forgotten. If we ever want one a manager does _not_ have,
that test is where the decision gets made visibly.

### The resolver and the checks

```python
# service_layer/permissions.py (sketch)

def project_permissions_for(user: User, assembly: Assembly) -> frozenset[ProjectPermission]:
    """Everything this user may do on this project, from every source of grants."""
    granted = set(GLOBAL_ROLE_GRANTS[user.global_role].project_permissions_everywhere)
    for role in user.assembly_roles:
        if role.assembly_id == assembly.id:
            granted |= PROJECT_ROLE_GRANTS[role.role]
    # Organisations would add their grants here.
    return frozenset(granted)

def has_project_permission(user: User, assembly: Assembly, permission: ProjectPermission) -> bool: ...
def global_permissions_for(user: User) -> frozenset[GlobalPermission]: ...
def has_global_permission(user: User, permission: GlobalPermission) -> bool: ...
```

Disabled users: today the capability functions don't look at `is_active`;
login does. Unchanged here.

### Enforcement

**Service decorator.** `require_project_permission(P.X)` replaces
`require_assembly_permission(func)`. It binds arguments against the real
signature (`inspect.signature(func).bind`), so keyword and positional calls
behave the same, and it **raises `TypeError` at decoration time** if the
function has no `uow`, `user_id` and `assembly_id` parameters. Loads user and
assembly once, as now. Its docstring says plainly that `user_id` must be the
**acting** user — it is not in `grant_user_assembly_role` and friends, so the
decorator must not go on those (see
[future_work/service_actor_argument.md](../future_work/service_actor_argument.md)).

Both patterns stay (Q9): the decorator for "check, then do"; the inline helper
where a service needs the loaded objects or picks the permission at runtime,
like `_required_permission_for_transition`.

**Inline check.** One helper replacing the several local
`_ensure_*_permission` helpers and the hand-rolled sequences:

```python
user, assembly = require_project_permission_for(uow, user_id, assembly_id, P.EDIT_TARGETS)
```

(It returns the loaded objects, because every caller needs them next.)

**Denial.** `InsufficientPermissions` with a generic translated message ("You
do not have permission to do that"); the permission name, user id and assembly
id go in the log, not the message (Q8). `MANAGE_ROLE` goes.

**Routes.** `require_project_permission(P.X)` and
`require_global_permission(G.X)` in `entrypoints/decorators.py`, replacing
`require_assembly_management`, `require_assembly_permission`,
`require_create_assembly`, `require_capability`, `require_admin` and
`require_global_role`. The service check stays as well, as now (the CLI and dev
blueprint call services directly).

**Templates** (Q10). A route passes
`project_perms = project_permissions_for(current_user, assembly)` and templates
ask `{% if ProjectPermission.EDIT_TARGETS in project_perms %}`, with
`ProjectPermission` and `GlobalPermission` exposed as Jinja globals the way
`DataSource` is. `perms` (global) becomes the frozenset from
`global_permissions_for`, with an empty set for anonymous visitors so templates
still never check `is_authenticated` first.

**Guarding against backsliding** (Q13). An AST checker in `just check`, like
the existing UoW and run-log checkers, fails on comparing `global_role` or an
`AssemblyRole` member with `==`, `!=` or `in` outside an allowlist
(`domain/permissions.py`, `service_layer/permissions.py`, the last-manager rule
and user stats in `user_service.py`).

### Explicitly out of scope, but not precluded

| Future thing                                                           | How this design leaves room                                                                                                                                                                                                              |
| ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Organisations                                                          | Add org-membership grants inside `project_permissions_for` (needs `assembly.organisation_id` — hence passing the `Assembly`). Org-level permissions would be a third enum.                                                               |
| Roles / grants in the database                                         | Replace the two mapping constants with a repository-backed lookup behind the same function signatures. The enums' string values are already storable.                                                                                    |
| Per-project feature gating ("this project may use registration pages") | A _project_ capability, not a _user_ permission. Could be intersected in the resolver (`granted & assembly.enabled_permissions`) — fits the [module design](../module_design.md).                                                        |
| Country coordinators (ECP)                                             | Different shape: not "may I?" but "which respondents?". Needs a row filter (`respondent_scope(user, assembly)`) used by repository queries. A separate piece of work; `VIEW_RESPONDENTS` / `EDIT_RESPONDENTS` are where it would attach. |
| Cross-project "database jobs"                                          | A `GlobalPermission` (e.g. `EMAIL_ACROSS_PROJECTS`) plus "the database is the projects you can see", as [ideas.md](ideas.md) suggests.                                                                                                   |
| Public dashboards                                                      | Not a user permission; a project setting read by an anonymous route.                                                                                                                                                                     |
| Further project roles (translator, country coordinator)                | One new `AssemblyRole` member and one entry in `PROJECT_ROLE_GRANTS`, plus its label — the same two-release route as [Phase 5](#phase-5--a-read-only-role-without-personal-data-follow-on).                                              |

No schema change or migration in Phases 0–4. Phase 5 adds an enum value, which
is not a schema change but has the same deploy constraint.

## Phases

Each phase is a separate PR, leaves the suite green, and can ship on its own.
Each is built on its own branch, stacked on the previous phase's branch:
`718-permissions` (Phase 0), then `718-permissions-phase-1` and so on. Tasks are
ticked as they are done.

### Phase 0 — fix the fail-open decorator, and the signup doc (own PR, first)

Status: **done**.

- [x] Rewrite `require_assembly_permission` to bind arguments by name and raise
      if it cannot find `uow`, `user_id`, `assembly_id`. Docstring: `user_id` is
      the acting user. It reads the signature with
      `annotation_format=FORWARDREF`, because services annotate `uow` with a type
      imported only under `TYPE_CHECKING`.
- [x] ~~Reorder `update_assembly`'s parameters~~ — dropped (Q22): eight
      functions have the reversed order, and binding by name makes it harmless.
- [x] Delete the service-layer `require_global_role` (unused in `src/`).
- [x] Tests: keyword call is denied; mixed call is denied; arguments read by
      name, not position; a function missing any of the three parameters fails
      at decoration time; `TYPE_CHECKING`-only annotations are not evaluated.
- [x] Update [issues-noted.md](issues-noted.md) to say it is fixed. The 886
      plan has moved to `docs/agent/history/`, so its "two traps" wording is
      left as a historical record.
- [x] Separate commit, docs only (Q12): in
      [roles-and-permissions.md](../../roles-and-permissions.md), replace the
      "Open signup will make `can_create_assembly` a public boundary" paragraph
      with something like:

  > **Open signup makes `CREATE_PROJECT` a public boundary.** When open signup
  > is on, anyone on the internet can create an account, and at present that
  > account is an `organiser` — so it can create projects straight away. That
  > is current policy, not a fixed rule: it may change, for example to give new
  > accounts `user` until someone grants more. Either way, the one place that
  > decides is the signup role default (`user_service.py`, `auth.py`), and the
  > one check that guards our compute is `CREATE_PROJECT`.

  (Worded with today's `can_create_assembly` until Phase 4 renames it.)

### Phase 1 — permissions underneath, behaviour unchanged

Status: **done**, on branch `718-permissions-phase-1`.

- [x] Add `domain/permissions.py`: enums, role grants exactly as today (no ➕
      yet).
- [x] Add resolver and `has_*_permission` to `service_layer/permissions.py`.
- [x] Reimplement every existing `can_*` function as a one-line call to the
      resolver (e.g. `can_manage_assembly` →
      `has_project_permission(..., P.EDIT_PROJECT_DETAILS)` — an exact
      equivalent, since every manager-only permission is granted identically
      today). `has_global_admin` and `can_administer_site` ask `MANAGE_USERS`,
      which only admin holds.
- [x] Tests: the existing `PERMISSION_MATRIX` runs **unchanged** and passes.
      New table-driven tests of `PROJECT_ROLE_GRANTS` / `GLOBAL_ROLE_GRANTS` in
      `tests/unit/domain/test_permissions.py`, written as the role × permission
      tables above, including "manager and admin hold every permission" and
      "seeing respondents implies seeing their statistics". Resolver tests in
      `tests/unit/test_permissions.py`.

### Phase 2 — services ask for specific permissions

Status: **done**, on branch `718-permissions-phase-2`.

Area by area, each its own commit: respondents; targets (incl. sources,
derivations, field schema); registration (pages, images, docs, email
templates); selection (sortition, db/gsheet, replacement); project details,
archive, team; dashboard and exports; global (`user_service`, `invite_service`,
`signup_survey_service`, `assembly_clone_service`).

- [x] Replace each `can_*` call or decorator with the permission from the tables,
  following the [three tiers of reading](#three-tiers-of-reading). Services
  that return counts ask `VIEW_RESPONDENT_STATISTICS`: the dashboard summary
  and report, CSV upload status, and the count of respondents to clone. Routes
  that compute counts themselves are Phase 3's.
- [x] Collapse the local `_ensure_*_permission` helpers into the shared one.
  Registration's own loaders went too; its page loaders take the permission
  to ask, so opening and closing pages ask `PUBLISH_REGISTRATION`.
- [x] The old service `require_assembly_permission` and `MANAGE_ROLE` are
  deleted; nothing in the service layer calls a `can_*` wrapper any more.
- [x] The last-manager rule exempts whoever holds `MANAGE_TEAM` on every project
  (`holds_everywhere`), rather than asking for the admin role.
- [x] Cloning with respondents asks `VIEW_RESPONDENTS` on the source (Q23).
- [x] Integration tests: for each area, one denied and one allowed case through a
  real UoW, as a role that differs between the two (e.g. caller may
  `EDIT_RESPONDENTS` but not `DELETE_RESPONDENTS`), in
  `tests/integration/test_project_permissions.py`.
- [x] **Then, its own commit: callers may comment** (Q6). Add
  `COMMENT_ON_RESPONDENTS` to `CONFIRMATION_CALLER`; update the grants test;
  add a service test that a caller's comment is stored and a read-only user's
  is refused. No UI: there is no comment form for anyone yet (Q16).

### Phase 3 — routes, templates, CLI

Status: **done**, on branch `718-permissions-phase-3`.

- [x] New route decorators; convert every `require_*` usage; delete the old ones,
  `get_role_level` and `require_capability`.
- [x] Routes that compute respondent counts themselves (targets, registration
  tabs) ask `VIEW_RESPONDENT_STATISTICS` before they do, and compute none
  otherwise. Every tab's nav context already asks it, through
  `get_csv_upload_status`.
- [x] Routes pass `project_perms`; templates switch from `can_manage_project` and
  friends to membership tests. Macros keep their boolean parameters
  (`can_unarchive`, a row's `editable`), and their callers pass a membership
  test. `project_perms` defaults to an empty set, so a page that forgets it
  shows no controls.
- [x] The team card's sole-manager exemption reads `manages_every_team`
  (`holds_everywhere(MANAGE_TEAM)`), the same rule the service applies.
- [x] The respondents list no longer offers Export or Stop automatic export to
  members who would be refused them.
- [x] `inject_capabilities` became `inject_permissions`, returning the global
  permission set.
- [x] CLI admin checks (`cli/users.py`, `cli/invites.py`, `cli/projects.py`) use
  `has_global_permission`. Cloning from the CLI reaches any project, so it asks
  `SEE_ALL_PROJECTS`.
- [x] `dev` blueprint asks `USE_DEV_TOOLS` — inline, as before, rather than with
  the decorator: its pages redirect a refused user to the dashboard, which a
  403 would change.
- [x] Delete the `can_*` wrappers, `has_global_admin`, `MANAGE_ROLE`, and the dead
  `User.has_global_admin()` / `User.can_access_assembly()` (and their tests).
- [x] Update the `PERMISSION_MATRIX` test to ask permissions directly — the one
  point at which it changes, after it has proved the equivalence in Phase 1.
- [x] BDD: existing role scenarios pass untouched. Added: a confirmation caller
  is offered Edit on a respondent but not Delete personal data, nor Export on
  the respondents list. Import controls appear only on an empty respondents
  list, so the scenario does not look for them; `ADD_RESPONDENTS` gates them.

### Phase 4 — the check, and the docs

Status: **done**, on branch `718-permissions-phase-4`.

- [x] `just check` role-comparison checker, with its own tests: part of
  `scripts/check_architecture.py`. It flags `==`, `!=`, `in` and `is` (and
  their negations) on a `.global_role` or a `GlobalRole` / `AssemblyRole`
  member. `ROLE_COMPARISONS_ALLOWED` lists the permission modules and, by
  function, the places that treat a role as data — user filters and stats,
  change detection, the last-manager rule — each with its reason. Templates
  hold no role comparisons today; the checker does not read them.
- [x] Rewrite [roles-and-permissions.md](../../roles-and-permissions.md) around
  permissions and role grants; update the CLAUDE.md "Ask a capability, not a
  role" section to "Ask a permission". Live docs that named the old functions
  (`architecture.md`, `respondent_field_spec.md`, a future-work note) were
  brought up to date; dated plans under `docs/agent/` were left as written.
- [x] Update the backoffice `service_docs` templates, which hard-coded
  `🔒 can_manage_assembly()` labels: each now names the permission its service
  asks, read from the code.

### Phase 5 — a read-only role without personal data (follow-on)

Q5, option C. A fourth project role, "Read Only (no personal data)", that can
see the project — details, targets, registration set-up, selection settings,
the team — and **respondent statistics** — the dashboard's tiles, table and
pie charts, and the counts on the targets and registration tabs — but **no
individual respondent's data**. In grant terms: `VIEW_PROJECT` and
`VIEW_RESPONDENT_STATISTICS`, without `VIEW_RESPONDENTS`.

**Release 5a — the role exists but cannot be given.** Status: **done**, on
branch `718-permissions-phase-5a`. A new enum value written
by new code makes old code's `EnumAsString` raise on that row
([deploy.md](../../deploy.md#writing-migrations-for-zero-downtime-deploys)), so:

- Add `AssemblyRole.READ_ONLY_NO_PERSONAL_DATA` (`read-only-no-personal-data`),
  its `PROJECT_ROLE_GRANTS` entry, and its label in `assembly_role_labels`.
  Relabel `READ_ONLY` as "Read Only (all data)". Update both lines in
  [language.md](../../language.md#roles).
- **Do not** add it to `assembly_role_options` (the add-member and change-role
  forms), nor to anything else that writes a role (seed data, CLI). A test
  asserts it is absent from the form choices, so 5b has to remove that test on
  purpose.
- Audit, before 5b, every service and route that `VIEW_PROJECT` or
  `VIEW_RESPONDENT_STATISTICS` reaches without `VIEW_RESPONDENTS`, for
  individual respondent data the Phase 2 rule missed. Known places to look:
  the selection tab (run history, log messages — do they name respondents?),
  registration page previews (any test submissions?), CSV upload status, and
  the activity log once [922](../922-activity-log/plan.md) lands. Not on the
  list: the team list (users, not respondents — Q19) and the selection report
  (counts only — checked).
- Tests: the matrix gains the new role as a row; per-area integration tests
  that this role is refused every individual respondent read and allowed the
  dashboard and the target counts; a BDD scenario in which this role opens the
  project, sees the dashboard's table and charts, sees counts on the targets
  tab, and finds no Respondents tab (and gets a 403 on its URL).

What 5a did:

- [x] The role, its grants, its label, and "Read Only (all data)" for
  `READ_ONLY`. Descriptions for all four roles live in
  `assembly_role_descriptions`; `assembly_role_options` is built from it for
  the three roles the forms offer, and a guard test keeps the fourth out. The
  role-assigned email has a paragraph for it.
- [x] Audit. One leak: the selection progress modal (and the selection page
  that includes it) listed every selected respondent's name and email to
  anyone who could view the project. It now loads them only for
  `VIEW_RESPONDENTS`, and leaves the "Selected this round" section out
  otherwise. Clear: run logs (counts; duplicate-ID warnings name external IDs
  only), the run report (category tables), CSV upload status (counts), the
  registration preview (submission disabled, no respondents), target set-up and
  the field schema (column names and counts). The activity log (922) has not
  landed; it must ask `VIEW_RESPONDENTS` for any entry naming a respondent.
- [x] The Respondents tab is hidden without `VIEW_RESPONDENTS`
  (`show_respondents` on the tabs macro, passed by every page), as is the "Go
  to Respondents" link on the selection page; the list and a respondent's page
  wear `require_project_permission(VIEW_RESPONDENTS)`, so the URL gives a 403.
- [x] Controls Phase 3 missed, found on the way: the modal's download buttons
  now ask `EXPORT_RESPONDENTS` / `EXPORT_REPORTS`, and the dashboard's Export
  button asks `EXPORT_REPORTS`. The modal's "Cancel Task" button still shows to
  everyone (the route asks `RUN_SELECTION`) — left for a follow-up.
- [x] Small-counts warnings: in the role's description (with a test that it
  mentions small groups), in roles-and-permissions.md and in personal-data.md.
- [x] Tests: matrix rows; `TestReadOnlyWithoutPersonalData` integration tests;
  the clone guard now uses the real role; component tests of the modal; e2e
  tests of the tab and the 403s; the BDD feature
  `read-only-no-personal-data.feature`. The dashboard is reached by its URL in
  BDD, since its tab is behind `FF_RESULTS_DASHBOARD`.
- Translations: rewording the Read Only label and description dropped their
  Hungarian translations; they need retranslating, as do the new strings.

**Release 5b — the role can be given.** Once 5a is deployed everywhere, add it
to `assembly_role_options`, remove the guard test, and update
[roles-and-permissions.md](../../roles-and-permissions.md) and the Team card's
role descriptions. The add-member form's default stays Confirmation Caller.

Status: **done**, on branch `718-permissions-phase-5b` — **merge and deploy
only after 5a is deployed everywhere.**

- [x] `assembly_role_options` offers every role; the guard test is now a test
  that the forms offer every role. The add and change-role dialogs take their
  choices from it, so both show the role with its small-groups warning.
- [x] roles-and-permissions.md no longer says the role cannot be given.
- [x] Tests: the add dialog offers the role and grants it (component); a BDD
  scenario changes a member's role to it on the Team card.
- Release note, for the PR and the release:

  > **New project role: Read Only (no personal data).** Project managers can
  > now give someone a role that sees the project, its targets and the counts
  > on the dashboard, but no respondent's record — no names, contact details or
  > answers, and no Respondents tab. Counts of small groups can still point to
  > a particular person, so give it only to people you trust with the project.
  > The existing Read Only role is now called "Read Only (all data)"; nobody's
  > access has changed.

Existing read-only members keep their access and appear as "Read Only (all
data)" (Q18). Worth a line in the release notes so project managers know the
new role exists.

Both releases carry the [small-counts warnings](#small-counts) (Q21): the form
description and docs land in 5a with the label (unused until 5b), the release
note in 5b. A test asserts the role's option description mentions small groups,
so the warning cannot be dropped in a wording tidy-up without someone noticing.

## Testing

- Unit: role-grant tables; resolver (union across global and project roles;
  role on another project grants nothing; two roles on one project union);
  decorator binding (keyword, positional, missing parameter); every role with
  `VIEW_RESPONDENTS` also has `VIEW_RESPONDENT_STATISTICS`.
- The Phase 1 matrix is the equivalence proof. It is not edited in Phases 1–2;
  the Phase 2 comment change touches only `COMMENT_ON_RESPONDENTS`, which the
  matrix does not cover.
- Integration: per-area allowed/denied pairs (Phase 2); the no-personal-data
  role refused every individual respondent read and allowed every count
  (Phase 5).
- E2E/BDD: existing role scenarios unchanged; one new caller scenario
  (Phase 3); one no-personal-data scenario (Phase 5).
- `just check` checker gets its own tests, like the existing ones.

## Small counts

Decided under Q21; recorded here because the reasoning is what a later reader
will want.

**What leaks.** Counts identify someone when a group is small. A count of 1
for "aged 16–17" in "Ward X" tells a viewer who knows a 16-year-old in Ward X
registered that person's values for every other target category too. What a
viewer can learn this way is limited to **target-related values** — never name,
contact details, or answers to non-target questions — but target categories
can include special category data under GDPR (ethnicity, disability), so it is
not nothing.

**Why no minimum threshold.** Two forms were considered and neither helps
enough to be worth building now:

- _A minimum number of respondents before any statistics show_ (say 5) only
  protects the first few registrations. With 200 respondents a category value
  held by one person is just as exposed.
- _Suppressing small cells_ ("fewer than 5") protects a snapshot, but the
  dashboard is live. Anyone watching it before and after one new registration
  reads that person's values off the change, whatever the threshold. Real
  protection would need delayed or rounded figures, and the targets tab needs
  exact numbers to be any use.

So the role is described honestly instead: it withholds respondents' records,
not every fact about them, and is for people trusted with the project who have
no need for names and contact details. If the role is ever wanted for people
outside the organising team, revisit this — that is when statistical
disclosure control would earn its cost.

**The explicit warnings** (all in Phase 5):

1. **Where the role is chosen.** Its option description in the add-member and
   change-role forms (`assembly_role_options`) says what it can see and the
   limit, e.g. _"Read Only (no personal data) — Can see the project and counts
   of respondents, but not their records. Counts of small groups can still
   point to a particular person."_ Final wording checked against
   [language.md](../../language.md). Translatable, so it goes through the
   `translate-catalogues` skill.
2. **In [roles-and-permissions.md](../../roles-and-permissions.md),** under
   "Things worth knowing", a paragraph with the reasoning above, so nobody later
   mistakes the role for anonymisation.
3. **In [personal-data.md](../../personal-data.md),** a line on what this role
   can infer, next to the existing account of who sees respondent data.
4. **In the release notes** for 5b, alongside the note that the role exists.

## Risks

- **Phase 2 is wide** (≈30 files). Mitigated by the per-area commits and by the
  Phase 1 matrix staying green throughout — any wrong mapping that changes who can
  do what on today's three roles should fail it, _but only if the `can_*`
  wrappers are still being exercised_. The per-area integration pairs are what
  catch a call site mapped to the wrong permission.
- **A call site mapped to a permission with identical grants** is invisible.
  Today all manager-only permissions are granted identically, and so are
  the three reading tiers. The second matters: a read of an individual
  respondent left on `VIEW_PROJECT` or `VIEW_RESPONDENT_STATISTICS` becomes a
  personal-data leak the day Phase 5 ships.
  Hence the explicit rule in Phase 2, the audit in 5a, and reviewers checking
  the mapping table rather than only the tests.
- **Routes and services can disagree** (a route shows a button the service
  refuses). Today's code mostly avoids this by both asking
  `can_manage_assembly`; with finer permissions it becomes possible. The
  per-area integration tests should go through the route where there is one.
- **The decorator binding by name** makes `user_id` load-bearing as "the actor".
  Where it names the target (`grant_user_assembly_role`), the decorator would
  check the wrong person. Mitigated by the docstring and by not decorating
  those functions; fixed properly by
  [future_work/service_actor_argument.md](../future_work/service_actor_argument.md).
