# Language

The words OpenDLP's interface uses for things, and the conventions for writing
its English text. Read this before writing or rewording a user-facing string —
a flash message, a label, a hint, an email — whether you are a person or an
agent. `/sf-code-review` checks new strings against it.

This is the English counterpart of
[`translations/styleguide-hu.md`](../translations/styleguide-hu.md). That guide
decides how Hungarian says things; this one decides what the English source says,
which every translation starts from. When the English calls one thing by two
names, every translator has to work out whether they are the same thing, and
usually has to ask.

## How to use this

**Consistency matters more than the individual choice.** A reader who meets
"Google Spreadsheet" on one screen and "Google Sheet" on the next has to stop and
wonder whether they are different. So use the words below even where you would
have picked another.

**Rewording an existing string costs its translation.** Changing a msgid's
English discards the translation in every language — see the i18n section of
[`AGENTS.md`](../AGENTS.md). So do not tidy up an old string's wording in passing.
Write new strings to this guide; fix old drift in a deliberate pass of its own,
one term at a time, as was done for Google Sheets.

**The legacy screens are gone.** The signed-in GOV.UK pages under
`/assemblies/...` held much of the old drift — the Title Case headings, the old
"category" vocabulary — and were deleted rather than reworded. This guide is for
the backoffice, the public registration pages and the emails.

The sections below are settled. Things the English has not yet made up its mind
about are listed under [Still open](#still-open) at the foot, each with a
recommendation. Until one is settled, match the part of the app you are working
in, and don't add a third variant.

**Settled is not the same as swept.** A term is settled here first and the
source follows, one screen at a time, so a screen may still say the old word
while this guide says the new one. Write to the guide, not to the screen next
door. The move from "assembly" to "project" is the current example.

## Glossary

### Domain

| Say                   | Meaning                                                                       | Not                                |
| --------------------- | ----------------------------------------------------------------------------- | ---------------------------------- |
| project               | What an organiser sets up in OpenDLP to find the people for one event         | assembly                           |
| event                 | The gathering a project finds people for: an assembly, jury, panel or forum   | assembly, mini-public              |
| citizens' assembly    | One kind of event; in the brand prose only                                    |                                    |
| framing question      | The question the event is convened to answer                                  | assembly question, question        |
| first event date      | The day the event first meets                                                 | first assembly date                |
| respondent            | Anyone in a project's data, whatever their status                             | registrant, applicant, member      |
| participant           | A respondent who has been selected for the event                              | member                             |
| pool                  | The respondents who have not been selected                                    |                                    |
| remaining respondents | The pool, once a selection has run                                            | unselected                         |
| target                | One thing the selection balances on, such as Gender or Age                    | category, target category, feature |
| value                 | One option within a target, such as Woman or 18-24                            | category value                     |
| min, max              | The fewest and most people with a value that a selection may pick             | quota                              |
| targets               | All of a project's targets together: "Edit targets", "Targets saved"          |                                    |
| selection             | Choosing people from the pool by stratified random lottery                    | draw, lottery, sortition           |
| selection run         | One run of the selection, recorded in the run history                         |                                    |
| panel                 | One possible line-up of the whole event; a selection picks one                | committee, line-up                 |
| panel size            | The number of people to select for the event                                  | number to select                   |
| initial selection     | The selection run that picks the participants, before any replacements        | first selection, main selection    |
| test selection        | A selection run that is not for real                                          |                                    |
| replacement selection | A selection run to fill places left by people who withdrew                    | replacements, substitute, reserve  |
| replacements          | The people a replacement selection selects                                    | replacement participants, members  |
| team member           | A user with a role on a project                                               | member (for a respondent)          |
| registration page     | The public page where people put themselves forward for an event              | registration form                  |
| registration question | One thing the registration page asks, such as date of birth                   | registration field                 |
| heading or text       | A heading, some text, or both, placed between the registration questions      | section, element, block            |
| intro                 | What a registration page shows above the form, such as a heading and welcome  | introduction, header, preamble     |
| invite                | What an admin sends so that someone can create an account                     |                                    |
| invite code           | The code in an invite                                                         | invitation code                    |
| reply-to              | Where replies to an email the app sends are delivered (its Reply-To header)   | replies go to, reply address       |

**project** is the thing an organiser creates and works in: its data, targets,
registration page, team and selections. It is lowercase in running text: "Run
the replacement selection for this project", "Your projects", "Create project".
It used to be called an assembly, and the code still calls it one everywhere
(`Assembly`, `assembly_id`, the `assembly_id` in every URL); see
[Code names are not interface words](#code-names-are-not-interface-words). The
interface changed because "assembly" is the wrong word for many of the people
who use it. Not everyone runs a citizens' assembly: the gathering may be a
people's assembly, a citizens' jury, a panel, a forum or, generically, a
mini-public, and some organisers avoid both "citizens'" and "assembly" on
purpose. What OpenDLP hosts is the project to find the people for that
gathering, whatever it is called.

**event** is the gathering itself, where the interface has to name it: "First
event date", "the number of participants to select for this event". Never
"assembly", for the reason above, and not "mini-public", which is the
practitioners' word and not the organisers'. The event is not a thing in
OpenDLP; a project has one.

**citizens' assembly** survives in the brand prose only — the home page, the
footer and the invite email, which describe what OpenDLP is for. That prose is
settled as written, capitals included: "Open Democratic Lottery Platform for
Citizens' Assemblies". Do not spread the phrase from there into the backoffice.
Straight apostrophe.

**framing question** is the question the event is convened to answer: "How
should the city reach net zero by 2040?" Not "assembly question", and not a
bare "question", which collides with registration question. The code calls it
`question` on the project.

**first event date** is the day the event first meets. The code calls it
`first_assembly_date`.

**target** is the standard word for Gender, Age and the like, replacing
"category": "Add target", "Target name", "Delete target". It is what the
redesigned targets editor says. The legacy targets page, the sortition-algorithms
library and the domain classes (`TargetCategory`) still say category or feature;
none of those are the interface's word, and nor is "target category". The
Google Sheets tab labels
("Initial Selection Categories Tab:") name a tab the spreadsheet really has, and
are a harder case: the tab is named in the organiser's spreadsheet, not by us.

**respondent** is the word for a person in the data, at every stage: in the pool,
selected, confirmed, withdrawn. It is the dominant word by a long way. The code
still says `registrant` in places (`select_registrants_tab`, the `view_registrant`
page). Those are identifiers; the interface says "respondent". Someone looking
at a public registration page is a **visitor**.

**participant** is narrower than respondent: only someone who has been selected.
"Successfully selected %(num)s participants" is right. The address check looks
for "respondents with the same address", because it means everyone in the pool.

**pool** is the respondents who have not been selected, and it works whether or
not a selection has run yet. Once one has, "remaining respondents" says the same
thing and is often clearer: it is what the Google Sheets output calls them. A
replacement selection chooses from the pool and selects **replacements**. Keep
those two apart — "replacements" is the people, never the process, so the
button is "Run Replacement Selection", and the people are just "replacements",
not "replacement participants" or "replacement members". Whether the
per-person status should also say "Pool" is [still open](#still-open).

**team member** is a user with a role on a project: "Team members". "Member"
never means a respondent, whatever state they are in.

**registration page** is the thing an organiser creates, publishes and closes —
not "registration form".

**registration question** is what the registration set-up screens call the things
a registration page asks: "Add a question", "Registration questions". The code
calls them fields (`RespondentFieldDefinition`), and "field" is still the right
word for the wider idea — a derived field computed from a question, a column
imported from CSV or Google Sheets, a field key. Say "question" only where the
reader is thinking about what the page asks.

**heading or text** is what an organiser places among the registration
questions: "Add a heading or text", "Edit heading or text". Not "section" — there
are no fixed sections any more — and not "element" or "block", which are the
code's view. The code calls it a content block (`RegistrationContentBlock`).
"Add a heading or text" may change if user testing says so; change it everywhere
at once.

**computed question** is a registration question nobody answers: its value is
worked out from another question's answer — an age range from a date of birth, a
region from a postcode. It is set up, and deleted, on the "Link targets to
questions" step. The code calls it a derived field (`is_derived`), and "derived" still
appears in a few refusal messages that only a hand-made request can reach; the
interface an organiser sees says "computed": "Computed from 'Postcode'", "Delete
computed question".

**Link targets to questions** is registration step 1, where each target gets
the registration question that answers it, asked directly or computed. The code
calls it target sources (`target_sources`). Do not call it a "data source" in
the interface: organisers read that as where a target's population figures come
from, such as the census.

**data source** is where a project's targets and respondents are managed: in
OpenDLP or in Google Sheets, as chosen when the project is created and shown on
the Data source card of the project details page. For a project held in
OpenDLP it also covers how each arrives - "Target data source" and
"Respondents data source". It never means the question behind a target, nor
where a target's percentages come from.

The third step of the Create new project dialog is named "Targets and people",
which departs from **respondent** below. That was a deliberate choice for that
one heading (sc-1024), to be looked at again with the rest of the glossary; the
field labels in the same step say "respondents".

**source of population figures** is the note a target can carry saying where
its percentages come from - usually a link to the report, such as census tables
from the ONS or an opinion poll for an attitudinal target. The code calls it `source_url`. Not "data source", for the
reasons above, and not "Population % source", which needs its `%` escaped.

**built-in question** is a registration question every project has, such as
email or consent, whose type can't be changed. The code calls these fixed fields
(`is_fixed`); "fixed" never appears in the interface.

**checkbox** is what both boolean question types are called wherever we name a
question's type. The code has two (`BOOL` and `BOOL_OR_NONE`, the second allowing
no answer), and the backoffice form for editing a respondent offers Yes / No
radios — but a question that asks for a checkbox is a checkbox either way, and the
Required tag already says whether it may be left unanswered.

**reply-to** is the word for where replies to an email go, as in the
"Reply-to name" and "Reply-to email address" fields on the auto-reply email
step. It is the email header's own
name, but user testing showed it is common language, and that avoiding it for a
plainer phrase such as "replies go to" was more confusing, not less. Hyphenated,
with a capital R only where it starts a label or sentence.

**selection** is the backoffice word. "Democratic lottery" belongs to the brand
and to introductory text ("Open Democratic Lottery Platform", "Run the democratic
lottery selection for this assembly…"). "Sortition" appears only in "sortition
algorithm". Neither is the everyday name of the operation.

### Roles

| Label                        | What it is                                                                       |
| ---------------------------- | -------------------------------------------------------------------------------- |
| Admin                        | Global role: sees and manages every project, users and invites                   |
| Organiser                    | Global role: can create projects                                                 |
| User                         | Global role: sees only the projects they have a role on                          |
| Project Manager              | Per-project role: manages that project and its team                              |
| Confirmation Caller          | Per-project role: calls selected respondents to confirm                          |
| Read Only (all data)         | Per-project role: can look but not change                                        |
| Read Only (no personal data) | Per-project role: sees the project and counts of respondents, never a respondent |

These are the role names as the interface shows them, capitalised as names — the
one place Title Case is right, see [Case](#case). "Organiser" is always spelled
with an _s_. Keep "administrator" for the "contact an administrator" messages,
where it means a person rather than the role. "Project Manager" was "Assembly
Manager"; the enum value is still `assembly-manager`. See
[roles-and-permissions.md](roles-and-permissions.md) for what each role can do.

### Pages

| Say             | Meaning                                         | Not                            |
| --------------- | ----------------------------------------------- | ------------------------------ |
| Your projects   | The list of projects you see after signing in   | dashboard, backoffice homepage |
| Dashboard       | A project's statistics tab                      |                                |
| Site Admin      | The admin area                                  | Site Administration            |

**Your projects** is the list page's `<h1>` and page title, and the name of every
link to it — the header, the error pages, "Back to Your projects". The "Create
project" button sits beside the heading; there is no second heading under it.
The team calls the page the "backoffice homepage", which is fine between
ourselves and wrong on the page. **Dashboard** is only the per-project statistics
tab. The legacy list page keeps its old pair of headings until it is retired.

### Google Sheets

| Say           | Meaning                      | Not                                              |
| ------------- | ---------------------------- | ------------------------------------------------ |
| Google Sheets | The product                  | Google Sheet, Google Spreadsheet, GSheet, gsheet |
| spreadsheet   | One file in Google Sheets    | sheet, document                                  |
| tab           | One tab inside a spreadsheet | worksheet, sheet                                 |

**Google Sheets** is Google's name for the product, and it is a proper noun. It
works as a name ("Export to Google Sheets", "Configure Google Sheets") and in
front of another noun ("Google Sheets configuration", "Google Sheets data"). It
does not work as a countable noun: "enter the URL of your Google Sheets" does not
parse.

**spreadsheet** is the file. Where the product has to be named, write "your
Google Sheets spreadsheet"; where the screen already says Google Sheets, a bare
"spreadsheet" is enough — "View spreadsheet", "Check Spreadsheet", "Could not
write to the spreadsheet". Not "document": in Google's own vocabulary a document
is a Google Doc, and a reader who goes looking in Drive for one will be misled.

**tab** is a tab within the spreadsheet, as the Google Sheets interface calls it.

**Do not abbreviate the product to save space.** Where a label is tight, drop the
product name rather than shortening it — the heading or hint around it almost
always names it already. "GSheet" was never a user's word: it is the code's word
(`AssemblyGSheet`, `load_gsheet`), leaked into the interface. The Hungarian review
reached the same rule independently _(G36 in the Hungarian guide)_.

### Code names are not interface words

Identifiers and the words the interface uses have drifted apart in places. Never
put the code's word on the page.

| In the code                                   | In the interface                               |
| --------------------------------------------- | ---------------------------------------------- |
| `Assembly`, `assembly_id`, `assemblies`       | project                                        |
| `assembly-manager`, `ASSEMBLY_MANAGER`        | Project Manager                                |
| `Assembly.question`                           | framing question                               |
| `first_assembly_date`                         | first event date                               |
| `gsheet`, `GSheet`                            | Google Sheets, spreadsheet                     |
| `registrant` (`select_registrants_tab`, …)    | respondent                                     |
| `db`, `DB`                                    | database                                       |
| `backoffice.dashboard`, "backoffice homepage" | Your projects                                  |
| `TargetCategory`, `category`                  | target                                         |
| `TargetValue`                                 | value                                          |
| `feature` (sortition-algorithms)              | target                                         |
| `agent` (sortition-algorithms)                | respondent                                     |
| `committee` (sortition-algorithms)            | panel                                          |
| `number_to_select`, `number_people_wanted`    | panel size                                     |
| `ContentStyle`, `content_style`               | intro style                                    |
| `rich_editor`, Tiptap                         | visual editor                                  |
| an `Enum` member's `.value`                   | its label from the labels dict beside the enum |

The sortition-algorithms library writes its own run reports in optimisation
jargon, and its messages are extracted into our catalogue. We cannot reword those
here, only translate them. The last row is also a translation bug, not only a
wording one: see "Never render an `Enum` member's `.value`" in `AGENTS.md`.

The first four rows are the biggest gap, and a deliberate one. Renaming the
project in the code would touch every table, route, task and test, and the
word leaks out of the repo in a few places that are harder to change than a
label: the `MAX_IMAGES_PER_ASSEMBLY` environment variables, the `"assembly"` key
in the respondent field spec JSON, and the `{{ assembly.title }}` variables
organisers have typed into saved emails. Those keep working. Where the code's
word is itself on the page — the email step's variable picker, the intro's
variables, the project's URL — the interface offers the `project` spelling and
the `assembly` spelling goes on being accepted: `/backoffice/assembly/…`
redirects to `/backoffice/project/…`, and `{{ assembly.title }}` renders the
same as `{{ project.title }}`.

## Writing

### Voice

- **Address the reader as "you".** It is how the app already speaks.
- **In the backoffice, the software is not a person.** Say what happened, not
  what "we" did: "Respondents exported to Google Sheets", not "We've exported
  your respondents". The Hungarian guide makes the same call for the same
  reason _(A3)_.
- **"We" is fine where a real organisation is speaking** — the public
  registration pages, the emails, the error pages ("Something went wrong on our
  end").

### Spelling

- **British English**: organise, optimisation, initialise, normalised,
  cancelled. The app strings are already consistent; keep them so.
- **email**, not e-mail, lowercase in running text.

### Words

- **Sign in / sign out**, not log in / log out.
- **Cancel** is the button that backs out of a dialog or form without doing
  anything. **Back to …** is navigation.
- **Delete** destroys data: a respondent, a target, a tab. **Remove** undoes a
  relationship and leaves the thing itself: a user from a project, a sign-in
  method, a Google Sheets configuration. "Respondents deleted: %(count)d removed"
  is the kind of string this rules out.

### Case

- **Sentence case** for every string: headings, buttons, labels, tab names.
  "Create project", "Project title", "Save changes", "Your projects". It is what
  GOV.UK prescribes, and it is where the redesigned backoffice already was.
- **Role names are capitalised as names**: Admin, Organiser, Project Manager,
  Confirmation Caller, Read Only (all data), Read Only (no personal data).
- **Proper nouns keep their capitals**: Google Sheets, OpenDLP, Site Admin.
- **Reuse an existing sentence-case msgid** rather than adding a Title Case
  twin. Where a Title Case string is reworded for another reason, it changes
  case at the same time; do not reword a string only to change its case,
  because the rewording costs its translation.

### Punctuation

- **Straight quotes** everywhere, `'` and `"`. There are no curly quotes in the
  source.
- **Single quotes around a placeholder** the reader will match against their own
  data: "A target called '%(name)s' already exists".
- **Flash messages**: no full stop on a single sentence, full stops when there
  are several.
- **Ellipsis**: the single character `…`, not three full stops.
- **Dashes**: an em dash `—` where English wants a dash, not a spaced hyphen:
  "Admin — Full system access…", "Optional — your first name". The " - OpenDLP"
  at the end of page and email titles is a separator, not a dash, and stays a
  hyphen.
- **An empty table cell** shows `—`, not "N/A" or `-`.
- **No lone `%`** in a msgid; it breaks at render time. See `AGENTS.md`.

## Still open

Each of these is a place where the English calls one thing by two names or one
name means two things. Recommendations are recommendations; settle them here
before sweeping the source.

1. **What the pool status is called.** "pool" as the name of the group is
   settled — see the glossary — and so is writing it lowercase in running text:
   "Reset %(count)s respondents to the pool", not "…to Pool status" _(F35 in the
   Hungarian guide)_. What is open is the status tag on one person, which today
   also says "Pool".

   The statuses a real respondent moves through — Selected, Confirmed, Withdrawn,
   Deleted — each describe the person; "Pool" alone names a group, which is why
   "Status: Pool" reads oddly. (Test submission is a noun too, but it marks test
   data rather than a stage anyone passes through.) So the question may be less "is there a better word than pool?" than
   "should the status be a different word from the group?" The word has to work
   both before any selection and after one:

   | Status tag                | Before any selection       | After a selection                                                  | Against it                                                                                                                      |
   | ------------------------- | -------------------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------- |
   | Pool (as now)             | fine                       | fine                                                               | a noun among adjectives                                                                                                         |
   | In pool                   | fine                       | fine                                                               | a phrase where the others are single words                                                                                      |
   | Remaining                 | odd: remaining after what? | exact, and matches "remaining respondents" and the Remaining tab   | only half the life of the status                                                                                                |
   | Available                 | fine                       | fine                                                               | registration pages often ask whether someone is available for the dates, and it will be read as that                            |
   | Eligible                  | fine                       | fine                                                               | eligibility is a separate test (lives in the area, old enough) that selected people pass too                                    |
   | Unselected / Not selected | fine                       | reads as rejected, though they can still be drawn as a replacement |                                                                                                                                 |
   | Waiting                   | fine                       | promises a turn that may never come                                |                                                                                                                                 |
   | Registered                | fine                       | fine                                                               | selected people are registered too; respondents imported from a spreadsheet never registered; collides with "registration page" |
   | Candidate                 | fine                       | fine                                                               | in politics a candidate stands for election, which is what sortition replaces                                                   |

   _Recommend_ keeping **pool** for the group and making the tag **In pool**. It
   fixes the one thing wrong with "Pool" — that it names the group rather than
   describing the person — without bringing in a new concept, and it keeps the
   tag and the group visibly the same thing. If a single word matters more,
   **Remaining** is the runner-up. Either way it is a label
   change only: the enum value stays `POOL`, so one msgid changes and nothing in
   the database does.

2. **Columns, fields and attributes in the selection settings.** The Google
   Sheets form says "Address columns", "Columns to keep" and "ID column", which is
   right: they are columns in the spreadsheet. The database settings form has the
   first of those as "Address attributes" (it has no "to keep" setting, as only
   the IDs of a selection are stored). "Fields" is
   the word the rest of the interface uses for these ("Fields are defined by
   your Google Sheets spreadsheet"), so "Address Fields" is
   the likely answer, but this is waiting on a team discussion.
