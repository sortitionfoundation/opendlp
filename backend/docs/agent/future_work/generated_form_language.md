# The language of a generated registration form

## Background

Issue 1446 lets a registration page's form be generated from the questions,
and regenerated whenever they change. See
[`1446-auto-update-reg-form/plan.md`](../1446-auto-update-reg-form/plan.md).

The generator (`generate_starter_form_html` and
`generate_starter_form_html_govuk` in `domain/registration_page.py`) writes
words of its own around the organiser's questions:

| Words | Where | Language today |
| --- | --- | --- |
| "Day", "Month", "Year", "DD", "MM", "YYYY" | date questions | `_()` - the locale of the request that generated the form |
| "Register" | the submit button, both flavours | English, hard-coded |
| "— Please choose —" | an optional dropdown, plain flavour | English, hard-coded |
| "Please select..." | a dropdown, accessible flavour | English, hard-coded |

When the generated HTML was a starting point to edit, the organiser fixed
these by hand. With automatic generation on they cannot, and the date words
can change language depending on who last edited a question - an organiser
browsing in English regenerates a Hungarian page's date labels in English.
A regeneration in a background task or CLI command gets the default locale.

A page's `language` field is free text the organiser types (a label for
telling pages apart, e.g. "Welsh"), not a locale code, so it cannot be handed
to the translation machinery as it is.

## Options

**A. Leave as is.** Organisers who need another language turn automatic
generation off. Cheapest; the feature is then English-only in practice for
pages with date questions or dropdowns, or any page at all because of
"Register".

**B. Generate in the project's language.** If a project gains a locale
setting (or one already exists by the time this is picked up), generate every
page's form in it with `force_locale`, and wrap the hard-coded words in `_()`.
Fixes the "whoever edited last" drift; does not help a project running pages
in several languages.

**C. Give each page a locale.** Add a locale code to `RegistrationPage`
(chosen from the supported languages, alongside or replacing the free-text
`language`), generate with `force_locale(page.locale)`, and wrap the
hard-coded words in `_()`. The right answer for a multilingual project; needs
a migration, UI on the "Name and URLs" step, and a decision about existing
free-text values.

**D. Let the organiser set the words.** Per-page overrides for the submit
button text and the dropdown prompt, generated into the HTML. Works for any
language, including ones we have no catalogue for, but adds settings most
organisers will never touch. Could combine with C as a fallback.

**E. Render the generator's words at request time.** Emit `{{ _("Register") }}`
style calls into the generated HTML and translate them into the visitor's
language when the page is served, as the standard thank-you page already
does. The form chrome then follows the visitor's language while the questions
stay in the organiser's - a mixed page, which may be worse than either.

## Suggested next step

C, with the hard-coded words wrapped in `_()` as part of it. The wrapping on
its own (without C) is worth doing regardless, since it at least makes the
generator's words follow the same rule as the date labels.
