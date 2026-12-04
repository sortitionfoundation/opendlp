# Address Check — Research

**Status:** Reviewed twice — the decisions taken and the team's answers are in [§12](#12-decisions-and-open-questions), with the few questions that remain. Nothing implemented
**Date:** 2026-11-27, revised 2026-12-01 and 2026-12-04 after review
**Issue:** 1335
**Scope:** How OpenDLP could check that a respondent registered from an address an invitation was posted to: where the invited addresses live, how matching works, where the result is stored, how a human reviews it, and how it keeps people out of selection. The options are kept for the record, with the decision taken where there is one; the questions still to put to the team are in [§12](#12-decisions-and-open-questions).

All addresses in this document are made up.

---

## 1. Summary

An address check has four parts, and they can be decided fairly independently:

1. **The invited addresses** — a per-project list, uploaded as a CSV.
2. **The matcher** — code that compares what a respondent typed with that list and says `OK` or `CHECK`.
3. **The review** — a person turns each `CHECK` into `OK` or `BAD`.
4. **The gate** — only `OK` respondents reach the selection algorithm.

Where each question stands, with the reasoning in the sections below:

| Question                             | Answer                                                                                                                                            | Status                                 | Section |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- | ------- |
| Is the address check a target?       | **No.** Filter before selection, next to `eligible` and `can_attend`.                                                                             | **Decided**                            | §6      |
| What about `CHECK` at selection?     | Excluded, with a warning and the count on the Selection tab. Selection is not blocked.                                                            | **Decided**                            | §6      |
| Is it a derived (computed) question? | **No.** Dedicated fields on the respondent; who and when go in the respondent's comments.                                                         | Shape agreed, columns proposed         | §5      |
| Who reviews?                         | Assembly managers only, for now. A decision can be changed later. The registrant is never told.                                                   | **Decided**                            | §8      |
| Where do invited addresses live?     | A new table, one row per address, keyed by project and normalised postcode. The uploaded file is parsed in memory and not kept.                   | Recommended                            | §4      |
| How do we match?                     | Our own code, in the domain layer: narrow by postcode, compare the numbers in the address **exactly**, compare the words fuzzily. No new library. | Recommended; rules wait on measurement | §3      |
| UK only?                             | **No.** It must work for Australia from the start, where a postcode narrows very little.                                                          | **Decided**                            | §3      |
| Can the matcher ever say `BAD`?      | **No.** It says `OK` or `CHECK`. Only a person says `BAD`.                                                                                        | Recommended                            | §3      |
| Can the check be relaxed?            | Switched off for one selection, or individuals let through by a reviewer. No "at most N `BAD`" quota.                                             | **Decided**                            | §6      |
| Which questions are the address?     | An explicit setting: one postcode question plus an ordered list of address-line questions. Not CSV-header matching.                               | Recommended                            | §7      |
| A code on each letter instead?       | **No.** Identical letters keep the mailing cheap.                                                                                                 | **Decided**                            | §9      |

What the team's answers changed, in short (§12 has each answer):

- **About one respondent in five is `CHECK` today, and about 85% of those turn out to be fine** (§2). The matcher's main job is to stop asking about addresses that are plainly right; the pool is a few hundred people, so nothing here is a performance problem in the UK.
- **Reviewers fail open.** "We don't want to accidentally exclude legitimate respondents." A reviewer may say `OK` on judgement, with or without pointing at an invited address (§8).
- **Reviewers mostly leave the address as typed**, so "OK — it is this one" is the main button and "Use this address" the occasional one (§8).
- **The worst review job is a mistyped postcode**, which today means searching the whole address file by hand. Finding candidates across the whole list is therefore a requirement, not a nicety (§3, §8).
- **The UK invite file has no header row**, and up to seven address lines (§4).

Still to do before the matcher's rules are settled:

- **Measure the matcher.** We now know the size of the queue the formula produces. What we do not know is how a candidate matcher compares: how many of those `CHECK`s it clears, and whether any address it calls `OK` was one a person marked `BAD`. The past "our working version" spreadsheets can tell us (§10).

---

## 2. What exists today

### In the spreadsheet

The current check lives in spreadsheet formulas, and there are two of them: one for UK projects and one for Australian ones.

**The UK formula.** From the Gemini write-up of one "our working version" sheet (`gemini-sheets-write-up.md`; treat the detail as approximate — see the note below):

1. Take the first token of `address_line_1` (`42b`), or `FLAT <id>` if the line starts with "Flat".
2. Normalise the postcode to standard UK spacing.
3. Look up every invited address at that postcode on the `UK Delivery Addresses` tab — up to six of them (columns `DF:DK`).
4. `ok` if the token appears at the start of one of those addresses, otherwise `CHECK`.
5. A person reviews each `CHECK` and overwrites it with `ok` or `BAD`.
6. An `address_check` target with `BAD` at `min = max = 0` keeps the `BAD` rows out.

What that does well: it is strict about the house number (`42` never matches `42B`), it only compares within a postcode, and it never says `BAD` by itself.

Where it falls short:

- **Only the first token of the first line is read.** "Rose Cottage, 12 High Street" and "The Old Bakery 3 Mill Lane" go to `CHECK` even when number 12 or 3 was invited. Anything after the first token is ignored, so a street typo is never noticed either way.
- **A mistyped postcode gives `CHECK` with nothing to compare against**, so the reviewer has to go hunting.
- **"42 b" is read as "42"**, which is a false `ok` if 42 was invited and 42B was not.
- **Six addresses per postcode is a hard limit** of the column layout.
- **It assumes the number comes first**, which is a UK and Australian habit. "Fő utca 12." and "Hauptstraße 5" would always be `CHECK`.

**The Australian formula.** An Australian postcode covers a suburb or a town, so "look up the few addresses at this postcode" does not work, and the team wrote a different check (`gemini-sheets-write-up-aus.md`, which quotes the formulas):

1. Respondent side: take `primary_address1` and drop its last word — normally the street type. "42 Wallaby Way" becomes "42 Wallaby".
2. Invite side: the `Aus Delivery Addresses` tab has street and suburb in one cell ("100 EXAMPLE RD NORTH, FAKETOWN"). Take what comes before the first comma, drop a trailing NORTH / SOUTH / EAST / WEST, then drop the last word: "100 EXAMPLE".
3. `ok` if the respondent's string equals any invite string, ignoring case. Otherwise `check`.

The idea is sound and worth keeping: the street type is the part people abbreviate (St, Str, Street), so leave it out and compare the number and the street name. Where it falls short:

- **Neither the postcode nor the suburb is used.** The comparison is against the whole list, so 42 Wallaby Way in one suburb vouches for 42 Wallaby Road in another. That is a false `ok`.
- **A street with a one-word name loses the name.** "42 Broadway" becomes "42", and then matches any other invited address whose street part reduces to "42".
- **The compass word is only removed on the invite side.** A respondent who types "100 Example Rd North" is left with "100 Example Rd", which does not match "100 EXAMPLE".
- **Units have to be written the same way.** "Unit 5 12 Sample St" and "5/12 Sample St" do not match.
- **Only line 1 is read**, and it has to hold the street and nothing after it.

Both formulas say something useful about the design in §3: the UK one that the number must match exactly, the Australian one that the street type is noise and that the check cannot rely on the postcode to narrow things down.

A note on the source: the Gemini write-up is a description of formulas, not the formulas. Its example table has shifted columns and its Python differs from its own prose in small ways (it tests "contains FLAT" where the prose says "starts with"). Before we claim parity with the spreadsheet we should read the actual formulas in a real sheet. The Australian write-up quotes its formulas, so it is on firmer ground.

### What the check produces today

Counts from five recent jobs:

| Project | Respondents | `CHECK` | `BAD` | `CHECK` share | `BAD` share of `CHECK` |
| ------- | ----------- | ------- | ----- | ------------- | ---------------------- |
| E       | 282         | 75      | 19    | 27%           | 25%                    |
| SGPP    | 376         | 79      | 10    | 21%           | 13%                    |
| AD      | 122         | 15      | 0     | 12%           | 0%                     |
| LC      | 382         | 60      | 7     | 16%           | 12%                    |
| UHD     | 98          | 16      | 1     | 16%           | 6%                     |
| All     | 1,260       | 245     | 37    | 19%           | 15%                    |

(I have read `CHECK` as the number the formula flagged before review, and every `BAD` as one of those — to confirm, §12.)

What follows from them:

- **The review queue is real work:** 15 to 80 addresses a project, about one respondent in five.
- **Most of it is wasted.** About 85% of `CHECK`s end as `OK`. The formula is asking a person to confirm addresses that are right but written differently. That is the share a better matcher can take away.
- **`BAD` is rare** — 37 people in 1,260, about 3% — but it varies a lot between projects (none in AD, 19 in E), which fits the team's account of what `BAD` is: now and then a link escapes and uninvited people arrive in a batch (§12).
- **Pools are small.** A few hundred respondents, not thousands. Rechecking a whole pool is quick, and nothing about the respondent side needs to be built for scale.

The explainer `docs/explainers/fields-and-targets.html` describes the check as a two-value result (`OK` / `BAD`) enforced by a zero target. It leaves out `CHECK` and the human step. It will need updating once we decide the design; I have not touched it.

### In OpenDLP

Nothing does address checking today. The pieces that matter:

- **There is no "address" concept.** Address questions are ordinary text questions (`RespondentFieldDefinition`, `FieldType.TEXT`), and their answers are keys in `Respondent.attributes`. Nothing marks a question as "address line 1" or "postcode".
- **`check_same_address` is a different feature.** It stops two people from one household both being selected. `SelectionSettings.check_same_address_cols` names the columns, and the sortition library compares them by lower-cased string equality (`people.py::_address_tuple`). It knows nothing about an invite list. It is, though, a second place where a project says "these columns are the address" — see §7.
- **Selection already has a gate.** `OpenDLPDataAdapter.read_people_data` loads respondents with `status=POOL, eligible_only=True`, which drops anyone with `eligible` or `can_attend` explicitly `False`. That is exactly the kind of filter the address check needs.
- **Computed questions** (issue 793) are the nearest existing pattern: a rule, a source question, a value written into `attributes` on all four respondent write paths (registration, CSV import, backoffice create, backoffice edit), and a recompute over the whole pool. The "Map postcode to value" kind stores an uploaded lookup table in `respondent_field_mapping_entries` and already normalises postcodes (`normalise_lookup_key`: upper-case, no whitespace).
- **CSV handling** is in `service_layer/tabular_data.py` (`rows_from_csv`, `clean_table`), used by every upload. `upload_large_mapping` is a good model: parse in memory, resolve columns by header then by position, store rows only, return a report.
- **Google Sheets projects** keep no respondents in the database, so none of this applies to them. Their address check stays in the spreadsheet.

---

## 3. The matcher

### What it has to cope with

- Lines split differently ("Flat 2" on line 1 or line 2).
- Abbreviations (St / Street, Rd / Road, Ave / Avenue, Apt / Flat).
- Case, punctuation, whitespace.
- Parts left out (no street name, no building name, "Flat" dropped: "2 Oak Mansions").
- Typos, in the address and in the postcode.
- Named houses with no number.
- Flat notations: "Flat 2", "2/1", "1F2", "42B", "42 b". The team singles out **Scottish flats** as the hard case: the same flat is written several ways ("Flat 2/1", "2/1", "2F1", and by position on the floor), and reviewers sometimes rewrite them to one form by hand.
- Australian units: "Unit 5 12 Sample St", "5/12 Sample St", "U5/12 Sample St".
- Other countries: number after the street, different abbreviations, and postcodes that cover a whole town.

It also has to respect two things the team told us about how the check is used (§12):

- **The people it exists to catch are often very close to a real address** — a neighbour shown the letter, or a letter delivered next door. So "nearly the same address" must never be `OK`. Nearness shows in the number, which is why the number is compared exactly.
- **A reviewer may still decide that near is near enough** — the list says "7B Some Street" and everyone, including the respondent, calls it "7 Some Street". That call belongs to a person. The matcher's part is to say `CHECK` and put 7B at the top of the suggestions.

### The shape I would build

A pure function in the domain layer: `(entered address lines, entered postcode, invited addresses) -> result`, where the result carries the verdict, the best candidate (if any) and a short machine-readable reason. No database, no Flask, easy to unit test with a table of cases.

1. **Normalise both sides the same way.** Upper-case, strip punctuation, collapse whitespace, join the address lines into one string, glue a lone letter to the number before it ("42 b" → "42B"), apply a small abbreviation table.
2. **Narrow by postcode.** Candidates are the invited addresses with the same normalised postcode. In the UK that is usually one to six; in Australia it can be most of the list, which the next two steps deal with.
3. **Split each address into number tokens and word tokens.** A number token is anything containing a digit: `42`, `42B`, `2/1`, `12-14`.
4. **Compare the numbers exactly.** The number tokens must be the same. This is the rule that carries most of the weight, and it is also what keeps a large candidate set manageable: of several hundred addresses in an Australian postcode, only a few share the respondent's numbers.
5. **Compare the words fuzzily**, with a similarity score, to catch typos and missing parts. Street-type words (Street, Road, Way, and their abbreviations) should count for little or nothing — the Australian formula's lesson (§2).
6. **Decide:**
   - exactly one candidate has matching numbers and similar enough words → `OK`
   - anything else → `CHECK`, with the closest candidates attached for the reviewer

`CHECK` reasons worth distinguishing, because they tell the reviewer what to look at: postcode not on the list; postcode on the list but no number matches; numbers match but the words differ; more than one candidate fits; no address entered. They also sort the queue: the team's account of `BAD` (§12) maps onto "postcode not on the list" (a leaked link, an address outside the area) and "no address entered", and those are the ones a bulk action would be used on.

**One open rule: is "the same numbers" a set or a sequence?** "Unit 5 12 Sample St" and "5/12 Sample St" are the same address, which argues for breaking `5/12` into 5 and 12. But a Scottish "2/1" and "1/2" are different flats, so the order has to count; and "Flat 2, 12 Elm Road" against "12 Elm Road, Flat 2" argues that it should not. I do not think this can be settled by thinking about it. It is the first thing to try on real data (§10), and a table of Scottish and Australian cases belongs in the matcher's tests from the start.

**The matcher never returns `BAD`.** A postcode that is not on the list is very likely a real mismatch, but it is also what a one-character postcode typo looks like. The costs are not symmetric: a wrong `CHECK` costs a reviewer a few seconds, a wrong `BAD` silently drops an invited person from the lottery. If the queue of "postcode not on the list" rows turns out to be large, the answer is a bulk action in the review screen, not an automatic verdict.

**When the postcode is not on the list, search the whole list.** The team names this as the painful case today: a typo in the postcode, and the reviewer has to search the full address file for bits of the address. So the matcher falls back to every invited address in the project, keeps those with the same numbers, ranks them by the words, and offers the best few. Still `CHECK` — a different postcode is never matched automatically — but the reviewer starts with the likely address in front of them. Invited postcodes one edit away from the one typed can be ranked first. At a few hundred respondents and a few tens of thousands of addresses this is affordable: the number filter is cheap, and only its survivors are scored.

**Failing open.** The team's principle is "we don't want to accidentally exclude legitimate respondents", and when a match is ambiguous the reviewer gives the benefit of the doubt. For the matcher that argues two things. It confirms that `BAD` is never automatic. And it sets where to be strict: an automatic `OK` is the one verdict no person looks at, so the matcher should say `OK` only when it is sure, and send everything else to a person who can be generous. The numbers in §2 say there is plenty of room to do that and still shrink the queue.

### A small spike

I ran eighteen made-up pairs through the normalisation above, scoring the words with Python's built-in `difflib` and with RapidFuzz. A selection:

| Entered                         | Invited                         | Same address? | Numbers equal | Word similarity |
| ------------------------------- | ------------------------------- | ------------- | ------------- | --------------- |
| 42 b High St.                   | 42B HIGH STREET                 | yes           | yes           | 100             |
| 42 High Street                  | 42B HIGH STREET                 | no            | **no**        | 100             |
| 51 Victoria Road                | 15 VICTORIA ROAD                | no            | **no**        | 100             |
| Flat 3, Oak Mansions, 12 Elm Rd | FLAT 2 OAK MANSIONS 12 ELM ROAD | no            | **no**        | 100             |
| 15 Victoia Rd                   | 15 VICTORIA ROAD                | yes           | yes           | 96              |
| 15 Albert Road                  | 15 VICTORIA ROAD                | no            | yes           | 50              |
| Flat 2 Oak Mansions             | FLAT 2 OAK MANSIONS 12 ELM ROAD | probably      | no            | 79              |
| Meadowview Cotage, Church Ln    | MEADOW VIEW COTTAGE CHURCH LANE | yes           | yes (none)    | 97              |
| Rose Cottage, Church Lane       | MEADOW VIEW COTTAGE CHURCH LANE | no            | yes (none)    | 80              |
| Fő u. 12                        | FŐ UTCA 12                      | yes           | yes           | 73              |
| Hauptstr. 5a                    | HAUPTSTRASSE 5A                 | yes           | yes           | 80              |

What this shows:

- **Text similarity cannot see the difference that matters most.** 42 against 42B, 15 against 51 and Flat 2 against Flat 3 all score 100 on the words. An off-the-shelf "fuzzy match the whole string" approach would wave them through or need a threshold so high it is useless. The exact number comparison is what makes this work.
- **Once the numbers agree, the words need only a loose threshold.** A typo'd street (96) is far from a different street (50).
- **Named houses are the weak spot.** With no number to anchor on, a different cottage on the same lane scores 80 — higher than a correct Hungarian address with an abbreviated street (73). Addresses with no number tokens need a stricter rule than addresses with them, and will produce most of the honest `CHECK`s.
- **Missing parts break strict number equality.** "Flat 2 Oak Mansions" lacks the building's street number. Whether "the entered numbers are a subset of one candidate's, and of no other candidate's" should count as `OK` is a judgement call I would settle with real data (§10).
- **`difflib` and RapidFuzz gave identical scores** on every pair. They differ in speed: 30,000 comparisons took 293 ms in `difflib` and 6 ms in RapidFuzz. With postcode narrowing we do a handful of comparisons per respondent, so speed is irrelevant.

The spike script was a throwaway and is not in the repository.

### Libraries

| Option                                 | What it gives                                                        | Verdict                                                                                                                                                                                                  |
| -------------------------------------- | -------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Standard library (`difflib`, `re`)     | A similarity ratio, and everything needed for normalising            | **Enough for a first version.** No new dependency.                                                                                                                                                       |
| RapidFuzz                              | Fast similarity scores, token-set and partial ratios, edit distances | Mature, MIT-licensed, has Python 3.14 wheels (3.14.6 installed cleanly here). Worth adding only if we need speed (matching without postcode narrowing) or the token-set scorers. Would need your say-so. |
| libpostal (`postal`)                   | Proper international address parsing and abbreviation expansion      | The best at what it does, but a C library with roughly 2 GB of model data. Too heavy for our images and our problem.                                                                                     |
| `uk_address_matcher`, Splink, `dedupe` | Probabilistic record linkage at national scale                       | Built for matching millions of messy records with no reliable postcode. We have a short list and a postcode. Overkill.                                                                                   |
| `usaddress`, `pyap`                    | Address parsing                                                      | US-centred. Not useful.                                                                                                                                                                                  |
| Paid lookup APIs (address finders)     | The respondent picks a canonical address; matching becomes exact     | See §9. Costs money, adds a third-party script to the registration page, and differs per country.                                                                                                        |

My recommendation is our own code. The hard part of this problem is the rules (what counts as a number token, when a missing part is acceptable), and no library supplies those. A similarity score is the easy part and the standard library has one.

### Other countries

**Decided: this has to work outside the UK from the start.** Australia is the live case — the team already runs a separate spreadsheet formula for it (§2).

The UK habit of "postcode narrows it to a few doors" does not travel. A Hungarian or Australian four-digit postcode covers a town or suburb, so the candidate set could be hundreds of addresses; a Dutch postcode plus house number is unique; an Irish Eircode is unique by itself.

The token approach copes, because it does not depend on where the number sits or on how small the postcode area is — it just has more candidates to rank, and leans harder on the street name. It is the Australian formula's "number plus street name" comparison with the two holes closed: the postcode still narrows where there is one, and the street name is scored, not required to be identical. I would aim for one matcher with no "country" switch, and add one only if measurement shows the countries need different rules. The consequences:

- **The invite list may have no postcode column.** The Australian tab, as described, holds "street, suburb" in one cell. Whether the file also carries a postcode is a question for the team (§12). If it does not, the matcher compares against the whole list — the same path as the postcode-typo fallback above — and the suburb becomes the thing that tells two streets of the same name apart.
- **A whole-pool recheck is no longer trivially fast.** Scoring every respondent against every address would be millions of comparisons; filtering on the numbers first brings it back to a handful each. The recheck should be written that way from the start, and timed on an Australian-sized list before we decide whether it needs a background task (§4).
- Compass words (North, South, East, West) join the street types as words that count for little.

- The abbreviation table has to be per-language and small, and the matcher should work acceptably without it.
- Postcode normalisation must not assume the UK format. `normalise_lookup_key` (upper-case, strip whitespace) is already format-neutral and is the right thing to reuse. The UK-specific "last three characters are the inward code" logic from the spreadsheet is not needed for matching.

---

## 4. Storing the invited addresses

### Options

**A. A new table** — `invited_addresses` or similar: `id`, `assembly_id`, `postcode_key` (normalised, empty if the file has no postcode), the postcode and the address lines as supplied, `created_at`; indexed on `(assembly_id, postcode_key)`. The lines are kept separate and in order, as a JSON list, because their number varies: up to seven in a UK file, one in the Australian one. Keeping them separate is what makes a "use this address" button possible in the review (§8).

**B. Reuse `respondent_field_mapping_entries`.** It is the existing "big uploaded lookup table". But it is unique on `(field_id, lookup_key)` — one output per key — and we need many addresses per postcode. It could only hold a pre-computed key such as `postcode|number`, which reproduces the spreadsheet's first-token check and gives the reviewer no candidates to look at.

**C. Do not store them.** Upload the list each time you want to run the check; hold it in Redis for the session. No long-term copy at all, which is attractive for data protection, but then registrations cannot be checked as they arrive and every recheck needs the file again.

**D. Store only hashes** of a normalised key. Exact matching still works; fuzzy matching and showing candidates to a reviewer do not. It also buys little: UK address space is small enough to enumerate, so the hashes are reversible in practice.

I recommend **A**. It is a plain additive migration (new table, backwards compatible, no downtime), and it needs the usual two test-cleanup entries (`_delete_all_test_data` and `delete_all_except_standard_users`).

### Upload

Follow `upload_large_mapping`: parse with `rows_from_csv`, never keep the file, store rows, return a report (rows stored, duplicates, rows with no postcode). Then recompute the check for the whole pool.

**What the file looks like.** The standard UK file from the mailing house has **no header row** — the first line is already an address — and one column per line: the postcode, then `address_line_1` to `address_line_7`. Lines are filled from the left and empty once the address runs out. The Australian file is different: the write-up shows a column called `Property_Mail_Address5`, so it has a header, and street and suburb share one cell.

Things that follow, and things to decide:

- **No header row is the normal case.** `clean_table` cannot be used as it stands: it takes the first non-blank row as the header, so it would swallow the first address, and then complain about blank and duplicate header cells. The upload needs its own handling on top of `rows_from_csv`, with a "the first row is a header" choice that defaults to no. A wrong default costs one invited address, silently, so the confirmation step should show the first few rows as they will be stored.
- **Column mapping by position.** With no headers there is nothing to match to question keys, which settles that idea. The confirmation step asks which column is the postcode (pre-filled with the first, for a UK file) and treats the others, in order, as address lines. Empty trailing lines are dropped per row.
- **One cell holding several parts.** For the Australian shape the organiser picks a single address column and no postcode column. The matcher normalises commas away, so it needs no special case; "Use this address" does (§8).
- **Replace or add.** Projects that send a second mailing need to add addresses. "Replace the whole list" is simpler and always correct if the organiser uploads the combined file. I would start with replace-only.
- **Size.** A typical invite list is in the low tens of thousands of addresses. That is small: the large-mapping upload already handles 500,000 rows in a request, and even comparing one respondent against a whole 30,000-address list took under a third of a second in the spike (§3). No background task is needed for the upload on size grounds. The whole-pool recheck that follows it is a few hundred respondents (§2): negligible where the postcode narrows, and to be timed where it does not (§3).

### Who may upload and see it

The list is project data, so `can_manage_assembly` covers upload and delete. The review is assembly managers only too (§8), so for now one capability covers everything.

---

## 5. Storing the result

A result has two layers, and the design should keep them apart:

- the **automatic verdict** (`OK` or `CHECK`), which is recomputed whenever the address or the list changes
- the **human decision** (`OK` or `BAD`), which must not be wiped by a recompute

The effective value is the human decision if there is one, otherwise the automatic verdict. A fourth state, "not checked", covers projects with the check switched on but no list uploaded yet.

### Options

**A. Dedicated fields on the respondent.** A few columns, following the `eligible` / `can_attend` precedent of top-level respondent state.

**B. A computed question** — a new `DerivationType` writing `OK` / `CHECK` into `attributes`. It gets the four write paths and the recompute for free. But `_recompute` is documented as "the derivation always wins over whatever value the attribute held", computed questions are deliberately not editable, and the rule machinery reads one source question (`derived_from[0]`) where we need several. The human decision would need its own storage anyway, at which point most of the benefit has gone.

**C. Reuse `eligible`.** Set it to `False` for `BAD`. This overwrites the respondent's own answer to the eligibility question with our verdict, and has nowhere to put `CHECK`. I would rule it out.

**D. A plain attribute plus a target**, as the spreadsheet does. See §6 for why I would not.

**Decision: A.** It borrows two things from B: the check is called from the same four write paths that call `apply_derivations`, and the whole-pool recheck is modelled on `_recompute` (including its report of how many changed).

### The columns

Your proposal from review was `address_check_calc` (`OK` / `CHECK`), `address_check_final` (`OK` / `CHECK` / `BAD`), `address_check_decided_by` (a user id, or all zeros when nobody has decided) and `address_check_notes` — with the thought that the last two could live in `Respondent.comments` under a new `RespondentAction.ADDRESS_CHECK`.

I agree with the comments route, and would change one column. What I would build:

| Column                     | Values                                | Written by                                    |
| -------------------------- | ------------------------------------- | --------------------------------------------- |
| `address_check_calc`       | `OK`, `CHECK`, or empty (not checked) | the matcher only                              |
| `address_check_decision`   | `OK`, `BAD`, or empty (no decision)   | a reviewer only                               |
| `address_check_matched_id` | an invited-address id, or empty       | the matcher on `OK`; a reviewer who picks one |

The value everything else reads — your `address_check_final` — is the decision if there is one, otherwise the calculated value. I would compute it (a property on `Respondent`, `COALESCE` in SQL) instead of storing it, for three reasons:

- **A recompute cannot wipe a decision.** The matcher writes one column and the reviewer writes another. With a stored `final`, every recompute has to remember to ask "did a person set this?" before writing, and the day one code path forgets, decisions vanish silently.
- **Nothing can drift.** Three stored values (`calc`, `final`, `decided_by`) have combinations that mean nothing, such as a `final` of `BAD` with nobody having decided.
- **No sentinel user.** "Has a person decided?" is "is `decision` set?", so the all-zeros id is not needed.

The cost is that a query filters on `COALESCE(decision, calc) = 'OK'` and not on one column. At a few hundred respondents per project (§2) that needs no index. If you would still prefer a stored `final` for readability in exports and `psql`, it works — it just needs the recompute rule above written down and tested.

**Who, when and why go in the comments**, as a `RespondentComment` with `RespondentAction.ADDRESS_CHECK`. A comment already carries the author, the timestamp and free text, and the respondent's activity view already shows comments, so `decided_by` and `notes` columns would duplicate it. Three things to know:

- **Comments survive erasure.** `delete_personal_data` blanks the attributes and keeps the comment text. So the text the system writes must not contain an address: it says something like "Address check: waiting → OK" plus the reviewer's own note, and the address that was identified is the `matched_id` column, not prose. (A reviewer can still type an address into the note, as they can into any comment today.)
- **The new action value needs care on deploy.** Comments are JSON, so no database enum changes. But `RespondentComment.from_dict` does `RespondentAction(value)`, which raises on a value it does not know — so during a rolling deploy, the previous release would fail to load a respondent whose comments include `ADDRESS_CHECK`. Shipping the feature behind a flag that is off for its first release covers this; without a flag, the enum member has to ship one release before anything writes it.
- **The review queue does not need them.** Listing who is waiting reads the columns. Only the single-respondent view reads the comment, to show who decided.

The three columns are nullable additions, which is a backwards-compatible migration. I would store the values as short strings, not a database enum type, so that a later change of values is not a two-release job.

**Not stored: the reason and the candidates.** Why something is `CHECK`, and which invited addresses are closest, can be worked out again by running the matcher when the review screen opens. Storing them would mean keeping them in step with the invite list.

Storing the **matched invited-address id** is worth it. It lets the review screen show what was matched, lets us spot five registrations from one address, makes "how many invited households responded" a query, and helps with erasure (§11).

### When the address changes

Any edit to one of the address questions re-runs the matcher, as it does for computed questions. The question was what happens to an existing human decision. Your answer from review reframes it: in practice the edit and the decision are one act — the reviewer sees a typo, fixes it, and marks it `OK`.

That suggests two rules:

- **An address edit clears the decision, unless the same action sets one.** A decision was about the old address. If the reviewer fixes the address and decides in one go, the decision stands; if someone edits the address later for another reason, the respondent goes back to whatever the matcher now says.
- **"Use this address"** (§8) is the common case made into a button: it copies an invited address into the respondent's address questions. The matcher then says `OK` by construction, so no decision needs recording at all — only the comment saying who did it.

The team's answer (§12) is that reviewers **generally leave what the respondent typed**, and correct it in three situations: a typo in the postcode; a Scottish flat they want in a standard form; and two people at one address who wrote it differently, corrected so that `check_same_address` sees them as one household at selection.

So "it is this one" — a decision of `OK` plus the matched id, with the address untouched — is the main button, and "Use this address" is the occasional one. The two rules above still hold; the first simply applies less often than I had assumed.

### Two people at one address

The third of those corrections is a job the matched id can take over. Today it is done by eye, and only when the two rows happen to sit near each other during review; the team would like it checked more broadly.

Two respondents with the **same matched invited-address id** are at the same address, however each of them typed it. That gives us, cheaply:

- **In the review**, a note on each such respondent — "another respondent matched this address" — with a link, across the whole pool and not only among neighbouring rows.
- **A way to make them agree**: "Use this address" on both writes the identical invited address into each, after which the existing `check_same_address` comparison works with no change to selection.

The better fix is for the household rule to compare matched ids instead of typed text (§7), which needs no rewriting of anybody's address. That is a change to how selection reads the pool, and is its own piece of work. Either way it only covers respondents who have a matched id, which is one reason to ask for one whenever there is a candidate (§8).

### Knock-on changes with option A

- **Export and import.** The respondent export should carry the effective value. `IMPORT_LIFTED_COLUMNS` could lift an `address_check` column from a CSV into `address_check_decision`, which gives a migration path for pools that were checked in a spreadsheet — their `ok` / `BAD` decisions arrive as human decisions.
- **`address_check` becomes a reserved name.** You have confirmed that no database project uses it today, so nothing existing collides. In code that means adding it to the reserved respondent field names, and to `IMPORT_LIFTED_COLUMNS` so that an import treats the column as the decision and does not reject the header (`is_reserved_import_header`). A question or a target can then no longer be called `address_check`.
- **Erasure.** `delete_personal_data` must clear the three columns.
- **Correcting a postcode re-runs the computed questions** that read it (region, deprivation and so on), through the normal edit path. That is correct, but a reviewer fixing an address may not expect a target value to change, so the review screen should say when it has.

---

## 6. Keeping people out of selection

You named the two options: a target with zero for `BAD`, or a filter before the algorithm. **Decided: a filter.** The one thing that could have argued for a target — loosening the check to "a few `BAD` are acceptable" — turns out to be something the team can live without; see [Relaxing the check](#relaxing-the-check) below.

**A target** is how the spreadsheet does it, and for Google Sheets projects it will stay that way. In the database I would not copy it:

- It is not a target. Nobody agrees a quota for it with a client; it would sit in the targets table as a fake row.
- It needs `OK` pinned at `min = max = panel size`, which breaks whenever the number to select changes, and interacts with the recent min/max-versus-number-to-select work and with replacement targets, which recalculate quotas.
- `CHECK` needs a value and a quota too. Zero, presumably — but then the "target" is three values of which two are always zero.
- The story's idea of listing "address check" among the options on the "Link targets to questions" step inherits all of this. The _step_ is a reasonable home for the set-up UI; the _target_ is the part I would drop.

**A filter** is one more condition on the rule "who is available for selection". That rule is currently written out in several places, all of which would need the new condition:

- `Respondent.is_available_for_selection` (domain)
- `get_by_assembly_id(..., eligible_only=True)` (what selection actually loads)
- `count_available_for_selection`
- `get_attribute_value_available_counts` (the "available" numbers on replacement targets)
- the dashboard's available count (`dashboard_stats.py`)

Having five copies of one rule is a smell that predates this work. Adding a third condition to each is the moment it starts to hurt, so pulling the rule into one place may be worth doing first, as its own change.

The filter applies only when the project has the address check switched on. With it off, nothing changes.

### What happens to `CHECK` at selection time

**Decision: exclude and warn.** `CHECK` and `BAD` are left out; the Selection tab says something like "12 respondents are waiting for an address check and will not be included", linking to the review queue. The selection run record stores the counts in `settings_used`.

The alternative was to refuse to run a selection while any `CHECK` remains. That is safer for fairness — a `CHECK` person later found to be `OK` has missed the draw — but it stops test selections and holds the project hostage to one awkward address. The warning makes the fairness cost visible to the person who can do something about it.

**One thing to look at again in the light of the team's answers.** Excluding `CHECK` is the one place this design fails closed, and the team's principle is to fail open. With about 85% of `CHECK`s being legitimate (§2), a selection run over an unreviewed queue leaves out many more invited people than uninvited ones. I still think exclude-and-warn is right: the review is expected to be finished before a real selection, as it is today, and letting unreviewed addresses into a draw quietly would be worse. But it makes the warning do real work. It should give the number, say plainly that most of these people are probably eligible, and sit beside the button that starts the selection. If you would sooner turn the default round — include `CHECK`, exclude only `BAD` — this is the moment to say so (§12).

### Relaxing the check

In the spreadsheet the check is a target, so it can be loosened as well as removed. The team relaxes it in four situations, and a filter covers the three that matter:

| When                                                                                                                | What they do today                                                                                                                                                  | With a filter                                                                                                                                          |
| ------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A few `BAD` addresses, and the targets are hard to hit                                                              | Drop the check entirely                                                                                                                                             | **Switch the check off for this selection** — an option on the selection, recorded in `settings_used`                                                  |
| A very low response rate: take anyone who looks like a real person                                                  | Remove the target                                                                                                                                                   | The same option                                                                                                                                        |
| One or two people have target values that are hard to fill                                                          | Change them from `BAD` to `OK` by hand, if the client agrees                                                                                                        | **Already there:** the reviewer changes the decision to `OK`. The note on the comment is where "client agreed" is recorded (§5)                        |
| A "database top-up": people who stayed on the database from an earlier job are emailed, and have no invited address | Usually switch the check off. Very rarely, set the maximum for `BAD` to 25% or 50% of the panel, so most of those selected still come from this round's invitations | Switch the check off, or see below. **The percentage cap is not carried over** — a filter cannot express "at most N", and the team can live without it |

So the filter stands, and no target-shaped escape hatch is needed.

**A better answer for a top-up than switching the check off.** Switching it off lets in everyone, including this round's `BAD`s. The top-up people are a known group who were never sent a letter, so the check does not apply to them — which is different from failing it. If they can be told apart when they arrive (a separate import, or a registration page of their own), they can be given a decision of `OK` in bulk, with a comment saying why, and the check then carries on applying to everyone who was invited by post. That needs nothing beyond the bulk action in the review (§8) or the lifted import column (§5). How top-up respondents get into a project is a question for the team (§12).

A middle setting — include those still waiting, but not `BAD` — is as easy to build as the on/off option. Nobody has asked for it; whether it is wanted depends on the answer to the fail-open question above.

---

## 7. Knowing which questions are the address

The matcher needs two roles: **the postcode question** and **the address-line questions, in order**. City is probably not needed in the UK — the postcode already implies it, and it adds another thing to mistype. In Australia it is needed: the suburb is what tells two streets of the same name apart (§3), so there the suburb question is simply listed as one of the address lines.

The two sides will rarely have the same number of lines. A UK invite file carries up to seven, town and county included, and a registration form typically asks for two or three. So the word comparison has to ask "is what the respondent typed found in the invited address?" and not "are the two strings alike?" — otherwise every respondent who leaves out the county scores badly.

Your options, plus one:

| Option                                            | For                                                                | Against                                                                                                                  |
| ------------------------------------------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------ |
| A setting holding a list of question keys         | Simple; mirrors `check_same_address_cols`                          | A flat list does not say which one is the postcode.                                                                      |
| A setting holding the two roles explicitly        | Says which question is the postcode and what order the lines go in | A little more modelling.                                                                                                 |
| A flag on each question ("use for address check") | Visible where questions are edited                                 | Still needs a role (postcode or line) and an order, so it is really an enum plus the question order, spread across rows. |
| Match CSV headers to question keys                | No configuration                                                   | Fiddly, as you said; depends on the mailing house's column names.                                                        |
| Reuse `check_same_address_cols`                   | One definition of "the address" for both features                  | Same flat-list problem; and a project may want one feature without the other.                                            |

I would go for **explicit roles**: one postcode question, an ordered list of address-line questions, stored with the address-check settings for the project. The upload's column-mapping step (§4) then maps the file's columns to the same two roles, and the two sides never need matching names.

Keys or ids? I found no way to rename a question's key — the schema service's update functions do not take one — so referring to questions by key is as safe here as it is for `derived_from` and `check_same_address_cols`, and is the simpler choice. What does need guarding is **deleting** a question the address check uses, the way `derivations_depending_on` guards a computed question's source.

Worth a thought for later, not now: `check_same_address_cols` answers the same question ("which columns are the address") for the household rule. If the address check introduces a proper definition, the household rule could read it too, and could compare matched invited-address ids, or normalised addresses, instead of raw strings. That is a separate change, and the team's wish to catch two people at one address more reliably (§5) is the reason to do it.

**Switching it on.** "Not every project wants this" suggests the feature is on when the project has address-check settings, and off otherwise — no separate tick box to get out of step. A feature flag (`FF_…`) can hide the whole thing while it is being built.

**Where the set-up lives.** Candidates: a step on the registration set-up checklist beside "Link targets to questions"; a section of the Data tab near the respondent upload; or the Selection settings beside "check same address". I have not looked hard at this and it needs design input.

---

## 8. Human review

The reviewer needs, for each `CHECK`:

- the address as the respondent typed it
- the reason (`postcode not on the list`, `no matching number`, …)
- the closest invited addresses, ideally with the differences made obvious
- the actions below

And across the queue: a count, a filter on the respondents list by address-check state and by reason, and a bulk action.

What the team said about the work today (§12) puts three things on the list that I had as optional:

- **A search over the whole invite list**, by any part of an address. The matcher's suggestions (§3) should make it rare, but when they are wrong the reviewer needs what they have now — the ability to hunt — without leaving the page.
- **A bulk `BAD`.** The large batches of `BAD` come from a sign-up link getting out (once, into a newspaper article), which shows up as a run of "postcode not on the list". Filter by reason, select, reject. The same mechanism gives the bulk `OK` a database top-up needs (§6).
- **"Another respondent matched this address"**, so that two people at one address are noticed wherever they sit in the queue (§5).

The quick cases today are the ones the matcher is meant to remove altogether: the right address at the right postcode, written in a way the formula does not recognise.

### The actions

| Action                  | What it does                                                                                           | Stored                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------------ | -------------------------------------------------- |
| **OK — it is this one** | Accepts a suggested invited address and leaves what the respondent typed. **The main action**          | `decision` = `OK`; matched id; comment             |
| **OK — none of these**  | Accepts on the reviewer's judgement, without pointing at an invited address                            | `decision` = `OK`; no matched id; comment          |
| **Use this address**    | Copies a suggested invited address into the respondent's address questions; the matcher then says `OK` | address edited; `calc` = `OK`; matched id; comment |
| **BAD**                 | Rejects                                                                                                | `decision` = `BAD`; comment                        |
| **Edit the address**    | The reviewer retypes it by hand (a typo with no good suggestion); the matcher runs again               | address edited; `calc` recomputed; comment         |
| **Undo**                | Removes the decision; back to what the matcher says                                                    | `decision` emptied; comment                        |

**Leaving the address alone is the norm.** Reviewers generally keep what the respondent typed, so "OK — it is this one" leads. "Use this address" is for the three cases where they do correct it today: a postcode typo, a Scottish flat to be put in a standard form, and two people at one address who wrote it differently (§5). Three things it needs:

- **Invited addresses stored as lines** (§4). The two sides will not have the same number of them: a UK file has up to seven, the Australian file one, and a form two or three. The rule I would start with: fill the form's lines one for one, and put whatever is left over into the last, separated by commas; a single invited line goes into the first and the others are emptied. This is the roughest part of the feature, and one more reason it is not the main button.
- **It overwrites what the respondent typed**, and nothing keeps the old value: an edit comment holds the reviewer's words, not the before-and-after. Probably fine, since the old value was a typo, but worth saying out loud.
- **It may change target values**, when the postcode changes (§5).

**`OK` does not require a match.** I had leaned towards requiring one. The team's answer is that this is the reviewer's call: they can judge an address near enough — the strict form is "7B Some Street" and the address in everyday use is "7 Some Street" — and where a match is ambiguous they give the benefit of the doubt, so as not to exclude a legitimate respondent. So the matched id is optional on a decision of `OK`.

The screen should still make pointing at an address the easy path. In the 7B case there is an invited address to point at, and choosing it costs nothing; "none of these" is for when there really is none. The reason to nudge is practical, not a matter of principle: a decision with a matched id is what lets us notice a second respondent at that address (§5) and count how many invited households responded.

### Settled in review

- **Who can review:** assembly managers only, for now — so `can_manage_assembly`. If confirmation callers are added later it becomes its own capability in `permissions.py`.
- **A decision can be changed later.** Every change writes a comment.
- **The registrant is not told.** The registration succeeds as normal either way.

This is a new UI surface, so the `ui-components` skill, the accessibility rules and `docs/language.md` all apply when we get there. The interface words (`OK` / `CHECK` / `BAD` are spreadsheet jargon) need choosing, and the labels need a translated labels dict rather than rendering an enum value.

---

## 9. Alternatives to matching typed addresses

These avoid the fuzzy problem instead of solving it. All three were considered in review and none is being built now; they are recorded so the reasons are not lost.

**A unique code printed on each letter — rejected.** The respondent would type a code (or follow a QR code or personalised URL) that identifies the invited address exactly. No typos, no abbreviations, works in every country. But the mailing is cheap because every letter is identical; a code per letter is a mail-merge cost the team does not want to take on.

**Pick your address from a list — rejected.** The respondent would enter a postcode and choose from the invited addresses there. It shows anyone who types a postcode which households were invited, and it hands an uninvited neighbour the answer they would otherwise have had to guess.

**A commercial address finder — maybe later.** The respondent would pick their real address from the national address file, so both sides are canonical. It costs per lookup, adds a third-party script to the public form (which reopens the analysis in `docs/personal-data.md` — read its "what would change the answer" list first), and needs a different supplier per country. We build the generic matcher now; a finder could later sit in front of it for countries where one is worth paying for, and the matcher would simply see cleaner input.

---

## 10. Measuring before tuning

The thresholds in §3 are guesses. We have the means to replace them with measurements: each past "our working version" spreadsheet holds, per respondent, the address typed, the formula's `ok` / `CHECK`, and the human's final `ok` / `BAD`, alongside the invite list.

The counts in §2 are the baseline: across five jobs the formula sent 19% of respondents to review, and 15% of those ended `BAD`. That answers "how big is the queue". It does not say what a new matcher would do with the same people. Run offline over a few of those spreadsheets, a candidate matcher gives us:

- how many of the formula's `CHECK`s it turns into `OK` (how much review it saves — the ceiling is the 85% that a person ended up accepting)
- how many of its `OK`s a human had marked `BAD` (the number that matters most — false `OK`s; the target is none)
- for a mistyped postcode, how often the right address is among its top few suggestions
- what the remaining `CHECK`s look like, which tells us which rule to add next — starting with whether numbers are compared as a set or in order (§3)

The sample should include a Scottish project and an Australian one, since those are where the rules are least certain.

This is real personal data, so it must stay out of the repository and out of test fixtures: run it on a machine that is already allowed to hold those spreadsheets, and bring back only counts and made-up examples that reproduce the patterns found. The matcher's unit tests are then written from those patterns with invented addresses.

I would do this before settling the matcher's rules. It no longer needs to come before the detailed plan: the team's answers have settled the shape of everything around the matcher, and the matcher itself can be written and tested on invented cases first. It needs someone with access to the sheets — that is you or the team, not me (§12).

---

## 11. Personal data

The invite list is a new store of personal data and of a new kind: addresses of people who have, for the most part, never interacted with us. An address with no name is still personal data when it points at a household. I am not a lawyer; this section says what the design must allow for, not what the law requires.

- **No raw file is kept.** The upload is parsed in memory and only rows are stored, as with the large mapping. This fits the existing rule against long-term copies of uploaded files.
- **The rows are findable.** One table, keyed by project, so they can be listed and deleted.
- **Retention needs a decision.** The list is needed while registration is open and while `CHECK`s are being reviewed, and arguably until the last replacement selection. After that it has no purpose. Options: a manual "delete invited addresses" action; deletion a set time after selection completes; deletion when the project is archived (the 1379 archive plan currently deletes nothing). A manual action is the minimum.
- **Erasure of a respondent.** Blanking the respondent row leaves their address sitting in the invite list. If we store the matched invited-address id (§5), erasure can delete or blank that row too. Whether it should is a question for whoever owns the data-protection position.
- **Cloning a project** should copy the address-check settings and not the invited addresses.
- **Logging.** Counts and ids only; never an address or a postcode in a log line. `censor_pii` will not catch an address in free text.
- **`docs/personal-data.md`** needs a section on the invite list when this is built.

---

## 12. Decisions and open questions

### Decided

| What                           | Decision                                                                                 | Section |
| ------------------------------ | ---------------------------------------------------------------------------------------- | ------- |
| Target or filter               | Filter                                                                                   | §6      |
| Relaxing the check             | Off for one selection, or individuals let through. No "at most N `BAD`" quota            | §6      |
| `CHECK` at selection time      | Excluded, with a warning. Selection is not blocked (one point to confirm, below)         | §6      |
| Where the result is stored     | Dedicated fields on the respondent; who and when in the comments                         | §5      |
| `address_check` as a name      | Reserved. No database project uses it today                                              | §5      |
| Who may review                 | Assembly managers only, for now                                                          | §8      |
| Can a decision be changed      | Yes                                                                                      | §8      |
| `OK` without a matched address | Allowed — it is the reviewer's judgement                                                 | §8      |
| The main review action         | "OK — it is this one", leaving the address as typed. "Use this address" is the exception | §8      |
| Is the registrant told         | No                                                                                       | §8      |
| Outside the UK                 | Must work from the start; Australia is the live case                                     | §3      |
| A code on each letter          | No — identical letters keep the cost down                                                | §9      |
| Pick your address from a list  | No                                                                                       | §9      |
| A commercial address finder    | Not now; possibly later                                                                  | §9      |
| Sizes to design for            | A few hundred respondents; low tens of thousands of invited addresses                    | §2, §4  |

### What the team told us

The answers to the questions from the first review, and where each one landed in this document.

| Question                                           | Answer                                                                                                                                                                                                                                                                                                                                            | Where it landed |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| How many `CHECK`, and how many of those `BAD`?     | Five recent jobs: 19% of respondents `CHECK`; 15% of those `BAD`. The team expects the matcher proposed here to cut the `CHECK`s.                                                                                                                                                                                                                 | §2, §10         |
| What does the mailing house's file look like?      | Standard UK: no header row; the postcode, then `address_line_1` to `address_line_7`, filled from the left and empty after the address ends.                                                                                                                                                                                                       | §4              |
| Do reviewers correct the address, or leave it?     | Generally leave it. They correct a typo in the postcode; sometimes standardise a Scottish flat; and make two entries for one address agree so that `check_same_address` works — which today only happens when the two rows are near each other, and which they would like checked more broadly.                                                   | §5, §8          |
| Can something be `OK` without matching an address? | Yes. The reviewer can judge an address near enough ("7B Some Street" strictly, "7 Some Street" in everyday use). An ambiguous match gets the benefit of the doubt: "we don't want to accidentally exclude legitimate respondents", so they fail open.                                                                                             | §3, §8          |
| Which `CHECK`s are quick and which painful?        | Quick: the right address and postcode, written so the formula misses it. Painful: a typo in the postcode, which means searching the whole address file for bits of the address; and Scottish addresses, which are written in many ways.                                                                                                           | §3, §8          |
| What is `BAD` in practice?                         | Typos in the postcode. Someone very near an invited address — a neighbour shown the letter, a letter delivered to the wrong door. Occasionally the sign-up link ends up online (once in a newspaper article) and many uninvited people register. Very occasionally no proper address, only a postcode, or an address outside the area altogether. | §3, §8          |
| When is the check relaxed, and how?                | Dropped entirely when targets are hard to hit or the response is very low. One or two individuals moved from `BAD` to `OK` by hand, with the client's agreement. For a database top-up it is usually switched off; very rarely the maximum for `BAD` was set to 25% or 50% — an ability the team can live without.                                | §6              |
| Outside the UK from the start?                     | Yes. Australia already has its own spreadsheet formula (`gemini-sheets-write-up-aus.md`).                                                                                                                                                                                                                                                         | §2, §3          |

### For you to confirm

Proposals of mine, not yet agreed. The first three are from the first review; the rest come out of the team's answers.

1. Store `calc` and `decision` and compute the final value, instead of storing `final` and `decided_by` (§5).
2. An address edit clears the decision unless the same action sets one (§5).
3. The review actions in §8, now with "OK — it is this one" leading and an "OK — none of these".
4. **`CHECK` stays excluded at selection**, even though that is the one place the design fails closed and the team's principle is to fail open (§6). My view is yes, with a blunter warning. The alternative is to include `CHECK` and exclude only `BAD`.
5. **Two people at one address**: flag respondents who share a matched invited address in the review now, and leave "the household rule compares matched ids" as a later change (§5).
6. **Database top-ups**: give the top-up group a bulk `OK`, so the check still applies to this round's invitees, instead of switching the check off (§6).
7. **When the postcode is not on the list**, the matcher searches the whole list for suggestions but never says `OK` across postcodes (§3).

Two things in your notes I was not sure I had read correctly:

8. In the table of five jobs, I took `check` to be the number the formula flagged before anyone reviewed them, and every `bad` to be one of those. (The note says four jobs and the table has five; I used all five.)
9. "Typos in postcode" is listed under what `BAD` is, and also as something reviewers correct. I have read that as: a postcode typo is fixed when the reviewer can find the address it should have been, and ends `BAD` when they cannot. If postcode typos are instead `BAD` as a matter of course, the whole-list search in §3 matters less and the bulk reject matters more.

### Still to ask the team

About the files and the people:

1. **The Australian invite file.** Does it have a postcode column, or only the "street, suburb" cell? What are its other columns? (§3, §4)
2. **The UK file's lines.** Are town and county always among the seven lines, and is the file the same from every mailing house? (§4, §7)
3. **Database top-up respondents.** How do they get into a project — a separate import, the ordinary registration page, something else — and can they be told apart from this round's invitees afterwards? (§6)
4. **Scottish flats.** When reviewers standardise one, what form do they standardise to? A dozen real pairs, with the details changed, would make the matcher's test table. (§3)
5. Can we run a candidate matcher over a few past spreadsheets, including a Scottish and an Australian one? (§10)

About the design:

6. Second mailings: is "upload the combined list again" acceptable, or is adding to a list needed (§4)?
7. How long is the invite list kept, and does erasing a respondent remove their invited address (§11)?
8. Where does the set-up live in the interface, and what are `OK` / `CHECK` / `BAD` called there (§7, §8)?

### Still to check, not questions for the team

- The actual UK spreadsheet formulas, against the Gemini description (§2). The Australian write-up already quotes its formulas.
- How long a whole-pool recheck takes against an Australian-sized list with no postcode to narrow by, to decide whether it runs in the request or as a background task (§3, §4). For a UK project the pool is a few hundred people and the question does not arise.

---

## 13. A possible order of work

Not a plan — just the dependencies as I see them, to help the team discussion.

1. **Matcher** as pure domain code with a table of test cases — UK, Scottish and Australian. No database, no UI; it can be written and reviewed while the remaining questions are out with the team.
2. **Measure** it on past spreadsheets (§10), and adjust the rules. Needs someone with access to the sheets; nothing else waits on it.
3. **Invited-address table, upload and settings.**
4. **Result storage and the four write paths, plus whole-pool recheck.** Behind a feature flag from here on (§5 explains why the flag also matters for the deploy).
5. **The selection gate** — possibly preceded by pulling the "available for selection" rule into one place.
6. **Review screen, list filter, counts on the Selection tab** — with the whole-list search, the bulk action and the same-address note (§8).
7. **Export/import, clone, erasure, retention, documentation.**

Step 3 waits on the file questions in §12 (the Australian columns); steps 5 and 6 on the points for you to confirm there.
