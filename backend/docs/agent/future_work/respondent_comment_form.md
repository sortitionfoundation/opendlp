# Let project members add a comment to a respondent

Decided while planning ticket 718 (fine-grained permissions), and left for a
future epic: see [Q6 and Q16 in the 718 plan](../718-permissions/plan.md#decisions).
Written to be pasted into an issue.

## Where things stand

- `respondent_service.add_respondent_comment` exists and is unit tested, but
  **no route calls it** and the respondent page has no form for it.
- Comments are written today only as a side effect of a change: editing a
  respondent and changing their status both require one. Confirmation callers
  can do both, so they already leave notes — but only when they change
  something.
- Once ticket 718 Phase 2 lands, `COMMENT_ON_RESPONDENTS` is granted to
  project managers **and confirmation callers** (and admins). So the permission
  is in place; this is a UI change.

## What is wanted

A confirmation caller on the phone, or a project manager, can leave a note on
a respondent without changing anything else — "asked to be called back after
6pm", "prefers email".

## Sketch

- A short "Add a comment" form in the comments section of the respondent page
  (`templates/backoffice/assembly_view_respondent.html`), shown only when the
  route's `project_perms` contains `ProjectPermission.COMMENT_ON_RESPONDENTS`.
- A POST route in `entrypoints/blueprints/respondents.py` calling
  `add_respondent_comment`, redirecting back to the respondent page.
- The comment appears in the existing comments table. It is stored with
  `RespondentAction.NONE`, which the template labels "—"; a "Comment" label
  might read better.
- Load the `ui-components` skill first (form, accessibility, CSP).

## Things to decide then

- Can comments be edited or deleted, and by whom? The
  [activity log plan](../922-activity-log/plan.md) asks the same question for
  project-level comments (its Q11) — answer them together.
- Comments may hold personal data (they are free text about a person). Check
  that erasing a respondent blanks their comments before shipping — see
  [personal-data.md](../../personal-data.md).
- Should a read-only (all data) member be able to comment? Under 718 they
  cannot; revisit only if asked.

## Tests

Service: already covered. Route: allowed for manager and caller, 403 for
read-only. BDD: a caller adds a comment and sees it in the list.
