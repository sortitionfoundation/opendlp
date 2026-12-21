# The address check

Invitations to register go to a list of addresses. The address check compares
the address each respondent gives with that list, so that someone who was not
invited - a link passed on, or posted somewhere - is noticed before a selection
can pick them.

This page is how it works underneath: the data, the services, and the rules a
change must keep. The screens are not built yet; see
[the UI plan](agent/1335-address-check/ui-plan.md). The decisions behind all of
it, with the options that were turned down, are in
[the domain and service plan](agent/1335-address-check/domain-service-plan.md).

## The idea in one paragraph

Each project can hold a list of **invited addresses** and say which of its
registration questions hold the **postcode** and the **address lines**. While
the check is **on**, every respondent has an address check value: `OK`, `CHECK`
or `BAD`. A matcher works out `OK` or `CHECK`. It never says `BAD`: only a
person does, and a person's decision outranks the matcher. A selection picks
only from respondents whose value is `OK`.

## The values

A respondent carries four columns:

| Column | Holds |
| --- | --- |
| `address_check_calc` | what the matcher worked out: not checked, `OK` or `CHECK` |
| `address_check_reason` | why the matcher said `CHECK` |
| `address_check_decision` | what a person decided: nothing, `OK` or `BAD` |
| `address_check_matched_id` | the invited address they were matched to, if any |

The value that counts is `Respondent.address_check`: **the decision if there is
one, otherwise the calculated value**. In SQL the same rule is
`_effective_address_check` in `adapters/sql_repository.py`. Never read
`address_check_calc` on its own to decide whether someone is `OK`.

"Waiting" means `CHECK` or not checked: `AddressCheckState.is_waiting`.

Those four names, and `address_check` itself, are reserved: a registration
question or an imported column cannot use them.

## The matcher

The `domain/address_matching/` package. Plain Python: no database, no Flask.

| Module | What it does |
| --- | --- |
| `reading.py` | Reads an address into numbers, words and flat labels (`parse_address`). Holds the word lists and `MatchRules`. |
| `rules.py` | The questions asked of one typed and one listed address: how alike the words are, whether the numbers agree, the ways of writing that are accepted, and `GUARDS`. |
| `deciding.py` | Scores every candidate with the rules and gives the verdict (`check_address`) or the ranking (`suggest_addresses`). |

`GUARDS` in `rules.py` is the list of what stops an `OK` that a word score would
allow: a different flat, street type or house name. Each guard takes the typed
address, the listed address and the rules, and answers yes or no. A new rule of
that kind is a new function in that list.

Import from `opendlp.domain.address_matching`, not from the modules inside it.

- `check_address(entered, candidates)` gives the verdict. `candidates` must be
  the invited addresses **at the respondent's postcode**. A different postcode
  is never matched automatically, which is also what keeps the check cheap.
- `suggest_addresses(entered, addresses)` ranks likely addresses from any set,
  for a person reviewing a `CHECK` whose postcode may be the mistake. It never
  produces a verdict.

The rule is strict on numbers and forgiving on words. To be `OK`, exactly one
invited address at the postcode must have the same number tokens ("2/12" is not
"12/2", "42" is not "42B"), and words at least 80% alike ("Victoia Rd" finds
"VICTORIA ROAD"). With no numbers typed, the bar is 95%. The finer rules are
listed below. Anything else is `CHECK`, with a reason:

| Reason | Means |
| --- | --- |
| `no_address` | nothing was typed |
| `postcode_not_on_list` | no invited address has that postcode |
| `no_number_match` | no address at the postcode has those numbers |
| `flat_differs` | an address shares a number but not all of them |
| `part_missing` | what was typed is part of a longer invited address |
| `words_differ` | no address at the postcode is close enough: the words, the flat letter or floor, or the street type differ, or no number was typed and no name matches |
| `several_match` | more than one invited address fits |

The thresholds and word lists are in `MatchRules`, so they can be tuned
without touching the code that uses them.
`scripts/measure_address_matcher.py` measures the matcher against a Google
Sheet that a person has already reviewed, and prints counts and row
numbers, never an address. To look at the respondents behind the numbers, add
`--review-file scratchpad/review.txt`: the file shows what each one typed beside
the invited addresses at their postcode. `--review-rows 110 127` limits it to
those rows. That file holds people's addresses: keep it out of git, and delete
it when you have finished.

To see what another threshold would do, add `--word-threshold 70`.

**Rules that accept more ways of writing an address:**

- The flat may come after the house: `15 ELM ROAD, FLAT 3` is `FLAT 3, 15 ELM ROAD`,
  when a label or the word after a number shows which number is which.
- With no flat or room, one typed line that is the listed first line will do, if
  the other lines add no number. So a house name, a district or the address typed
  twice does no harm.
- Lines repeated by our address export are dropped:
  `FLAT 6, FLAT 1-7, ELM COURT, ELM COURT` is read as `FLAT 6, ELM COURT`.
- A closing line that matches nothing, such as a county, is ignored.
- The postcode written again in a line is ignored, in either address. One that is
  only digits, as in `NSW 2480`, is ignored only at the end of a line after the
  first, as anywhere else it could be a house number.
- `02` is `2`; `0/1` stays as it is.

**Rules that prevent a wrong `OK`:**

- Flat letters and floors must be the same, `UPSTAIRS` and `DOWNSTAIRS`
  included. One given by only one of the two addresses is a `CHECK`. The letter after `ROOM`, `STUDIO`, `SUITE` or `BLOCK`
  counts the same way, so `BLOCK E` is not `BLOCK A`.
- A flat is not a house: `3 OAK ROAD` is not `FLAT 3, ELM HOUSE, OAK ROAD`, and
  `16 OAK ROAD` is not `FLAT, 16 OAK ROAD`. The same number with and without
  the label is accepted, as below.
- Street types and compass words must not conflict.
- With no number typed, the listed first line must be there.
- Every significant word typed must be roughly like a listed word.
- Each typed line with a number must, taken alone, be at least 80% like the
  listed address. So a town typed as well cannot make up for another street:
  `5 WEST STREET, LITTLETON` is not `5 HIGH STREET, LITTLETON`, and
  `1 MILL LANE, UPPER TOWN` is not `1 HILL LANE, UPPER TOWN`.

**Accepted on purpose**, each of which can give an `OK` for another home:

- A number labelled as a flat by only one address: `5 OAK ROAD` is `OK` against
  `FLAT 5, OAK ROAD`, and the other way round. People often leave "Flat" out.
- A number on a later line of the listed address, when a typed line is the
  listed first line: `12 OAK ROAD` is `OK` against `12 OAK ROAD, FLOOR 2` and
  against `12 OAK ROAD, BUILDING 3`.
- A number with no street: `12` is `OK` against `12 OAK ROAD` when no other
  address at the postcode has a 12. Whether to keep this is undecided.

Looser and stricter sets of rules were compared before these were chosen. Two
rules were dropped because they earned too little: reading a typed `ROOM 8` as `FLAT 8`
(no `OK`s on three projects), and letting the `2-4` of `ELM COURT 2-4` be left
out (3 `OK`s, for the most code). Those addresses are a `CHECK`.

On three past UK projects, 898 respondents in all, these rules gave 112
`CHECK`s when measured, which was before the rule on lines with a number was
added. They give no `OK` to any of the 15 respondents who were really `BAD`.
Seven of those 15 had a postcode not on the list, so only
eight test the rules on numbers and words. Reviewers had marked 11 more as
`BAD` by mistake. Their spreadsheet showed at most six addresses at a postcode
and did not say when there were more, so look again at a `BAD` the matcher calls
`OK` before taking it as a fault in the matcher.

**Leave the city out of the address questions.** The postcode has to match
already, so a city that agrees says almost nothing, and one typed differently
from the list can cause a `CHECK`. On a project of 381 respondents, under earlier
rules, adding it took the `CHECK`s from 64 to 129.

**Outside the UK** the rules have been measured on one Australian project of 98
respondents: 15 `CHECK`s, where the spreadsheet formula gave 16, and no `OK` to
the one respondent who was `BAD`. An Australian postcode covers far more homes
than a UK one, so two suburbs sharing a postcode can have the same house number
and street name. Accepting the house and street on one line does not tell them
apart.

**A mistyped postcode is always `CHECK`**, even when the rest of the address is
exact. `suggest_addresses` is what finds the likely match for the reviewer. It
is used whenever nothing at the postcode typed has both the numbers and the
words, as a typo can land on another postcode that is on the list. In Australia
that is likely: typed with a wrong postcode from the list, only 1 in about
90,000 tries was given an `OK`, and the right address was nearly always the first
suggestion.

The suggestions do not come from reading the whole list. `suggest_addresses`
only ever offers an address that shares a piece of a number with the one typed
or, when no number was typed, the first three letters of a word. Each invited
address is stored with those **search keys** (`listed_search_keys`), and
`get_sharing_search_keys` finds the addresses that share one with what was
typed (`entered_search_keys`). At most 1,000 are read, and the matcher picks
the suggestions from them. When more than 1,000 share a key, those kept are the
ones with every number typed, then the most words in common, then the postcode
most like the one typed.

The postcode is not optional. Without it, a house number and street shared by
two places would be an `OK`, and nobody would look at it.

**The matcher must not raise.** A registration must never fail because of the
check, and the write paths do not wrap the matcher in a `try`. Any input gives
a result, and `TestTheMatcherIsTotal` holds it to that with hostile input. Keep
that test passing rather than adding an `except`.

**Speed.** A whole-pool recheck asks about the same postcode's addresses again
and again. `PreparedAddresses` reads a set of addresses into numbers and words
once, and `check_address(..., rank_candidates=False)` skips comparing words
where the verdict cannot use them. How alike two words are is cached, because a
postcode's addresses repeat the same words. Rechecking 2,000 respondents against 30,000
addresses in 30 postcodes takes under ten seconds. Both paths must give the same
verdict: `TestCheckingManyAgainstTheSameAddresses` runs every case both ways.

## The data

| Table | Holds |
| --- | --- |
| `invited_addresses` | one row per invited address: the postcode and lines as supplied, `postcode_key` (upper case, no spaces) to look them up by, and the search keys `number_parts` and `word_starts` to find them by when the postcode is wrong |
| `address_check_settings` | one row per project that has set the check up: `enabled`, the postcode question, the address line questions. Reached as `assembly.address_check`, which is `None` until then |
| `respondents` | the four columns above. `address_check_matched_id` is a foreign key with `ON DELETE SET NULL` |

An invited address is **personal data**. See
[Personal Data](personal-data.md#invited-addresses).

## The services

Three modules, each with its own callers and permissions.

**`invited_address_service.py`** - the list.

- An upload is a CSV with the postcode in the first column and the address
  lines after it. It needs no heading row; a first row that is plainly a heading
  is skipped. The file is read in memory and never stored.
- `read_invite_table` drops a postcode repeated at the end of a row and keeps
  rows that are the same address once. It keeps a row with no postcode, which
  can never match. It refuses the file if a row has a cell over 255 characters,
  a postcode cell over 32, or more than 12 address lines, or if there are more
  than 200,000 rows.
- `replace_invited_addresses` treats the file as the whole list but applies it
  as a **difference**: an address in both keeps its row and its id. Respondents
  point at the address they matched, and wiping the table would cut every link.
- `preview_invited_addresses` says what an upload would do without doing it.
- `invited_addresses_table` gives the list back in the upload format.
- `delete_invited_addresses` deletes the list and switches the check off. What
  was worked out and decided about each respondent is kept.

**`address_check_service.py`** - settings, the switch, and applying the check.

- `set_address_check_questions`, `enable_address_check`, `disable_address_check`.
  The check cannot be switched on until the questions are chosen and there are
  invited addresses, and not at all for a project whose respondents are in a
  Google Sheet.
- `apply_address_check(respondent, context)` checks one respondent.
- `recheck_pool(uow, assembly_id, caused_by=...)` checks everyone again. It runs
  when the check is switched on, when the list is replaced, and when the
  address questions change.

**`address_review_service.py`** - a person's decisions.

- `address_review_queue` gives one page of who is waiting and the total;
  `get_address_review` gives what a reviewer needs for one of them, and stores
  nothing.
- `decide_address_check` records `OK` or `BAD`. The note is optional.
- `clear_address_check_decision` undoes it.

**Three counts that differ on purpose.** The review queue holds those waiting
in `POOL` or `TEST_SUBMISSION`. `address_check_counts`, for the Selection tab,
counts `POOL` only, as only they can be selected. The recheck's report counts
every respondent who has not been deleted, as it checks them all. A screen
that shows two of these side by side should say what each one counts.

## Rules a change must keep

**Off is inert.** While a project's check is off, nothing runs the matcher
and the selection ignores the columns. Whatever is stored from an earlier "on"
period is kept and may be stale; switching on rechecks everyone. The services
ask `address_check_is_on` or get `None` for a context, and do nothing. The one
thing that reads the columns while off is `get_address_check_overview`, which
gives the stored counts to anyone who may view the project.

**Every way a respondent is created or edited runs the check.** There are four
today: `create_respondent`, `import_respondents_from_rows`, a registration
submission, and `update_respondent`. Each calls `apply_address_check` directly
after `apply_derivations`, except the import, which calls
`apply_address_check_to_new` once for all its rows after its loop. A fifth
must do the same. Cloning respondents copies the stored results and runs
neither. If one forgets, its
respondents stay "not checked" - which keeps them out of a selection and puts
them in the review queue, so the mistake is visible rather than silent.

**An edit to the address clears a decision made about the old one.**
`update_respondent` compares the answers the check reads before and after the
edit. If they changed, the matcher runs and any decision is cleared, with a
comment in the editor's name. An edit to anything else leaves the check alone.

**A recheck keeps decisions, with one exception.** A decision of `BAD` is
cleared when the matcher's verdict *changes* to `OK` in that recheck - the
address was added to the list - with a comment in the name of whoever caused
the recheck. A `BAD` given to someone whose address matched all along is left
alone: that is the leaked link whose user typed a real invited address.

**Only a decision writes a comment.** A decision set, changed or cleared adds a
comment with the action `RespondentAction.ADDRESS_CHECK`. A calculated value
changing does not: like a recomputed derivation, it is not a person's act.

**A question the check reads cannot be deleted**, whether the check is on or
off. `delete_field` refuses. A question cannot be given a key that is one of
the check's own names, such as `address_check`: `add_field` refuses.

**Changing the invited addresses and checking a respondent take turns.**
`uow.lock_invited_addresses(assembly_id)` is held by an upload, a delete and a
whole-pool recheck. The write paths take it `shared`, by loading their context
with `for_write=True`. So a registration made during an upload waits for it,
and is then checked against the new list. Without the lock its result could
name an address the upload was deleting, and the registration would fail. Two
uploads at once also wait for each other, and an address that still ends up
stored twice is kept once by the next upload.

**The search keys are the matcher's reading of the address, stored.** They are
worked out when an `InvitedAddress` is made, with the default rules. A change
to how the matcher reads numbers, or to the abbreviations (which change how a
word starts: `RD` is stored as `ROA`), leaves the stored keys out of date, and
an address is then missing from the suggestions with no error. Such a change
needs a data migration that works the keys out again. A test in
`tests/unit/domain/test_address_matching.py` pins that looking up by the keys
loses no suggestion.

**No address or postcode in a log line.** Counts and ids only.

## The gate

With the check on, a respondent is available for selection only if their
address check is `OK`. `CHECK`, `BAD` and not checked are all out.

The rule is stated once on each side: `Respondent.is_available_for_selection`
and `_available_for_selection` in `adapters/sql_repository.py`. Both take a
required `address_check: bool` - whether the check applies - as do
`count_available_for_selection`, `get_attribute_value_available_counts`,
`OpenDLPDataAdapter` and `load_db_selection_data`. Leaving it out is a type
error, so a new caller cannot forget the gate. Callers that are not a selection
run pass `address_check_is_on(uow, assembly_id)`.

A selection run is different, because the person starting it may leave the
check out of that one run (`apply_address_check=False`). When a run starts,
whether the check applies and the counts at that moment go into the run record:

```python
settings_used["address_check"] = {"applied": True, "ok": 240, "waiting": 12, "bad": 5}
```

The worker reads `applied` from the record
(`selection_run.run_applies_address_check`). So the history cannot disagree
with what the run did, and the Celery task's signature is the same on either
side of a deploy. No key means the project's check was off.

The people already holding a place in a replacement selection are not gated.
A test selection is gated exactly as a real one is.

## Permissions

| Permission | Covers | While archived |
| --- | --- | --- |
| `MANAGE_ADDRESS_CHECK` | the questions, uploading the list, the switch | withheld |
| `REVIEW_ADDRESS_CHECK` | the queue, a review, deciding and undoing | withheld |
| `EXPORT_INVITED_ADDRESSES` | downloading the list | stays |
| `DELETE_INVITED_ADDRESSES` | deleting the list | stays |

Project managers and admins hold them today. Which roles hold a permission can
change: [Roles and Permissions](roles-and-permissions.md) is where to look.

## Cloning a project

- **Without respondents:** the address questions are copied if the questions
  are, with the check off. No invited addresses.
- **With respondents:** the invited addresses are copied too, under new ids,
  with each respondent's match pointing at the copy, and the check left on if
  it was on. Cloning respondents is for training and demonstration data only;
  on a real project it would make a second copy of a list of real addresses.
  The addresses are left out, and the check left off, for someone who may not
  download them from the source: whoever clones a project manages the copy, and
  could download them there.

## Deploying it

The comment action `RespondentAction.ADDRESS_CHECK` is stored as text. A
release that does not know it cannot load a respondent whose comments contain
it. So no route that can switch the check on may be reachable until a release
that knows the action is fully out. There are no routes yet. When they are
built they must go behind a feature flag for that reason, which the
[UI plan](agent/1335-address-check/ui-plan.md) calls `FF_ADDRESS_CHECK`. The
services do not read a flag, because with no way to switch a project's check
on, everything here is inert.
