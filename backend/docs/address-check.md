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

`domain/address_matching.py`. Plain Python: no database, no Flask.

- `check_address(entered, candidates)` gives the verdict. `candidates` must be
  the invited addresses **at the respondent's postcode**. A different postcode
  is never matched automatically, which is also what keeps the check cheap.
- `suggest_addresses(entered, addresses)` ranks likely addresses from any set,
  for a person reviewing a `CHECK` whose postcode may be the mistake. It never
  produces a verdict.

The rule is strict on numbers and forgiving on words. To be `OK`, exactly one
invited address at the postcode must have the same number tokens ("2/12" is not
"12/2", "42" is not "42B"), and words at least 80% alike ("Victoia Rd" finds
"VICTORIA ROAD"). The numbers must be in the same order, unless the words beside
them show which is the flat and which the house. With no numbers typed, the bar is 95%.
Flat letters, floors, house names and street types have rules of their own,
listed under the options below. Anything else is `CHECK`, with a reason:

| Reason | Means |
| --- | --- |
| `no_address` | nothing was typed |
| `postcode_not_on_list` | no invited address has that postcode |
| `no_number_match` | no address at the postcode has those numbers |
| `flat_differs` | an address shares a number but not all of them |
| `part_missing` | what was typed is part of a longer invited address |
| `words_differ` | the numbers match but the words, the flat letter or floor, or the street type do not |
| `several_match` | more than one invited address fits |

Every threshold and word list is in `MatchRules`, so the rules can be tuned
without touching the code that uses them.
`scripts/measure_address_matcher.py` measures the matcher against a Google
Sheet that a person has already reviewed, and prints counts and row
numbers, never an address. To look at the respondents behind the numbers, add
`--review-file scratchpad/review.txt`: the file shows what each one typed beside
the invited addresses at their postcode. `--review-rows 110 127` limits it to
those rows. That file holds people's addresses: keep it out of git, and delete
it when you have finished.

`MATCH_OPTIONS` holds sets of rules, each adding to the one before. **Option 5
is in use** (`DEFAULT_OPTION`). Pass `--option 5 --option 4` to the script to
compare them on one sheet. Options 0 to 4 go from loosest to strictest. Option 5
says OK to more ways of writing the same address than option 4, and tells a flat
from a house better.

| Option | Adds |
| --- | --- |
| 0 | nothing: the numbers and the word score only |
| 1 | flat letters and floors must not conflict; with no number typed, the listed first line must be there; a closing line matching nothing, such as a county, is ignored |
| 2 | every significant word typed must be roughly like a listed word |
| 3 | a flat letter or floor given by only one of the two addresses is a CHECK |
| 4 | street types and compass words must not conflict |
| 5 | the rules below |

Option 5 adds these to option 4. Each is a separate setting in `MatchRules`:

| Setting | Effect |
| --- | --- |
| `drop_repeated_parts` | `FLAT 6, FLAT 1-7, ELM COURT, ELM COURT` is read as `FLAT 6, ELM COURT`. Our address export writes flats in shared buildings this way |
| `building_numbers_optional` | the `2-4` of `FLAT 1, ELM COURT 2-4, OAK ROAD` and the `13B-13C` of `13C, 13B-13C OAK ROAD` may be left out |
| `ignore_leading_zeros` | `02` is `2`; `0/1` stays as it is |
| `room_is_flat` | `ROOM 8` is `FLAT 8`, unless the address has both words: then the room is inside the flat |
| `number_rule` is `NEXT_WORD` | `15 ELM ROAD, FLAT 3` is `FLAT 3, 15 ELM ROAD`, when a label or the word after a number shows which number is which |
| `first_line_is_enough` | with no flat or room, the words after a first line that agrees are not compared |
| `flat_labels_must_agree` | `3 OAK ROAD` is not `FLAT 3, ELM HOUSE, OAK ROAD`, and `16 OAK ROAD` is not `FLAT, 16 OAK ROAD` |

On three past UK projects, 898 respondents in all, option 4 gave 159 `CHECK`s
and option 5 gave 121. Neither gave an `OK` to any of the 15 respondents who
were really `BAD`. Seven of those 15 had a postcode not on the list, so only
eight test the rules on numbers and words. Reviewers had marked 11 more as
`BAD` by mistake. Their spreadsheet showed at most six addresses at a postcode
and did not say when there were more, so look again at a `BAD` the matcher calls
`OK` before taking it as a fault in the matcher.

**Leave the city out of the address questions.** The postcode has to match
already, so a city that agrees says almost nothing, and one typed differently
from the list causes a `CHECK`. On the 381-respondent project, adding it took option 4
from 64 `CHECK`s to 129.

**Not yet measured outside the UK.** An Australian postcode covers far more homes
than a UK one, so two suburbs sharing a postcode can have the same house number
and street name. `first_line_is_enough` would not tell them apart. Measure it on
a reviewed Australian project before relying on it there.

**A mistyped postcode is always `CHECK`**, even when the rest of the address is
exact. `suggest_addresses` is what finds the likely match for the reviewer.

**The matcher must not raise.** A registration must never fail because of the
check, and the write paths do not wrap the matcher in a `try`. Any input gives
a result, and `TestTheMatcherIsTotal` holds it to that with hostile input. Keep
that test passing rather than adding an `except`.

**Speed.** A whole-pool recheck asks about the same postcode's addresses again
and again. `PreparedAddresses` reads a set of addresses into numbers and words
once, and `check_address(..., rank_candidates=False)` skips comparing words
where the verdict cannot use them. Rechecking 2,000 respondents against 30,000
addresses in 30 postcodes takes under ten seconds. Both paths must give the same
verdict: `TestCheckingManyAgainstTheSameAddresses` runs every case both ways.

## The data

| Table | Holds |
| --- | --- |
| `invited_addresses` | one row per invited address: the postcode and lines as supplied, and `postcode_key` (upper case, no spaces) to look them up by |
| `address_check_settings` | one row per project that has set the check up: `enabled`, the postcode question, the address line questions. Reached as `assembly.address_check`, which is `None` until then |
| `respondents` | the four columns above. `address_check_matched_id` is a foreign key with `ON DELETE SET NULL` |

An invited address is **personal data**. See
[Personal Data](personal-data.md#invited-addresses).

## The services

Three modules, each with its own callers and permissions.

**`invited_address_service.py`** - the list.

- An upload is a CSV with the postcode in the first column and the address
  lines after it, with no heading row. The file is read in memory and never
  stored.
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

- `address_review_queue` lists who is waiting; `get_address_review` gives what
  a reviewer needs for one of them, and stores nothing.
- `decide_address_check` records `OK` or `BAD`. The note is optional.
- `clear_address_check_decision` undoes it.

## Rules a change must keep

**Off is inert.** While a project's check is off, nothing runs the matcher,
nothing reads the columns, and the selection ignores them. Whatever is stored
from an earlier "on" period is kept and may be stale; switching on rechecks
everyone. The services ask `address_check_is_on` or get `None` for a context,
and do nothing.

**Every way a respondent is created or edited runs the check.** There are four
today: `create_respondent`, `import_respondents_from_rows`, a registration
submission, and `update_respondent`. Each calls `apply_address_check` directly
after `apply_derivations`. A fifth must do the same. If one forgets, its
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
off. `delete_field` refuses.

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

Only an assembly manager holds them. See
[Roles and Permissions](roles-and-permissions.md).

## Cloning a project

- **Without respondents:** the address questions are copied if the questions
  are, with the check off. No invited addresses.
- **With respondents:** the invited addresses are copied too, under new ids,
  with each respondent's match pointing at the copy, and the check left on if
  it was on. Cloning respondents is for training and demonstration data only;
  on a real project it would make a second copy of a list of real addresses.

## Deploying it

The comment action `RespondentAction.ADDRESS_CHECK` is stored as text. A
release that does not know it cannot load a respondent whose comments contain
it. So no route that can switch the check on may be reachable until a release
that knows the action is fully out. The routes go behind the `FF_ADDRESS_CHECK`
feature flag for that reason; the services do not read it, because with no way
to switch a project's check on, everything here is inert.
