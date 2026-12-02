# Pass the acting user to services one way

Turned up while planning ticket 718 (fine-grained permissions), and deliberately
left out of it: see [Q9 in the 718 plan](../718-permissions/plan.md#q9-one-enforcement-pattern-in-services-and-a-consistent-actor-argument).
Written to be pasted into an issue.

## Problem

A service needs to know who is acting so it can check their permissions. Today
it is told in three different ways:

| Shape                                            | Where                             | Example                                                                                               |
| ------------------------------------------------ | --------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `user_id: uuid.UUID`, second parameter           | most project services             | `respondent_service.update_respondent(uow, user_id, assembly_id, ...)`                                |
| `current_user: User`, last parameter             | team management in `user_service` | `grant_user_assembly_role(uow, user_id, assembly_id, role, current_user)`                             |
| `admin_user_id: uuid.UUID` or `admin_user: User` | site-admin services               | `get_user_by_id(uow, user_id, admin_user_id)`, `two_factor_service._clear_2fa(uow, user, admin_user)` |

The worst of it is that **`user_id` means two different people**. In the
project services it is the actor. In `grant_user_assembly_role`,
`change_user_assembly_role`, `revoke_user_assembly_role` and `get_user_by_id`
it is the _target_ — the person being added, changed or looked up — and the
actor is another parameter.

That matters because the permission decorator binds by parameter name (once
the 718 Phase 0 fix lands). `grant_user_assembly_role(uow, user_id,
assembly_id, ...)` has exactly the names the decorator looks for, so decorating
it would check the _target's_ permissions, not the actor's, and look correct
while doing it.

There is a related ordering inconsistency. Eight functions in
`assembly_service.py` take `(uow, assembly_id, user_id, ...)`, the opposite
way round to every other project service: `update_assembly`,
`update_assembly_reporting_changes`, `get_assembly_with_permissions`,
`archive_assembly`, `unarchive_assembly`, `add_assembly_gsheet`,
`update_assembly_gsheet` and `get_assembly_gsheet`. Between them they have
about 45 call sites in `src/` and 70 in `tests/`, mostly positional. Since 718
Phase 0 the permission decorator reads its arguments by name, so the order no
longer matters to it; it was left alone there because swapping two UUID
arguments at a hundred positional call sites is a large, error-prone diff for
no change in behaviour. If this note's options are taken up, reorder them in
the same sweep, ideally switching the callers to keyword arguments as they go.

## Options

1. **Name the actor `actor_id` everywhere** (`uow, actor_id, assembly_id, ...`),
   and the decorator binds `actor_id`. The target keeps `user_id`. Unambiguous,
   greppable, and the decorator cannot pick up a target by accident. Touches
   every service signature and every call site — a large but mechanical diff.
2. **Keep `user_id` as the actor, rename targets** (`target_user_id`,
   `member_user_id`) in the handful of `user_service` functions where it means
   someone else. Much smaller diff; leaves the convention implicit.
3. **Let the decorator take the parameter name**:
   `@require_project_permission(P.MANAGE_TEAM, actor="current_user")`. No
   renames, but every reader has to check the argument, and services passing a
   `User` would need the decorator to accept either an id or an object.
4. **Leave it**, and rely on the decorator only being used where `user_id` is
   the actor, plus review.

Option 2 looks like the best value: it removes the one genuinely dangerous
ambiguity for a small diff. Option 1 is the tidiest end state if a wider sweep
is ever wanted.

## Also worth deciding at the same time

Whether services take the actor as an id (and load it) or as a `User` (already
loaded by the route). Ids are the majority and keep the service in charge of
loading inside its own transaction; the `User`-taking functions are all in
`user_service`.
