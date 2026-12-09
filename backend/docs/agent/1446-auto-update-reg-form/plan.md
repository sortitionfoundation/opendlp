# 1446 - Keep the registration form HTML in step with the questions

Status: **implemented** (2026-12-07) on branch `1446-auto-update-reg-form`. Three rounds of
questions are answered and folded in - see [Decisions](#decisions). No open
questions.

## The ask

- On step 3 of the registration page editor ("Form") there is a switch,
  **"Automatically generate the form from the questions"**. It is on by
  default for new registration pages.
- While it is on, the form HTML is not shown and nothing else on the step can be
  chosen. The organiser sees the result on "Preview and publish".
- Whenever the questions (or anything else in the questions list) change, the
  form HTML of every page with the switch on is regenerated. This uses the
  domain events system.
- The generated HTML is the accessible (GOV.UK) flavour, or the plain flavour
  when the page's intro style is "Plain".
- Turning the switch off shows the HTML and the Edit button, as today.
- Turning it back on after the HTML was edited opens a dialog warning that the
  edits will be lost, with **"Keep HTML as it is"** and **"Discard edits and
  regenerate HTML"**.

## Decisions

From the three rounds of review.

| #   | Question                                        | Decision |
| --- | ----------------------------------------------- | -------- |
| D1  | Names                                           | Field `auto_generate_form`, event `RegistrationQuestionsChanged`, switch label "Automatically generate the form from the questions". |
| D2  | Existing pages                                  | Switch off. Organisers who want it turn it on themselves. No data migration, no CLI command. |
| D3  | Store and regenerate on an event, or render on the fly | Store and regenerate on an event. |
| D4  | What counts as "edits have been made"           | The stored HTML differs from what the generator would produce now. No extra column. |
| D5  | "Keep HTML as it is"                            | Means cancel: the switch stays off, the HTML is untouched. |
| D6  | Activity log for automatic regeneration         | None. Only switching on and off is logged. |
| D7  | "Fill with accessible/plain HTML" buttons       | Removed. "Show Form Skeleton" stays - it is how an organiser with a hand-edited form copies the markup for a newly added question. |
| D8  | A generated form with no questions              | Warn, do not block publishing. |
| D9  | Form HTML size limit on generated HTML          | Not applied. |
| D10 | Question edits change PUBLISHED pages at once   | Yes, and the questions list warns that changes go live on N pages. |
| D11 | Language of the generated words                 | Today's behaviour on this branch; options written up in [`future_work/generated_form_language.md`](../future_work/generated_form_language.md). |
| D12 | Where turning the switch off lands              | The read-only Form step, with the Edit button. |
| D13 | Where the switch shows                          | The Form step, and an indicator on the questions list. Not on the pages list. |
| D14 | How the event is recorded                       | Call sites record the event; stamping `questions_updated_at` becomes one of its handlers (see [The event](#the-event)). |
| D15 | Safety net for staleness                        | Regenerate an auto page's form when it is published or reopened. |
| D16 | Enforcing the event rule                        | No `just check` checker. A bullet in the `sf-code-review` skill instead (see [Documentation](#documentation)). |
| D17 | Questions-list messages                         | Chewie's wording, with a "the registration page" form when the project has one page. The info line is shown when no page that follows the questions is published. |
| D18 | Naming pages in the questions-list messages     | No - a count only, with a link to the Registration tab. |

## What is there today

- **Where the form lives.** `RegistrationPageHtml` (`domain/registration_page.py`)
  holds `form_html`, `intro_html`, `content_style` (`ContentStyle.GOVUK` /
  `PLAIN`, labelled "Accessible (recommended)" / "Plain — bring your own styles",
  chosen on the Intro step) and `form_updated_at`. One per registration page,
  in `registration_page_html_sources`.
- **The generators.** `generate_starter_form_html` (plain) and
  `generate_starter_form_html_govuk` (accessible) build the form from the
  assembly's `RespondentFieldDefinition`s and `RegistrationContentBlock`s, in
  list order, skipping fields that are `on_registration_page == NO` (which
  includes every derived field).
- **Filling an empty form.** A new page starts with an empty `form_html`. The
  Form step shows "Fill with accessible HTML" / "Fill with plain HTML" buttons
  while it is empty; they post `fill_form=govuk|plain` to the save route, which
  calls `fill_empty_registration_form_html`. (Removed by this plan - D7.)
- **The "form is behind" warning.** Every write to the questions or the blocks
  calls `form_order.record_questions_changed(uow, assembly_id)`, which stamps
  `assembly.questions_updated_at`. The view compares that with
  `html.form_updated_at` and shows a warning on the Form step when the
  questions changed after the form was saved. Every call site calls it *after*
  making its change, which matters now that a handler will read the questions.
  The call sites (18 of them):
  - `respondent_field_schema_service`: `populate_schema_from_headers`,
    `initialise_empty_schema`, `add_field`, `update_field`,
    `guess_field_types` (only when something changed), `add_choice_option`,
    `update_choice_option`, `remove_choice_option`, `reorder_form_items`,
    `move_form_item` (only when the item moved), `add_content_block`,
    `update_content_block`, `delete_content_block`, `delete_field`,
    `apply_reconciliation`.
  - `target_source_service`: the two functions that add a question for a
    target category, and the one that resyncs a linked question's options.
  - Not called by the derived-field functions, correctly: derived fields are
    never on the registration page.
- **`RespondentSchemaChanged`** is not a fit for this: content-block writes do
  not record it (and the auto-export should not run for them), and it is
  recorded for derived-field changes that never reach the form.
- **A switch that saves itself.** The "allow several registration pages"
  switch (commit `69b8097e`) uses the `submitOnChange` Alpine component with a
  `<noscript>` submit button. The Form step switch follows it.

## Design

### Domain

- `RegistrationPageHtml` gains `auto_generate_form: bool`. Constructor default
  `False`, so code that builds one without saying so (old rows, tests) gets
  today's behaviour; `create_registration_page` passes `True`.
- Methods on `RegistrationPageHtml`:
  - `set_auto_generate_form(on: bool)`.
  - `regenerate_form(fields, blocks) -> bool` - builds the HTML in this page's
    `content_style` and stores it through `update_html`, so `form_updated_at`
    moves. Does nothing and returns `False` when the HTML would not change.
  - `form_differs_from_generated(fields, blocks) -> bool` - whether turning
    the switch on would lose anything (D4).
- A domain function `generate_form_html(style, fields, blocks)` picks the plain
  or accessible generator. `regenerate_form`, `form_differs_from_generated`
  and `generate_starter_form_html_variants` (the skeleton) all use it, so one
  place maps style → generator.
- A domain helper `form_has_questions(fields)` - whether any field is on the
  registration page - for the D8 warning.

### The event

New event in `domain/events.py`:

```python
@dataclass(frozen=True)
class RegistrationQuestionsChanged(Event):
    """The questions on an assembly's registration form, or the headings and text among them, changed."""

    assembly_id: uuid.UUID
```

Per D14, the 18 call sites listed above change from
`record_questions_changed(uow, assembly_id)` to
`uow.record(events.RegistrationQuestionsChanged(assembly_id))`, and two
handlers run, in this order:

1. **`form_order.mark_questions_changed(event, uow)`** - today's
   `record_questions_changed`, reshaped as a handler: it stamps
   `assembly.questions_updated_at`. The function is renamed because it no
   longer records anything; its docstring keeps the reason it lives on the
   assembly (a deleted row leaves nothing to compare against).
2. **`registration_form_sync.regenerate_generated_forms(event, uow)`** - see
   below.

The order matters slightly: stamping first then regenerating leaves
`form_updated_at >= questions_updated_at`, so the "form is behind" warning
stays quiet for a regenerated page. (It is hidden for pages with the switch
on anyway, so the other order would only be untidy, not wrong.)

What this changes beyond the new feature:

- **Unit tests that use `FakeUnitOfWork` stop seeing the stamp**, since it
  runs no handlers. `TestQuestionsUpdatedAt` in
  `tests/unit/test_form_items_service.py` changes to assert the event is in
  `uow.events`, and a new unit test covers `mark_questions_changed` itself.
  The integration and e2e tests that check `questions_updated_at` use the real
  handlers and should pass unchanged.
- **The rule moves from a helper to an event.** `AGENTS.md`'s Events section
  already says "a new function that changes the respondent fields must record
  `RespondentSchemaChanged`"; it gains "a new function that changes the
  questions or the headings and text among them must record
  `RegistrationQuestionsChanged`". `docs/registration-questions-list.md`
  says the same where it lists what reads the list.
- Content-block writes now record an event where before they recorded none.
  Only the two handlers above react to it, so nothing else changes for them.

### The regeneration handler

- In a small new module, `service_layer/registration_form_sync.py`, rather
  than `registration_page_service`, which is already ~1100 lines. Registered
  in `handlers.build_event_handlers`.
- It loads the assembly's pages and their HTML sources; if any has
  `auto_generate_form` on, it loads the fields and blocks once and calls
  `regenerate_form` on each of those sources.
- Runs inside the caller's transaction, so the regenerated form commits or
  rolls back with the question change. No I/O outside the database, so no
  `after_commit`.
- No size check (D9) and no activity entry (D6).
- **Repeated events in one request.** A request that records the event more
  than once (e.g. populate schema, then guess types) regenerates more than
  once. The handler is idempotent, and the session autoflushes before the
  handler queries, so each run sees the changes so far and the last one wins.
  Cheap with a handful of pages and a few dozen questions; not worth
  deduplicating unless profiling says otherwise.

### Style changes

Changing the intro style (Plain ↔ Accessible) on the Intro step regenerates a
page whose switch is on. That is one page in one service call
(`update_registration_page_intro_html`), so it is a direct call to
`regenerate_form`, not an event - nothing else needs to react to it.

### Service functions

- **`set_auto_generate_form(uow, user_id, page_id, on: bool) -> RegistrationPageHtml`**
  in `registration_page_service`.
  - Permission as for other page edits (`_load_manageable_page`). Like the
    other page edits, the service does not refuse a CLOSED page - only the UI
    does, by disabling the switch. (The first draft said "refuses a CLOSED
    page as other edits do"; on reading the code, they don't.)
  - On → regenerate at once (the "discard edits and regenerate" path).
    Off → only clear the flag; the generated HTML is the starting point for
    editing.
  - `page.record_edit(...)` with "Form now generated from the questions" /
    "Form now edited by hand".
- **`create_registration_page`** sets `auto_generate_form=True` and generates
  the form straight away, so a new page has a form from the moment it exists.
- **`duplicate_registration_page`** and **`assembly_clone_service`** copy the
  flag. The clone copies the questions too, so the copied HTML is already
  right.
- **`update_registration_page_html`** refuses while the switch is on, with a
  `ValueError` ("Turn off automatic generation to edit the form HTML"). The
  UI does not offer it then, but a stale tab could post, and the next question
  edit would silently throw its HTML away.
- **Removed** (D7): `fill_empty_registration_form_html`, the `fill_form`
  handling in `_apply_posted_html`, `_posted_fill_style`, the two Fill buttons,
  and their tests. An organiser who turns the switch off and empties the
  textarea has "Show Form Skeleton" and its "Replace the form" button.
  `generate_starter_form_html` (the single-flavour service function) stays:
  the dev service-docs page still calls it.
- **`publish_registration_page`** and **`reopen_registration_page`**
  regenerate the form first when the switch is on (D15), before the readiness
  check. A direct call, not an event. It means a page cannot go live with a
  form left behind by a concurrent-edit race or a write that forgot the
  event. A plain "Save and Republish" on another step is not a publish and
  does not regenerate; the next question edit or publish does.
- **For the questions list (D10, D13, D17):**
  `generated_form_pages(uow, user_id, assembly_id) -> GeneratedFormPages`, a
  small frozen dataclass with `pages_total` (every registration page of the
  project), `following` (pages with the switch on) and `published_following`
  (those of them that are PUBLISHED). `pages_total` picks between the "the
  registration page" and the counted wording. Permission: whatever the
  questions list already requires, since the counts reveal nothing it does not
  already let the viewer reach.

### Persistence and migration

- New column `registration_page_html_sources.auto_generate_form`, Boolean,
  `NOT NULL`, `server_default=false()`. A NOT NULL column **with** a server
  default is backwards compatible (old code never names it, and its inserts
  get `false`), so this is a normal release, no `update-with-downtime`.
- Existing pages keep `false` (D2).
- Mapping in `adapters/orm.py`. No new table, so no change to the two
  delete-all-test-data functions.

### UI - the Form step (`_step_form.html`)

Built with the `ui-components` skill loaded.

- At the top of the card: the `switch` macro (as on the pages list), in its own
  small form posting to a new route
  `POST /project/<id>/registration/<slug>/form-auto-generate`, which redirects
  to the read-only Form step (D12). Hint under it: "The form is rebuilt
  whenever the questions change. Turn this off to edit the HTML yourself."
- **Switch on**: no textarea, no Edit button, no "questions have changed"
  warning, no skeleton. Instead: "This form is generated from the questions in
  the %(style)s style." with links to Preview and publish, to the questions
  list, and to the Intro step (where the style is chosen).
  If the form has no questions (D8), a warning: "The form has no questions
  yet. Add them on the questions list." The same warning on the Preview step.
  It is not a readiness problem, so publishing still works.
- **Switch off**: today's step without the Fill buttons - textarea, Edit,
  "Show Form Skeleton" while editing, the "questions have changed" warning.
- **Turning it on** when the HTML differs from the generated HTML: the switch
  opens a confirmation dialog instead of submitting. "Keep HTML as it is"
  closes it and puts the switch back to off (D5); "Discard edits and
  regenerate HTML" submits. Uses the confirm-dialog pattern already in
  `_modals.html` (as for "Replace the form"). The server passes
  `form_has_edits` to the template.
- **Turning it off** submits straight away, no dialog.
- **While editing** (`?edit=1`): the switch is disabled, like the step
  navigation, so the two save paths cannot cross.
- **CLOSED page**: switch shown, disabled.
- **Without JavaScript** the noscript button submits with no dialog. The
  backoffice needs JavaScript throughout, so this is a fallback, not a path
  we design for.
- JS: a small component - an option on `submitOnChange`, or a sibling
  `confirmBeforeSubmit` - that opens the dialog when switching on with edits,
  and submits otherwise. Vitest test alongside.
- **Preview step**: renders the stored HTML as now; gains the no-questions
  warning.

### UI - the questions list (D10, D13)

On the questions list (`templates/backoffice/respondent_field_schema/view.html`),
when at least one registration page follows the questions. Wording is
Chewie's (D17).

| Situation | Variant | Message |
| --- | --- | --- |
| One page in the project; it follows the questions and is PUBLISHED | warning | "Changes here go live immediately on the published registration page. Form HTML is generated from these questions." |
| One page in the project; it follows the questions and is not published | info | "The registration page is generated from these questions and it will update when you change them." |
| Several pages; at least one that follows the questions is PUBLISHED | warning | "Changes here go live immediately on %(num)d published registration page(s). Form HTML is generated from these questions." - `ngettext` on `published_following` |
| Several pages; some follow the questions, none of those is PUBLISHED | info | "%(num)d registration page(s) are generated from these questions, and update when you change them." - `ngettext` on `following` |

- "One page" means the project has exactly one registration page
  (`pages_total == 1`), not one that follows the questions: with several
  pages, "the registration page" would not say which.
- The singular forms of the two `ngettext` strings ("…on 1 published
  registration page…", "1 registration page is generated…, and updates…")
  are written out in full as their own msgids, so translators see both.
- When some pages that follow the questions are published and others are
  not, only the warning shows - it is the one that matters.
- Either message gives a count, not the pages' names, and links to the
  Registration tab, where the list shows them all (D18).
- Nothing is shown when no page follows the questions.

### Documentation

- `docs/architecture.md` - the events section describes the auto-export as
  the only use; it gains `RegistrationQuestionsChanged` and its two handlers.
- `docs/registration-questions-list.md` - the event rule, and the generated
  form under "what reads it".
- `AGENTS.md` - the Events rule above.
- The in-app service docs for registration
  (`templates/backoffice/service_docs/_registration.html` and
  `src/js/components/service-docs/registration.js`) - describe the switch, and
  drop the Fill buttons.
- `docs/agent/future_work/generated_form_language.md` - written with this plan
  (D11).
- `.claude/skills/sf-code-review/SKILL.md` (D16) - a new "Things to Check"
  bullet. The skill already says "review `docs/architecture.md`", but a
  missing `uow.record(...)` is silent - nothing errors, an export or a form
  just goes stale - which is the kind of thing the skill spells out
  elsewhere. Proposed text:

  > Does the branch add or change a function that creates, changes or deletes
  > respondents, changes the respondent fields, or changes the registration
  > questions or the headings and text among them? It must record
  > `RespondentsChanged`, `RespondentSchemaChanged` or
  > `RegistrationQuestionsChanged` respectively (often more than one). Nothing
  > fails when one is missing: the Google Sheets export or a generated
  > registration form just goes stale. See "Domain events and after-commit
  > side effects" in `docs/architecture.md`.

## Alternatives considered

**Render the generated form on the fly** (the thank-you page's pattern: keep
the flag, build the form at render time, leave `form_html` as the organiser's
own HTML). Nothing could go stale and no event would be needed, but the
"edits will be lost" dialog would have nothing to warn about, and a generator
change would alter live forms on deploy. Rejected in favour of the event
(D3).

**Keep `record_questions_changed` and record the event from inside it.** No
call-site churn, but a helper that both stamps a timestamp and records an
event hides the event from anyone reading the call site. Rejected (D14).

## Risks

- **A published page changes the moment a question changes** - including a
  half-finished edit, e.g. a new required question with no options yet. That
  is the point of the feature; the questions-list warning (D10) is the
  mitigation.
- **Concurrent question edits.** Two requests editing questions at once can
  each regenerate from a view that lacks the other's change; the later commit
  wins with a form missing the earlier change. Rare (two organisers editing
  the same project's questions within the same moment), and the next question
  edit fixes it, as does publishing (D15).
- **Language of the generated words.** As today: "Day", "Month", "Year"… come
  out in the locale of whoever triggered the regeneration; "Register" and
  "— Please choose —" are English. With the switch on the organiser cannot fix
  them by hand. Deferred to future work (D11).
- **A forgotten event.** A future function that changes the questions without
  recording the event leaves auto pages stale with no symptom until someone
  looks. Mitigated by the AGENTS.md rule, the `sf-code-review` bullet (D16),
  and regenerating on publish (D15).

## Open questions

None. The plan is ready to implement once you're happy with it.

## Tests

Per the house rules, all three levels:

- **Unit** (`tests/unit/`)
  - `RegistrationPageHtml`: `regenerate_form` uses the generator for its
    `content_style`, moves `form_updated_at`, returns `False` and leaves
    `form_updated_at` alone when nothing changed; `form_differs_from_generated`;
    `form_has_questions`.
  - Each of the 18 call sites records `RegistrationQuestionsChanged` (assert on
    `uow.events`), replacing the `questions_updated_at` assertions in
    `TestQuestionsUpdatedAt`; `move_form_item` and `guess_field_types` record
    nothing when nothing changed.
  - `mark_questions_changed` stamps the assembly.
  - `regenerate_generated_forms` with `FakeUnitOfWork`: regenerates only pages
    with the switch on, each in its own style; leaves others alone; does
    nothing when no page has the switch on.
  - `build_event_handlers` lists the two handlers for the event, stamp first.
  - `set_auto_generate_form`: on regenerates, off leaves the HTML, both
    logged, a no-op logs nothing, permission refused.
  - `update_registration_page_html` refused while the switch is on.
  - `create_registration_page` starts with the switch on and a generated form;
    duplicate and clone copy the flag.
  - Intro style change regenerates an auto page and leaves a manual one.
  - `generated_form_pages` counts.
  - Publishing and reopening regenerate an auto page's form before the
    readiness check, and leave a manual page's form alone.
- **Integration** (`tests/integration/`, real DB and real handlers)
  - Editing a question, and adding a content block, through the service in a
    real UnitOfWork updates the stored form HTML of an auto page and not of a
    manual one; a rolled-back edit leaves the form alone.
  - ORM round-trip of the new column; the migration upgrades and downgrades.
- **Component / e2e** (Flask test client)
  - Form step with the switch on hides the textarea and Edit and shows the
    style; off shows them; no Fill buttons either way.
  - No-questions warning on the Form and Preview steps.
  - The switch route turns it on and off, flashes, lands on the read-only Form
    step; refused on a CLOSED page.
  - `form_has_edits` reaches the template.
  - Questions list: each of the four rows of the message table, the
    mixed published/test case (warning only), and nothing when no page
    follows the questions.
- **JS** (vitest) - the confirm-before-submit component: submits at once when
  switching off or when there are no edits; otherwise opens the dialog; "keep"
  restores the switch; "discard" submits.
- **BDD** - one scenario: new page → add a question → preview shows it; turn
  the switch off, edit the HTML, turn it on → dialog → keep → still off;
  turn it on → discard → HTML regenerated.

## Implementation order

1. [x] Domain: flag, `generate_form_html`, `regenerate_form`,
   `form_differs_from_generated`, `form_has_questions`; unit tests.
2. [x] ORM column + Alembic migration (autogenerate); integration round-trip.
3. [x] The event; call sites switched to record it; `mark_questions_changed` and
   the registry; `TestQuestionsUpdatedAt` reworked. The app behaves exactly as
   before at the end of this step - a good commit boundary.
4. [x] `registration_form_sync` handler + registration; unit and integration tests.
5. [x] Services: create/duplicate/clone, `set_auto_generate_form`, intro style
   change, refusal in `update_registration_page_html`, regeneration on
   publish/reopen, `generated_form_pages`; remove the Fill path.
6. [x] Route, Form step template, JS component and dialog, Preview warning,
   questions-list indicator; component and vitest tests; catalogues via
   `translate-catalogues`.
7. [x] BDD scenario. Docs, including the `sf-code-review` bullet.
