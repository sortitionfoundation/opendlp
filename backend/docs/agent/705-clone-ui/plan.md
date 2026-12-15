# 705 - Clone a project from the web UI

Status: implemented - the Clone project button, the clone page and the clone
service's title helpers are in. Builds on the clone service from
[1282-clone-cli](../history/1282-clone-cli/plan.md).

## Goal

Anyone who can create a project can make a copy of a project they can see, from
the project's page, choosing which parts come with it. The copying itself stays
in `assembly_clone_service.clone_assembly`; the web form collects the same
options the CLI does and calls it. The service's rules hold whichever way a
request arrives.

## The Clone project button

- In the header of the project details page (`assembly_details.html`, the
  `page_header` actions).
- Shown to users holding `GlobalPermission.CREATE_PROJECT`. The route also
  needs `VIEW_PROJECT` on the source.
- A Google Sheets project cannot be cloned (the service raises
  `CannotCloneGSheetAssembly`). Its button is shown disabled, with the reason
  beside it: "A project that uses a Google Sheet cannot be cloned". A direct
  visit to its clone page goes back to the project's page with the same reason.

## The clone page

`GET/POST /backoffice/project/<id>/clone` (`project_details.clone_project`).
The form is a page rather than a dialog, until the design for it is final.

- **The copy's title**, pre-filled with the first free "(copy)" title in the
  user's language. Left blank, the service picks the first free one.
- **What to copy**, with the defaults of `CloneOptions`:

  | Part                   | Default | Needs                       |
  | ---------------------- | ------- | --------------------------- |
  | Targets                | on      |                             |
  | Registration questions | on      |                             |
  | Registration pages     | on      | the registration questions  |
  | Team members           | off     |                             |
  | Respondents            | off     | the registration questions  |
  | Keep their statuses    | off     | the respondents             |

  Registration pages come with their images, documents and emails, start in
  test and get new links. The selection settings always come with the copy;
  selection history, emails sent and the Google Sheets export never do.
- **The rules between parts** live in `entrypoints/clone_project_form.py`
  (pure, so they are tested without a request). Each box redraws the form over
  htmx as it changes; the changed field is named by `HX-Trigger-Name`, so
  ticking the registration pages or the respondents ticks the questions, and
  unticking the questions unticks both. Without JavaScript the form still
  posts, and the service's refusal comes back on it.
- **On success**: the copy's page, with a message naming what was copied
  ("Project cloned. Copied: 4 targets, 12 registration questions.").
- **On a refusal** - the title taken, parts that do not fit together, a
  missing confirmation - the page again with the reason (422).

## Respondents

Cloning respondents copies whatever personal data they hold, so it is for
made-up respondents only, for training or a demo.

- Offered only to a user holding `ProjectPermission.VIEW_RESPONDENTS` on the
  source, and only when it has respondents; the count to be copied is shown.
  When they are not offered, posted respondents are dropped rather than
  refused, since the form never showed them.
- Ticking them shows a warning: "Respondents may be real people, and copying
  them copies their personal data. Only clone respondents that are made up, for
  training or a demo."
- Below it, a required "These respondents contain no real personal data" box.
  It is passed to the service as `CloneOptions.confirm_no_personal_data`. The
  route answers 422 without it, and `validate_clone_options` refuses the same
  request on its own, as it does for the CLI.
- "Keep their statuses" is offered with them; otherwise everyone goes back in
  the pool, apart from test submissions.

## What the clone service copies by default

Unchanged from the CLI plan:

- The framing question, the first assembly date and the number to select (panel
  size) are copied.
- The reply-to name and email are never copied, on the project or on its email
  templates, so emails from a copy never invite replies to the source's
  organiser.

## Service changes

In `assembly_clone_service.py`, for the translated title only:

- `english_copy_title(source_title, number)`: "<title> (copy)", then
  "<title> (copy 2)" and on, as before.
- `CopyTitle`, a builder of the Nth copy title. `choose_clone_title` and
  `clone_assembly` take an optional `copy_title`; the web route passes
  `translated_copy_title` ("%(title)s (copy)", "%(title)s (copy %(number)d)"),
  the CLI keeps the English default.
- `suggest_clone_title` gives the form its pre-filled title: the first copy
  title the title rule allows, or "" when every one up to `MAX_COPY_NUMBER` is
  taken.

## Out of scope

- The CLI (`opendlp projects clone`) is unchanged.

## Tests

- Component (`tests/component/test_clone_project.py`): the button's visibility
  (admin, organiser on the team, user who cannot create projects, Google Sheets
  project), the form's defaults, respondents offered or not by permission and
  count, the htmx redraw rules, the warning and confirmation, a clone (title,
  copy title, question/date/panel size kept, respondents, team) and each
  refusal.
- Unit (`tests/unit/test_clone_project_form.py`): reading the form, the rules
  between parts, the options passed to the service, the copied summary.
- Unit (`tests/unit/test_assembly_clone_service.py`): translated copy titles
  and `suggest_clone_title`.

## Docs

- `docs/personal-data.md` describes the web route beside the CLI's respondents
  guard.
- Hungarian proposals for the new strings, marked fuzzy for review.
