# Personal Data

This is the canonical reference for how OpenDLP handles personal data: cookies, logging,
and the right to erasure. It exists so that the assumptions behind our current legal
position are written down, and so that anyone about to invalidate one of them finds out
before they ship it.

**If you are changing anything to do with cookies, sessions, logging of personal data,
analytics, third-party scripts, or data retention, read [What would change the
answer](#what-would-change-the-answer) first.**

Full reasoning behind the cookie conclusions: [docs/agent/history/656-cookies/research.md](agent/history/656-cookies/research.md).

## Why "personal data" and not "user data"

_User_ is a domain term here — `domain/users.py` is an aggregate with roles and passwords.
The most sensitive personal data we hold belongs to **registrants**, who are explicitly not
`User`s. "Personal data" is the UK/EU GDPR term of art, and it correctly spans cookies
(device identifiers), log lines, registrants, users, and the IP addresses in our rate-limit
keys.

## Principles

These are standing constraints, not defaults. Changing one is a decision, not a refactor.

- **No advertising, ever.**
- **No analytics that sets a cookie or reads the device.** If analytics is added it must be
  cookieless and self-hosted. See [docs/analytics.md](analytics.md).
- **No third-party cookies. No cross-site or cross-device tracking.**
- **Bot protection on registrant-facing pages stays server-side** — no Turnstile,
  reCAPTCHA or hCaptcha on registration pages. The **account signup form**
  (`/auth/register`) is the one sanctioned exception: Cloudflare Turnstile in
  non-pre-clearance mode, which sets no cookies — see
  [Third-party scripts: the Turnstile exception](#third-party-scripts-the-turnstile-exception)
  and [docs/bot-protection.md](bot-protection.md).
- **Never log raw PII.**
- **No long-term copies of personal data that cannot be found and blanked.**

## The EU footing

**People in the EU are a key audience, and the service is hosted in the EU.**

This is the single fact most likely to be forgotten, and the one most likely to cause an
error. An EU establishment engages EU law directly. So:

- The UK Data (Use and Access) Act 2025 relaxations — the _statistical purposes_ and
  _appearance_ exceptions — are **unavailable to us**.
- Every cookie must clear the narrower EU ePrivacy test, which has only two exceptions:
  transmission, and strictly necessary for a service the user explicitly requested.
- **Any cookie-setting analytics would require prior opt-in consent**, with no UK escape hatch.

Do not reason from ICO guidance alone. It is the more permissive of the two regimes we are
subject to.

## Cookies

**This table is the source of truth.** The public cookies page at
<https://docs.democraticlottery.org/data-and-legal/cookies/> (configured by `HELP_SITE_COOKIES`)
is a copy of it written for a lay audience. **If you change this table, update the published
page too** — nothing fails when they diverge, and an inaccurate cookies page is a compliance
failure in a way that an inaccurate help page is not.

There are exactly two cookies. Both are first-party and `HttpOnly`.

| Cookie           | Set by        | When                                                                   | Lifetime             | Purpose                                                  |
| ---------------- | ------------- | ---------------------------------------------------------------------- | -------------------- | -------------------------------------------------------- |
| `session`        | Flask-Session | CSRF token generation, `flash()`, `?lang=` selection, 2FA, OAuth start | 7 days               | Security (CSRF), sign-in, form messages, language choice |
| `remember_token` | Flask-Login   | Only when the user ticks "keep me signed in"                           | 7 days in production | Persistent login                                         |

Notes:

- `SESSION_TYPE = "redis"` means the session _payload_ lives in Redis, but a browser-side
  cookie carrying the session id is still set. Server-side sessions do not avoid the cookie.
- There is **no separate CSRF cookie** — Flask-WTF stores the CSRF secret inside the session.
- There is **no language cookie** — the choice is stored under the `"language"` key inside
  the session.
- No `localStorage`, no `sessionStorage`, no `document.cookie` anywhere in `static/`.
- **`REMEMBER_COOKIE_DURATION` is set to 7 days only in `FlaskProductionConfig`.** Outside
  production the cookie inherits Flask-Login's default of **365 days**. Production is what
  the public sees, so the published page is accurate — but a non-production deployment with
  real people on it would hand out year-long cookies. Worth fixing; see
  [research.md §8.10](agent/history/656-cookies/research.md).

### We do not need a cookie banner

Every cookie above falls within a statutory exception to the consent requirement, under both
UK and EU law:

- **`session`** is strictly necessary for security (CSRF), authentication, and recording the
  user's own form input. All are expressly exempt.
- **`remember_token`** is _not_ strictly necessary — but the checkbox **is** the consent. It
  is a specific, informed, unambiguous, affirmative act, unticked by default. That is textbook
  GDPR-standard consent, and it is why the label names the cookie rather than saying
  "Remember me".
- **The language choice** rides on the `session` cookie. We rely on the argument that a user
  who clicks "Español" has explicitly requested the service of being shown Spanish, which puts
  it back inside _strictly necessary_. This is the one place a lawyer might quibble; the
  reasoning is set out in [research.md §4.1](agent/history/656-cookies/research.md).

GOV.UK guidance is explicit that an essential-cookies-only service may skip the banner, but
must still have a cookies page linked from the footer. That is what we do — all three footers
(`base.html`, `base_public.html`, `backoffice/components/footer.html`) carry the link.

A banner offering nothing to reject would be consent theatre. The ICO criticises it, and it
would put friction on the public registration form — the one interaction we most need to
succeed, completed by people invited by post who may not be confident internet users.

**Legal sign-off status: not yet obtained.** The analysis in `research.md` is the work of a
careful non-lawyer. Sign-off is a merge gate for issue #656. Do not cite this document as
legal advice.

### The published page is English-only

The docs site is not translated, so a Hungarian- or Spanish-speaking registrant on the public
form gets a footer link to an English page. This is a **deliberate trade**, made to keep legal
copy out of the deploy cycle so a wording fix does not require a release.

It is not a legal defect — the duty is to give "clear and comprehensive information", with no
language mandate, and none of our cookies require consent in the first place. But it is a real
accessibility regression for exactly the audience the public form exists to reach. If the
language mix of registrants ever makes it bite, the remedy is to translate the page, or to
serve it from the app.

## Logging

Logs are long-lived and widely accessible, so they must never become a copy of personal data
we would then have to find and blank for an erasure request.

The principle: **log a stable identifier, never the person.** Log `user_id` (a UUID), which
survives erasure because the row is blanked rather than deleted. Where no UUID exists yet —
pre-auth, login rate limiting — hash the value instead.

`log_redaction.censor_pii` redacts emails and sensitive field names from all log output. It
is a **backstop, not a licence**: it cannot redact a name or address embedded in the free text
of an exception message.

The code-level rules — `structlog.get_logger`, structured key/value fields, `hash_email`, and
the trap in `error=str(e)` — live in
[docs/agent/code_quality_rules.md](agent/code_quality_rules.md#logging-pii--secrets). That is
the right altitude split: this file says what you may do and why, that one says how to write
the log call. Design notes: [docs/agent/history/617-log-redaction/](agent/history/617-log-redaction/).

Note that our bot-protection rate-limit keys contain **IP addresses**, which are personal
data. They are retained only for the counter's TTL.

## GDPR and the right to be forgotten

We must support people asking for their details to be deleted, which means we must be able to
find every persistent copy of someone's details easily.

**The strategy is to blank the details but keep the row**, with its unique ID intact. Anything
referring to that ID keeps a valid reference, and learns that the details are gone.

People may also ask for their details to be corrected, for as long as we hold them. So both
editing a respondent and deleting one stay possible on an archived project, which otherwise
cannot be changed: `EDIT_RESPONDENTS` and `DELETE_RESPONDENTS` are not among the permissions
archiving withholds. See [Roles and Permissions](roles-and-permissions.md).

The consequence, which is a hard constraint: **we must not hold copies of personal data in
long-term storage that cannot be easily found and blanked.** In particular, no long-term copies
of uploaded or generated files (CSV, Excel) in the database or on disk. Such files may be held
in memory, written into a data attribute of an HTML page sent to the user, placed in a download
directory that is regularly swept, or cached in Redis.

A Google Sheet that respondents have been exported to is a copy of personal data outside our
database, whether the organiser exported by hand or ticked "Automatically export". We cannot
blank it on request the way we blank a row. Automatic export helps rather than hurts here:
deleting a respondent rewrites the sheet without them within about a minute, where a manual
export leaves the old copy until someone remembers to export again. The Redis keys the
automatic export uses hold an assembly UUID and nothing else.

For copies we cannot reach - an old CSV download, a sheet exported by hand, the organiser's own
records - the organiser has to do the erasing. To help, export offers a "Deleted" filter: its
rows carry each deleted respondent's external ID with every detail blank, a list of whom to
erase elsewhere. "All" never includes deleted respondents.

The reply-to name and address on an auto-reply email are free text typed by the team, and may
be a team member's own address. They are not linked to a user account, so deleting a user does
not blank them; like a name typed into an email body, they have to be found and edited by hand.

`opendlp projects clone --respondents` copies respondents into a new project, as separate rows
with their own IDs. Erasing someone from one project does not touch the other. That is why the
command is for training and demo data only: it refuses to copy respondents without
`--for-training-or-demo`, and asks for confirmation before it does. Deleted respondents are never
copied. See [Command Line Interface](cli.md#projects).

### Invited addresses

A project that uses the [address check](address-check.md) holds the list of addresses its
invitations were sent to, in the `invited_addresses` table. **An address is personal data** even
with no name beside it: it identifies a household.

- **Why it is kept.** To compare each respondent's address with it, for as long as respondents
  are registering and being selected. A respondent row holds the id of the address it matched.
- **What is kept with it.** Two columns worked out from each address, to find it by when a
  respondent's postcode is wrong: the pieces of its numbers and the first three letters of its
  words. They are in the same row, so they go when the row does.
- **What is not kept.** The uploaded file. It is read in memory and only its rows are stored,
  so the table is the one copy and can be found.
- **How it is deleted.** `delete_invited_addresses` deletes every row for the project, and stays
  allowed on an archived project (`DELETE_INVITED_ADDRESSES`). Each respondent's link to an
  address is emptied by the database; what was worked out and decided about them stays.
  Deleting a project deletes its list.
- **Erasing one respondent** blanks their four address check columns along with their other
  details. Their address on the invited list is not removed: it is the address of a household
  that was invited, not something the respondent told us. If the household asks to be removed
  from the list, replace the list with one that leaves them out.
- **Who can read it.** Only someone holding `EXPORT_INVITED_ADDRESSES` can download the list,
  and only someone holding `REVIEW_ADDRESS_CHECK` is shown addresses from it while reviewing.
  Project managers and admins hold both today; [Roles and Permissions](roles-and-permissions.md)
  says who holds a permission.
- **Logs** carry counts and ids, never an address or a postcode.
- **Cloning with respondents copies the list too**, as separate rows. Like the respondents it
  goes with, that is for training and demo data only. It is copied only for someone holding
  `EXPORT_INVITED_ADDRESSES` on the project being cloned.

### The activity log

Each project has a [log of what was done to it](activity-log.md), in the
`activity_log_entries` table. It is kept for as long as the project is, so it is
built to hold no one's details:

- **Entries hold ids, counts and settings**, never a respondent's name, email, answers or
  external ID. A sentence such as "Sam edited Ali Khan" is put together when the log is read,
  from what those ids refer to at the time. Once a respondent is erased it reads "a deleted
  respondent", and nothing in the log needs blanking.
- **An entry about one respondent is still about a person** while their record exists. It is
  flagged (`personal_data`) and shown only to someone holding `VIEW_RESPONDENTS`.
- **`comment_text` is the exception.** It is the one column holding what people typed - comments
  on the project, and reasons for removing one - and they may name someone. So every comment is
  flagged too, and `redact_comment` blanks its text and keeps the entry. When erasing a
  respondent, search this column for them.
- **Text that could name someone is logged by its length**: page introductions, forms, thank-you
  pages and email bodies. For a reply-to address, and a respondent's answers, the log says that
  they changed and not what to.
- Public registrations are not logged.

When adding a table that holds personal data, add a corresponding `DELETE` to
`_delete_all_test_data()` in `tests/conftest.py` and to `delete_all_except_standard_users()` in
`tests/bdd/conftest.py`, respecting foreign-key ordering.

## What sign-up records

The sign-up page (`/auth/register`) makes a user row holding the email address, the first and
last name, and a password hash or the ID of the Google or Microsoft account. With open sign-up,
the optional survey's answers go in `user_signup_surveys`, as JSON.

It also records what the person agreed to. One required tickbox, "I agree to the Terms and
Conditions and the Data Agreement", agrees to both documents, each linked above it
(`HELP_SITE_TERMS`, `HELP_SITE_DATA_AGREEMENT`). Every way of signing up there needs it: email,
and the Google and Microsoft buttons, which carry it in the session across the provider's
redirect. The user row keeps the time and the version of each:

| Column                          | Holds                                                             |
| ------------------------------- | ----------------------------------------------------------------- |
| `terms_agreed_at`               | When the Terms and Conditions were agreed to                      |
| `terms_version`                 | Which version: `TERMS_VERSION` when the account was made          |
| `user_data_agreement_agreed_at` | When the data agreement was agreed to                             |
| `user_data_agreement_version`   | Which version: `DATA_AGREEMENT_VERSION` when the account was made |

- Until there are Terms and Conditions (`HELP_SITE_TERMS` unset, or `TERMS_VERSION=0`), the
  tickbox reads "I agree to the data agreement", there is no terms link, and only the data
  agreement's two columns are filled.
- The Site Admin users export (CSV or Google Sheet) carries the four, as `data_agreement_agreed_at`,
  `data_agreement_version`, `terms_agreed_at` and `terms_version`.
- Raising a version changes what later sign-ups record, and asks nobody to agree again. See
  [Configuration](configuration.md#versions-of-the-terms-and-conditions-and-the-data-agreement).
- An account made before versions were recorded has its data agreement time, no version, and
  no terms.
- An account made another way has agreed to nothing: one added with `opendlp users add`, or one
  that the sign-in page's Google or Microsoft button makes, with open sign-up on, for an email
  OpenDLP does not know yet.
- "We'll email you about important changes to OpenDLP and to these documents." stands under
  the tickbox as a notice. Those emails go to account holders about the service itself; nothing
  is ticked or stored for them.

The Site Admin user page shows each document's time and version, or "Not agreed".

## Who can look up a user account

Adding someone to an assembly means finding their account, and finding an account means
querying the user table. Two access levels:

- **Admins** search by partial email or name, across every user. They already administer the
  whole user list, so this adds nothing.
- **Assembly managers** — including an organiser managing an assembly they created — match on a
  **full email address only** (`get_by_email_not_in_assembly`). A fragment matches nothing.

The restriction is the point. Partial matching for a non-admin would turn the member-adding UI
into an account-enumeration surface: anyone managing any assembly could type `@` and read back
addresses. Exact matching still answers *"does this exact address have an account?"* for anyone
who can manage an assembly, which is knowingly accepted — it is the minimum a member-adding UI
can leak, and the alternative (never confirm, just attempt the add) makes a mistyped address
impossible to debug.

If you add another way to look up users, decide which of the two levels it belongs to, and say
so here.

## Who can see a respondent

Every project role sees the project's respondents except **Read Only (no personal data)**
(`read-only-no-personal-data`), which sees the project and **counts** of its respondents — the
dashboard, the counts on the targets and registration tabs — and no individual respondent's record.
The permission it lacks is `VIEW_RESPONDENTS`; see
[roles-and-permissions.md](roles-and-permissions.md#three-tiers-of-reading).

That withholds records, not every fact about a person. A count of one in a small group tells a
viewer who knows someone in that group the person's values for the other targets — and targets
can be special category data (ethnicity, disability). A live dashboard makes it worse: comparing
it before and after one registration reads that person's values off the change. There is no
minimum count or cell suppression, deliberately; the reasons are in
[the permissions plan](agent/718-permissions/plan.md#small-counts). The role is for people
trusted with the project who have no need for names and contact details, not for outsiders.

## Third-party embeds: the YouTube exception

There is exactly **one** sanctioned third-party embed: YouTube videos in assembly
registration pages, via the **privacy-enhanced domain only** (`www.youtube-nocookie.com`),
allowed through the CSP `frame-src` directive (issue #769).

The reasoning:

- In privacy-enhanced mode YouTube sets **no cookies until the visitor plays the video**.
  Merely viewing a registration page containing an embed stores nothing on the device, so
  the no-consent-banner position holds for visitors who do not press play.
- Pressing play is a deliberate act requesting content from YouTube; the visitor's IP
  reaches Google at that point, as it would if they followed a link.
- Plain `www.youtube.com` embeds set tracking cookies on page load and are **deliberately
  not allowed** — organisers must use YouTube's "privacy-enhanced mode" embed code, and the
  CSP blocks anything else. A test (`test_csp_allows_only_sanctioned_third_party_frames`)
  pins this.

Widening this to plain YouTube, or adding any other embed host, reopens the consent-banner
question below.

## Third-party scripts: the Turnstile exception

The **account signup form** (`/auth/register`, issue #890) embeds a Cloudflare Turnstile
widget: a script from `challenges.cloudflare.com` plus a challenge iframe, both allowed
through the CSP. It is enabled per deployment by setting `TURNSTILE_SITE_KEY` and is
otherwise absent from the page.

The reasoning:

- The widget runs in **non-pre-clearance** mode, in which Cloudflare states Turnstile
  **sets no cookies** and touches no `localStorage`/`sessionStorage` on our origin. The
  no-new-cookie premise of the consent-banner position holds.
- Signup is a deliberate act requesting a protected service (account creation), the
  strongest footing the strictly-necessary ePrivacy exception offers; the widget loads
  only on that form, not sitewide.
- The widget must stay in this mode. Enabling **pre-clearance** adds a `cf_clearance`
  cookie and immediately reopens the consent-banner question.
- **Registrant-facing registration pages keep the server-side layers only** — registrants
  are invitees of a public process, not people who chose this software, so the signup
  reasoning does not transfer to them.

## What would change the answer

**If you are about to do any of the following, this document is now wrong, and you must revisit
[issue #656](agent/history/656-cookies/research.md) before shipping.**

- Adding **any analytics**, or any third-party script or embed — including a font, a map, a
  video player, or an error reporter such as Sentry. The two existing exceptions are
  documented in [Third-party embeds: the YouTube exception](#third-party-embeds-the-youtube-exception)
  and [Third-party scripts: the Turnstile exception](#third-party-scripts-the-turnstile-exception).
- Adding **any new cookie**, or any use of `localStorage`, `sessionStorage` or `document.cookie`.
- Making an existing cookie **persistent**, or lengthening its lifetime.
- Using an existing cookie for a **new purpose**. Every purpose must independently qualify for
  an exception — a cookie that is exempt for CSRF is not automatically exempt for anything else.
- Replacing the honeypot bot protection on **registration pages** with **Turnstile,
  reCAPTCHA or hCaptcha**, or switching the signup form's Turnstile widget to
  **pre-clearance mode** (it sets a `cf_clearance` cookie).
- Adding a **dedicated language cookie**, or otherwise changing how the language preference
  persists.
- Writing a `flash()` or a CSRF token into **the front page** (`main.index`). It currently sets
  no cookie for an anonymous visitor, and
  `tests/unit/test_flask_app.py::test_index_sets_no_cookie_for_anonymous_visitor` will fail if
  that changes. That test failing is a signal to think, not a signal to update the assertion.
- Storing personal data anywhere it **cannot be found and blanked** on request.
- Widening **who can look up a user account**, or loosening the exact-email rule for non-admins
  — see [Who can look up a user account](#who-can-look-up-a-user-account).

Most of these need a cookie consent banner, which we do not have and do not want. All of them
need a decision, not a commit.

## Related documentation

- [docs/agent/history/656-cookies/research.md](agent/history/656-cookies/research.md) — the full legal analysis
- [docs/analytics.md](analytics.md) — why we have none, and what to do if you add some
- [docs/bot-protection.md](bot-protection.md) — honeypot, timing token, rate limits
- [docs/translations.md](translations.md) — language detection and the session preference
- [docs/agent/code_quality_rules.md](agent/code_quality_rules.md#logging-pii--secrets) — how to write a safe log call
- [docs/configuration.md](configuration.md) — `SESSION_COOKIE_*`, `REMEMBER_COOKIE_*`, `HELP_SITE_COOKIES`,
  and the documents sign-up agrees to: `HELP_SITE_TERMS`, `TERMS_VERSION`, `DATA_AGREEMENT_VERSION`
- [docs/account-lockout.md](account-lockout.md) — what disabling a user account does to their sessions, password and 2FA
- [docs/activity-log.md](activity-log.md) — what each project's activity log may and may not hold
- [docs/roles-and-permissions.md](roles-and-permissions.md) — who can see which assemblies, and who can look up a user
