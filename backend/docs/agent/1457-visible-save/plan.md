# 1457 - Keep the save button visible in the registration page editor

Status: **slice 1 implemented** on branch `1457-visible-save`. Slice 2 (drafts in the
server-side session) and the draft-aware preview are designed here, not built.

Part of 1140, "Refine registration page user flow".

## The ask

- Save and the other editing controls stay in view, whatever the length of the step.
- Once Edit is clicked, edit mode stays on while moving between the six steps.
- The stepper can be used while editing.
- Edits made on several steps reach the real page only when the author saves, and are
  dropped when they close and discard. The draft is kept in the server-side session.

The approved design is the "Registration page" flow frame in Figma (read-only, edit
mode, preview, and the "Discard changes?" dialog):

| State | Footer, left | Footer, right |
| --- | --- | --- |
| Read-only step | ← Back, Next → | **Edit** (primary) |
| Step in edit mode | ← Back, Next → | Save and close, **Save and Next** (primary) |
| Preview and publish | ← Back | Save and close, **Publish** |
| Close (X) with unsaved changes | "Discard changes?" - Discard changes / **Keep editing** | |

Clicking another step in the stepper while editing opens that step in edit mode.
"Save and close" returns to the registration pages list and does not change the page's
status.

## What is there today (before this branch)

Each step is its own page load: `?section=page|intro|form|thank-you|email|preview`, and
`&edit=1` unlocks the fields (`view_registration_page` in
`entrypoints/blueprints/backoffice_registration.py`).

| Step | Form posts to | What it writes, through which service | Notes |
| --- | --- | --- | --- |
| 1 Name and URLs | `.../save`, `step=page` | `rename_registration_page`, `update_registration_page` (slugs) | Slugs locked while published/closed; archived project: URLs only |
| 2 Intro | `.../save`, `step=intro` | `update_registration_page_intro_html` (+ `content_style`) | Rich editor + CodeMirror |
| 3 Form | `.../save`, `step=form` | `update_registration_page_html` | Hidden while the form is generated from the questions; the switch posts to `.../form-auto-generate` and saves at once |
| 4 Thank-you page | `.../save`, `step=thank-you` | `update_thank_you_html` (+ `use_default`), `fill_empty_thank_you_html` | |
| 5 Auto-reply email | `.../email/save` | `update_email_template`, `set_auto_reply_enabled` | `create` sets one up |
| 6 Preview and publish | `.../save`, `action=publish|unpublish|close|reopen` | lifecycle services | iframe of `preview_registration_form`, renders the **saved** HTML |

Each save opens one `uow` in the route and commits at once. On a published page the
button read "Save and Republish": the change is live immediately. Images and documents
(`.../images`, `.../documents`) are saved at once and shared by every page of the project.

While editing, the stepper was rendered as `aria-disabled` spans, Back and Next were
disabled ("Editing in progress — save or cancel to continue"), and Edit / Cancel / Save
sat in the card header, which scrolls out of view on the long intro and form steps.
The unsaved-changes guard (`edit-guard.js` + `registration-edit-guard.js`) kept a dirty
flag, a `beforeunload` backstop and the "Discard changes?" dialog, reached from Cancel,
the close X and Esc.

The server already had a `save_and_next` action (it landed read-only on the next step);
no template offered it.

## Slice 1 - the Figma, without a draft store (implemented)

Shippable alone. No storage, no migration.

1. **One sticky footer for every step**, `templates/backoffice/registration/_step_nav.html`
   (`step_footer`, `step_url`), replacing six copies:
   - left: ← Back and Next →, tertiary links;
   - right, read-only: **Edit** (or "Edit URLs" on an archived project's first step);
   - right, editing: **Save and close** and **Save and Next**. They sit outside the step's
     form and submit it with `form="reg-step-form"`. Save and close posts
     `return_to=list` (the action defaults to `save`) and lands on the pages list; Save and
     Next posts `action=save_and_next` and lands on the next step **in edit mode**;
   - on a published page a hint next to the buttons says saving puts the changes live at
     once (it replaces the "Save and Republish" label), and both buttons point at it with
     `aria-describedby`;
   - the preview step passes its Publish / Unpublish / Close / Re-open controls in as the
     footer's caller block.
   The Edit, Cancel and Save buttons are gone from the card headers. "Show Form Skeleton"
   stays in the form step's header: it is an editing aid, not a save.
2. **Edit stays on.** Every step link carries `&edit=1` while editing - the stepper, Back,
   Next, and the form step's own links. `save_and_next` redirects with `edit=1` (both
   `.../save` and `.../email/save`), and `.../email/save` honours `return_to=list`.
3. **The stepper is usable while editing.** It is no longer disabled.
4. **No silent loss when moving between steps: the existing guard, not save-on-switch.**
   In edit mode `registrationEditGuard` turns on `editGuard`'s `guardLinks`, so any in-app
   link - stepper, Back, Next - asks "Discard changes?" while the step has unsaved edits,
   and goes straight on when it has none. Save-on-switch was not chosen: on a published
   page it would put half-finished edits live with no Save pressed, which is the opposite
   of what drafts are for. Slice 2 replaces the question with keeping the step in the draft.
5. **Per-step unsaved marker.** The stepper macro takes an optional `unsaved_when` Alpine
   expression per item and shows a dot (with "(unsaved changes)" for screen readers) while
   it is true. In slice 1 only the step on screen can be dirty, so it gets
   `unsaved_when: "editDirty"`. Slice 2 passes `"true"` for every step with draft fields.
6. **The auto-generate switch works in edit mode.** It used to be locked whenever editing;
   with edit mode carried across steps that would trap it. It is now held only while the
   HTML below has unsaved edits (`:disabled="editDirty"`), and posts `edit=1` so the author
   lands back in edit mode.

Not in slice 1:

- A Cancel button. The Figma has none: closing (X or Esc) is the way out, through the
  discard dialog when there are unsaved edits. To drop one step's edits and keep editing,
  the author can click the step they are on in the stepper and choose Discard changes.
- "Save and close" on the preview step. Nothing can be unsaved there until slice 2.
- Pressing Enter in a single-line field (page name, email subject) submits with the
  form's first submit button, which is now Save and close.

## Slice 2 - the draft in the server-side session

Shippable alone on top of slice 1. No migration.

### What is stored

One entry per registration page under a single session key:

```python
session["registration_drafts"] = {
    "<page id>": {
        "base_version": "2026-12-17T10:42:03.123456+00:00",  # see "Changed since you opened it"
        "revision": 3,          # bumped on every write, for the two-tabs check
        "fields": {             # only the fields that differ from the saved page
            "intro_html": "...",
            "content_style": "plain",
        },
    },
}
```

The fields a draft can hold are the ones the editor posts today: `page_name`, `url_slug`,
`short_url_slug`, `intro_html`, `content_style`, `form_html`, `thank_you_html`,
`thank_you_use_default`, `auto_reply_enabled`, `template_subject`, `template_body_html`,
`template_reply_to_name`, `template_reply_to_email`. A field equal to the saved value is
removed from the draft rather than stored, so an empty `fields` means no draft and the
entry is deleted.

Out of the draft, saved at once as today: images and documents (shared by every page of
the project), the auto-generate switch (it regenerates the form), the lifecycle actions,
and the test email.

The draft lives in a small service module (`service_layer/registration_draft.py`) behind
a `DraftStore` port with two adapters: the Flask session (production) and a dict (unit
tests). The service layer never imports `flask.session`.

### Size limits

The session is loaded and written on every request, so a draft must stay small:

- each HTML field is already capped by `REGISTRATION_*_HTML_MAX_BYTES` (200 KB intro and
  form, 50 KB thank-you) and the email body limit; the draft applies the same checks
  before storing;
- one draft holds at most 512 KB in all, and a session holds drafts for at most three
  pages; beyond that the newest step is refused with "Save your changes before editing
  more pages" and stays on screen, unsaved, with the slice 1 guard.

### Moving between steps

The stepper, Back and Next submit the current step's form to a new
`POST .../draft` with `go_to=<section>`. The route checks the fields as far as it can
without the other steps (sizes, email format, slug format - not slug uniqueness), stores
them, and redirects to the chosen step with `edit=1`. The "Discard changes?" question is
then only asked when leaving the editor. The view overlays the draft on the saved values
when it renders a step, and marks every step whose fields are in the draft
(`unsaved_when: "true"`).

### One Save, one transaction

Save and close (and Save and Next, see the open question) post the current step's fields
to `.../save`. The route merges them into the draft and calls one service,
`apply_registration_page_draft(uow, user_id, page_id, fields, base_version)`, inside the
route's single `with uow:`. It calls the existing services in a fixed order - rename,
slugs, intro, form HTML, thank-you, email template, auto-reply switch - none of which
opens or commits a unit of work, so either all of it commits or none of it does. A
validation error (slug taken, thank-you HTML that does not render, bad reply-to address)
rolls everything back, keeps the draft, and redirects in edit mode to the step that owns
the field, with the message. On success the draft is deleted. On a published page the
whole change goes live at once, as today.

### Cancel and close

Closing the editor (X or Esc) with a draft or unsaved edits asks "Discard changes?";
Discard posts `.../draft/discard` and goes to the pages list. Signing out ends the session
and every draft with it.

### "This page changed since you opened it"

When a draft starts, it records the page's version: the latest of the page's
`updated_at`, its HTML source's `updated_at` and its auto-reply template's `updated_at`
(all three are already stamped on every change). At Save, if the version has moved, the
save is refused with "This page was changed by someone else since you started editing"
(naming who and when from the activity log), and the author can review the current page
with the draft still on top or choose "Save anyway". Today two editors silently
overwrite each other; this closes that.

Two tabs share one session, so they share the draft. Each step form carries the draft's
`revision`; a `.../draft` or `.../save` post with an older revision is refused with "This
page is being edited in another tab".

### When the session is lost

Redis is the session store, has no volume and evicts with `allkeys-lru` at 450 MB
(`docs/system-architecture.md`). A restart, a deploy that recreates the container, or
eviction loses every draft. What the author sees:

- without "keep me signed in": the next click lands on the sign-in page; after signing in
  the editor shows the saved page. The step they were on is lost too, as today.
- with "keep me signed in": a new session starts with no draft. The step being posted still
  carries its own fields, so they are kept; the other steps show their saved values, and a
  warning says "Your unsaved changes on other steps could not be kept - the server was
  restarted. Check the steps marked before saving." (The posted `revision` with no draft
  behind it is how the server tells.)

Eviction picks the least recently used keys, so an author in the middle of editing is the
last to lose a draft. The same Redis is the Celery broker; a draft is at most 512 KB and
there are at most three per session, so drafts are not a memory risk.

## The step 6 preview from the draft

The preview stays server-rendered; no JavaScript copy of the rendering is needed.

- `preview_registration_form` gains `?draft=1`. With it, the route loads the page and its
  HTML source as now, takes detached copies (`RegistrationPage.create_detached_copy()`,
  `RegistrationPageHtml.create_detached_copy()`), applies the session draft's `intro_html`,
  `content_style` and `form_html` to the copies, and renders them through the same public
  pipeline. Nothing is written: the copies are never added to the unit of work.
- `render_registration_form` takes an optional `source` so the route can hand it the
  draft copy instead of loading the saved one.
- The preview step's iframe adds `draft=1` when the editor is in edit mode and a draft
  exists, and its caption says "This preview includes your unsaved changes" instead of
  "This is the last saved version". The iframe is same-origin, so its request carries the
  session cookie and reads the same draft.
- The thank-you links (`registration.thank_you?show=own`) get the same `draft=1` for a
  viewer who can view the project.
- The preview step's footer gets "Save and close" in edit mode, which saves the draft.

## Personal data

Registration page content - the page name, URLs, intro, form and thank-you HTML and the
auto-reply template - is content an organiser writes. It is not **registrant** personal
data: no respondent's answers pass through the editor or the draft. The auto-reply's
reply-to name and address can be a staff member's, which is **user** personal data that
the database already holds for the same page.

The draft rides on the existing `session` cookie, which `docs/personal-data.md` lists as
strictly necessary for "recording the user's own form input"; keeping an author's unsaved
edits between steps is that purpose. No new cookie, no `localStorage`, no new purpose, and
the lifetime stays the session's (7 days). The draft is deleted on Save, on Discard and at
sign-out; a session cancelled by disabling the account (`docs/account-lockout.md`) can no
longer reach it, and it expires with the session. So it is never a long-term copy that
cannot be found. Drafts are not logged.

## Open questions

1. **Save and Next once drafts exist.** In the Figma, Save and Next saves. With drafts, the
   stepper and Next keep edits in the draft without saving. Keep Save and Next as "save
   everything, then go on", or make the primary button "Next" (draft) with one "Save" next
   to Save and close?
2. **A Cancel button.** The Figma has none (Close is the way out). Should an author be able
   to drop the edits on one step and stay in edit mode, without closing?
3. **The "unsaved changes" badge.** Slice 1's dot on the stepper is the per-step marker;
   a badge in the editor header for the whole draft was raised as a later idea.
4. **The test email in edit mode.** Send the saved template (today) or the draft?

## Tests

Slice 1:

- `tests/component/test_backoffice_registration_view.py`: the footer's Edit / Save and
  close / Save and Next per state, the stepper links keeping `edit=1`, the unsaved marker
  on the step being edited, the published-page hint, `save_and_next` landing in edit mode,
  `return_to=list` saving and landing on the list, the auto-generate switch in edit mode.
- `tests/component/test_backoffice_registration_email.py`: the same for the auto-reply step.
- `src/js/components/registration-edit-guard.test.js`: in edit mode a link off a dirty step
  asks first, a clean step lets it go, and nothing is watched outside edit mode.
- `features/backoffice-registration-editor.feature`: edit mode carries on from step to step,
  Save and Next, leaving a dirty step asks, closing with and without unsaved edits.

Slice 2 adds unit tests for the draft service against the dict store (fields kept only when
they differ, size limits, revision, version check, apply rolls back on any error), component
tests for `.../draft`, `.../draft/discard`, the overlay and the marked steps, the preview with
`draft=1`, and a feature: edit the intro, go to the thank-you step, edit it, check the preview
shows both, Save, and both are on the public page.
