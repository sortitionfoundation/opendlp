# 705 - Clone a project from the web UI

Status: implemented - the service changes, the CLI's `--type`, the web form and
the docs are in; see [As built](#as-built) for where they differ from the plan below.
Builds on the clone service from
[1282-clone-cli](../history/1282-clone-cli/plan.md) and on project types (1456).
The screens follow the Figma frames linked on the story (not final); the form
below is the behaviour they need to carry.

## Goal

Anyone who can create a project can make a copy of a project they can see, from
the project's page, choosing what the copy is (live, template, or demo or
training) and which parts come with it. The copying itself stays in
`assembly_clone_service.clone_assembly`; the web form collects the same options
the CLI does and calls it.

## What changes since the CLI plan

Two things arrived after the clone service was written.

### Project types

A clone is created with `create_assembly`'s default type, Live, whatever it is
for. With types, the copy's type decides what it may hold:

- a template never holds respondents (1456 refuses them everywhere else);
- a live project's respondents are real people, so a clone should not mix
  demo respondents into one;
- a demo or training project is where cloned respondents belong.

### Feedback on what to copy (30 Nov)

- Do not copy the framing question, the dates, or the number to select.
- Do copy the auto-reply name and email (reply-to).

The service does the opposite on both: it always copies the first three, and
always blanks reply-to, so that emails from a demo never invite replies to the
real organiser. Both points hold for a real project made from a template, and
the reply-to reason holds for a demo. So the copy's type decides.

## The rules by type of the copy

| The copy is            | Respondents                          | Reply-to (project and email templates) | Framing question, first date, number to select |
| ---------------------- | ------------------------------------ | --------------------------------------- | ---------------------------------------------- |
| Live                   | never                                | copied                                  | left blank, to fill in                         |
| Template               | never                                | copied                                  | left blank                                     |
| Demo or training       | allowed, with the confirmation       | blanked                                 | copied (a demo wants a ready project)          |

- The default type: Live when the source is a template (the main use: start a
  real project from a template), otherwise the source's own type.
- Respondents keep every guard the service has (the questions must come too,
  `confirm_no_personal_data`), plus: only into a demo or training copy.
- Registration pages are cloned in TEST, as now, whatever the type.

## Service changes

In `assembly_clone_service.py`:

1. `CloneOptions.project_type: ProjectType = ProjectType.LIVE`, passed to
   `create_assembly`.
2. `validate_clone_options`: respondents only when `project_type` is DUMMY
   (a new message in `InvalidCloneOptions`).
3. Reply-to: copied on the project and on its email templates unless the copy
   is a demo or training project.
4. Framing question, first date and number to select: copied only for a demo
   or training copy; blank otherwise.
5. Title: the web route passes a translated "%(title)s (copy)" in, as the CLI
   plan says a web UI should; the service's English fallback stays for the CLI.

The CLI gains `--type live|template|demo` (default as above). Hamish's tests
are extended for each type rather than changed.

## The web UI

- A "Clone project" action on the project's page, for users with the
  create-project permission who can see the project. Google Sheets projects
  show it disabled, with the reason.
- The form:
  - the copy's type (as above, with its default);
  - the title, pre-filled with the first free "(copy)" title;
  - the parts: targets, registration questions, registration pages (on by
    default), team (off), respondents (off, offered only for a demo or training
    copy), keeping respondent statuses (only with respondents);
  - the dependency rules shown as the form changes (a part that needs another
    switches with it), and enforced by the service whatever the form sends;
  - with respondents: the count to be copied and the "no real personal data"
    confirmation.
- On success: the new project's page, with a message naming what was copied.
  On a refusal (title taken, invalid options, Google Sheets): the form again,
  with the service's message.

## Tests

- Unit: the type rules in `validate_clone_options`; reply-to and the three
  fields by type.
- Integration: a clone into each type from a populated source.
- Component: the action's visibility (organiser, admin, no permission, Google
  Sheets), the form's defaults by source type, a successful clone, each
  refusal shown on the form.
- E2E: the CLI's `--type`.

## Docs

- `docs/cli.md` (`--type`), the clone workflow explainer (types, and the parts
  that now depend on them), `docs/personal-data.md` (respondents only into demo
  or training copies).

## Open questions

- The Figma frames are not final; the entry point and the form's layout follow
  them once they are.

## As built

Where the implementation differs from the plan above, and why:

- **`CloneOptions.project_type` is `ProjectType | None`, default `None`**, not
  `ProjectType.LIVE`. `None` takes the default rule (`default_clone_type`: Live
  from a template, otherwise the source's type), so a caller that says nothing
  - the CLI without `--type`, older tests - gets the rule rather than Live.
- **It replaces `as_template`** from 1456. The CLI keeps `--as-template` as a
  hidden alias for `--type template`, refused together with another `--type`.
- **A demo or training project is never saved as a template**, the rule 1456
  set, kept: the form does not offer Template for a demo, and the service
  refuses it.
- **Respondents**: 1456 replaced `confirm_no_personal_data` with "only out of
  a demo or training project". Both that and "only into one" now hold in the
  service. The personal data confirmation lives in the web form (a required
  box once respondents are ticked, beside the count) and in the CLI's prompt.
- **The title**: `clone_assembly` and `choose_clone_title` take a `copy_title`
  builder; the web route passes `translated_copy_title` ("%(title)s (copy)",
  "%(title)s (copy %(number)d)"), the CLI keeps `english_copy_title`.
  `suggest_clone_title` gives the form its pre-filled title.
- **The form is a page**, `/backoffice/project/<id>/clone`, reached from a
  "Clone project" button in the project details page's header, rather than a
  dialog: the layout is kept simple until the Figma frames are final. Its rules
  (`entrypoints/clone_project_form.py`) are redrawn over htmx as a type or part
  changes: the changed field is named by `HX-Trigger-Name`, so ticking the
  registration pages or the respondents ticks the questions, and unticking the
  questions unticks both. Without JavaScript the form still posts, and the
  service's refusal comes back on it.
- **Respondents offered** only when the source and the chosen type are both
  demo or training and the user may see the respondents
  (`VIEW_RESPONDENTS`). Otherwise posted respondents are dropped, not refused,
  since the form never offered them.
- **Translations**: Hungarian proposals for the new strings, marked fuzzy for
  review.
