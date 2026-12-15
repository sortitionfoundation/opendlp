# Address Check — Research

**Status:** Reviewed six times — the decisions taken and the team's answers are in [§12](#12-decisions-and-open-questions); no questions remain for the team. Nothing implemented
**Date:** 2026-11-27, revised 2026-12-01, 2026-12-04, 2026-12-09, 2026-12-10, 2026-12-15 (twice) after review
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

| Question                             | Answer                                                                                                                                                | Status                                 | Section |
| ------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- | ------- |
| Is the address check a target?       | **No.** Filter before selection, next to `eligible` and `can_attend`.                                                                                 | **Decided**                            | §6      |
| What about `CHECK` at selection?     | Excluded, with a warning and the count on the Selection tab. Selection is not blocked.                                                                | **Decided**                            | §6      |
| Is it a derived (computed) question? | **No.** Dedicated fields on the respondent; who and when go in the respondent's comments.                                                             | **Decided**                            | §5      |
| Who reviews?                         | Whoever holds a new `REVIEW_ADDRESS_CHECK` permission: project managers only, for now. A decision can be changed later. The registrant is never told. | **Decided**; permission names proposed | §4, §8  |
| Where do invited addresses live?     | A new table, one row per address, keyed by project and normalised postcode. The uploaded file is parsed in memory and not kept.                       | Recommended                            | §4      |
| How do we match?                     | Our own code, in the domain layer: narrow by postcode, compare the numbers in the address **exactly**, compare the words fuzzily. No new library.     | Recommended; rules wait on measurement | §3      |
| UK only?                             | **No.** It must work for Australia from the start, where a postcode narrows very little.                                                              | **Decided**                            | §3      |
| Can the matcher ever say `BAD`?      | **No.** It says `OK` or `CHECK`. Only a person says `BAD`.                                                                                            | Recommended                            | §3      |
| Can the check be relaxed?            | Switched off for one selection, or individuals let through by a reviewer. No "at most N `BAD`" quota.                                                 | **Decided**                            | §6      |
| Which questions are the address?     | An explicit setting: one postcode question plus an ordered list of address-line questions. Not CSV-header matching.                                   | Recommended                            | §7      |
| What does the invite file look like? | One format for every country, written by our own export: postcode alone in the first column, then the address lines.                                  | **Decided**; a country column later    | §4      |
| Where is it set up?                  | A new "Address checking" section on Project Details, opening a full-page modal for the settings. For now.                                             | **Decided**, for the first version     | §7      |
| Where is the review?                 | A button on the Respondents tab, with a count, opening a full-page modal that steps through the waiting respondents one at a time.                    | Shape agreed, details proposed         | §8      |
| A code on each letter instead?       | **No.** Identical letters keep the mailing cheap.                                                                                                     | **Decided**                            | §9      |

What the team's answers changed, in short (§12 has each answer):

- **About one respondent in five is `CHECK` today, and about 85% of those turn out to be fine** (§2). The matcher's main job is to stop asking about addresses that are plainly right; the pool is a few hundred people, so nothing here is a performance problem in the UK.
- **Reviewers fail open.** "We don't want to accidentally exclude legitimate respondents." A reviewer may say `OK` on judgement, with or without pointing at an invited address (§8).
- **Reviewers mostly leave the address as typed**, so "OK — it is this one" is the main button and "Use this address" the occasional one (§8).
- **The worst review job is a mistyped postcode**, which today means searching the whole address file by hand. Finding candidates across the whole list is therefore a requirement, not a nicety (§3, §8).
- **The UK invite file has no header row**, and up to seven address lines (§4).

What the third round of answers changed:

- **We write the invite files ourselves**, from the Postcode Address File and its Australian equivalent, with our own software — there is no mailing house. So the upload does not have to cope with whatever arrives: we can choose one format and make our export produce it (§4).
- **Scottish flats are mostly accepted, not rewritten.** If what was typed looks like another way of writing an invited address at the same postcode, the reviewer says `OK` and leaves it (§3, §8).
- **The invite list outlives the respondents**, and erasing a respondent does not touch it. That makes clearing the matched-address link on erasure essential, not optional (§11).
- **Export, import and the lifted `address_check` column are wanted, but can wait for a second round.** The first round leaves room for them (§5).
- **A download of the invite list** goes with "replace the whole list", so a second mailing can be combined outside OpenDLP (§4).
- **`OK` / `CHECK` / `BAD` stay as the interface words for now** (§8).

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
2. Invite side: the `Aus Delivery Addresses` tab has two columns with content — the address with street and suburb in one cell ("100 EXAMPLE RD NORTH, FAKETOWN"), and the state with the postcode ("NSW 2000"). The formula reads only the first. Take what comes before the first comma, drop a trailing NORTH / SOUTH / EAST / WEST, then drop the last word: "100 EXAMPLE".
3. `ok` if the respondent's string equals any invite string, ignoring case. Otherwise `check`.

The respondent side has more than the formula reads. The `Respondents` tab carries `primary_address1`, `primary_address2`, `primary_address3`, `primary_city`, `primary_county`, `primary_state` and `zip_royal_mail` (the postcode, under a column name inherited from the UK sheet). So both sides do have a postcode; the formula simply does not use it.

The idea is sound and worth keeping: the street type is the part people abbreviate (St, Str, Street), so leave it out and compare the number and the street name. Where it falls short:

- **Neither the postcode nor the suburb is used**, though both are there. The comparison is against the whole list, so 42 Wallaby Way in one suburb vouches for 42 Wallaby Road in another. That is a false `ok`.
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

`CHECK` is the number the formula flagged before review; `BAD` is the number left after the review.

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
- Flat notations: "Flat 2", "2/1", "1F2", "42B", "42 b". The team singles out **Scottish flats** as the hard case — see below.
- Australian units: "Unit 5 12 Sample St", "5/12 Sample St", "U5/12 Sample St".
- Other countries: number after the street, different abbreviations, and postcodes that cover a whole town.

It also has to respect two things the team told us about how the check is used (§12):

- **The people it exists to catch are often very close to a real address** — a neighbour shown the letter, or a letter delivered next door. So "nearly the same address" must never be `OK`. Nearness shows in the number, which is why the number is compared exactly.
- **A reviewer may still decide that near is near enough** — the list says "7B Some Street" and everyone, including the respondent, calls it "7 Some Street". That call belongs to a person. The matcher's part is to say `CHECK` and put 7B at the top of the suggestions.

### Scottish flats

Notes and sources are in `scottish-flat-addresses.md`. In short, one flat in an Edinburgh tenement at number 50 may be written:

- in the traditional tenement form, floor then flat: `GF1`, `1F2` ("first floor, flat 2"), `4F2`
- in the modern form: `Flat 2`, or `50/2` — street number, then flat
- by position: `TFL` (top flat left), or a floor and a compass direction, which is how title deeds describe it

Royal Mail's Postcode Address File was built on the modern form and has since been partly corrected by the council, so it holds **a mixture of both**, and a respondent may well use the other one. Glasgow adds a further `2/1` meaning floor 2, flat 1 — the opposite reading of the Edinburgh `50/1`.

What follows for the matcher:

- **There is no mechanical translation** between `1F2` and `50/3`. The flat numbers follow the turn of the staircase, so even knowing the floor does not give the flat. A rule that guessed would produce exactly the false `OK` the check exists to prevent.
- **The street number is the anchor.** "1F2, 50 Some Street" and "50/3 Some Street" share 50 and nothing else numeric. So for a respondent whose street number and words match an invited address but whose flat token does not, the right answer is `CHECK`, with every invited flat at that street number at the top of the suggestions.
- **That is the reviewer's own practice.** The team's answer is that if the typed address looks like another form of an invited address at the same postcode, the reviewer says `OK` and does not edit it. So the screen's job is to make that one click — "OK — it is this one" against the right flat, or "OK — none of these" when the flat cannot be told — and the matcher's job is to put the candidates there.
- **A `CHECK` reason for it** is worth having: "street number matches, flat written differently". It tells the reviewer what to look at, and it lets us count how many of the queue these are once we can measure (§10).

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

`CHECK` reasons worth distinguishing, because they tell the reviewer what to look at: postcode not on the list; postcode on the list but no number matches; street number matches but the flat is written differently (the Scottish case above); numbers match but the words differ; more than one candidate fits; no address entered. They also sort the queue: the team's account of `BAD` (§12) maps onto "postcode not on the list" (a leaked link, an address outside the area) and "no address entered", and those are the ones a bulk action would be used on.

**One open rule: is "the same numbers" a set or a sequence?** "Unit 5 12 Sample St" and "5/12 Sample St" are the same address, which argues for breaking `5/12` into 5 and 12. But a Scottish "2/1" and "1/2" are different flats, so the order has to count — and Glasgow and Edinburgh do not even agree on what the two halves of "2/1" mean; and "Flat 2, 12 Elm Road" against "12 Elm Road, Flat 2" argues that it should not. I do not think this can be settled by thinking about it. It is the first thing to try on real data (§10), and a table of Scottish and Australian cases belongs in the matcher's tests from the start.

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

- **The Australian list does carry a postcode**, in a cell with the state ("NSW 2000"), and the respondents give one too (§2). So the matcher narrows by postcode in Australia as in the UK — to a suburb or a town, which is still hundreds of addresses, and the number filter does the rest. The format proposed in §4 puts the postcode in a column of its own, so the matcher never has to pick it out of the state. The whole-list path (the same as the postcode-typo fallback above) stays for a list that genuinely has no postcode, with the suburb as the thing that tells two streets of the same name apart.
- **A whole-pool recheck is no longer trivially fast.** Scoring every respondent against every address would be millions of comparisons; filtering on the numbers first brings it back to a handful each. The recheck should be written that way from the start, and timed on an Australian-sized list before we decide whether it needs a background task (§4).
- Compass words (North, South, East, West) join the street types as words that count for little.
- The abbreviation table has to be per-language and small, and the matcher should work acceptably without it.
- Postcode normalisation must not assume the UK format. `normalise_lookup_key` (upper-case, strip whitespace) is already format-neutral and is the right thing to reuse. The UK-specific "last three characters are the inward code" logic from the spreadsheet is not needed for matching.

**Jobs across several countries.** Some jobs span the EU, and four-digit postcodes are used in Austria, Belgium, Denmark, Hungary, Switzerland and others. Two quite different places can then share a postcode, and their invited addresses land in one candidate set. Mostly that is harmless: the numbers and the street name still have to agree, so a larger candidate set means more to rank, not a wrong answer. The risk is a false `OK` where two countries share a postcode, a house number and a street name — not far-fetched between Austria and Switzerland, where "Bahnhofstrasse 1" exists in many towns. Rare, but it is the one verdict nobody looks at (above).

The fix is a country on both sides, with the narrowing done on country and postcode together. Not for the first round, but worth leaving room for:

- **On the invite side**, an optional country column — see §4 for where it would go in the file.
- **On the respondent side**, a country question named in the settings (§7), alongside the postcode question. Its answers have to be matched to the file's country values: a question offering "Hungary" against a file saying `HU` needs a small mapping, or a convention that the file uses whatever the question's options say.
- **In the code**, the narrowing key is built in one function (`postcode_key` today), so that adding the country later changes that function and the index, and nothing else in the matcher.
- **Until then**, a multi-country job can still use the check: the matcher is merely a little less sure in the countries that share postcodes. If that matters for a particular job, a stricter word threshold is a cheaper stopgap than the country column.

---

## 4. Storing the invited addresses

### Options

**A. A new table** — `invited_addresses` or similar: `id`, `assembly_id`, `postcode_key` (normalised, empty if the file has no postcode), the postcode and the address lines as supplied, `created_at`; indexed on `(assembly_id, postcode_key)`. The lines are kept separate and in order, as a JSON list with no fixed length, because their number varies: often two, and up to seven in the UK, with the postcode held in its own column. Keeping them separate is what makes a "use this address" button possible in the review (§8).

**B. Reuse `respondent_field_mapping_entries`.** It is the existing "big uploaded lookup table". But it is unique on `(field_id, lookup_key)` — one output per key — and we need many addresses per postcode. It could only hold a pre-computed key such as `postcode|number`, which reproduces the spreadsheet's first-token check and gives the reviewer no candidates to look at.

**C. Do not store them.** Upload the list each time you want to run the check; hold it in Redis for the session. No long-term copy at all, which is attractive for data protection, but then registrations cannot be checked as they arrive and every recheck needs the file again.

**D. Store only hashes** of a normalised key. Exact matching still works; fuzzy matching and showing candidates to a reviewer do not. It also buys little: UK address space is small enough to enumerate, so the hashes are reversible in practice.

I recommend **A**. It is a plain additive migration (new table, backwards compatible, no downtime), and it needs the usual two test-cleanup entries (`_delete_all_test_data` and `delete_all_except_standard_users`).

### Upload

Follow `upload_large_mapping`: parse with `rows_from_csv`, never keep the file, store rows, return a report (rows stored, duplicates, rows with no postcode). Then recompute the check for the whole pool.

**Where the file comes from.** There is no mailing house in between: we write the invite file ourselves, with our own software, from the Postcode Address File in the UK and its equivalent in Australia. That changes the question from "what must the upload cope with?" to "what should our export write?".

**What the files look like today.**

- **UK:** no header row — the first line is already an address — and one column per line: the postcode, then the address lines, filled from the left and empty once the address runs out. Often there is only number and street, then town, after the postcode; the longest has seven address lines. **The postcode is not repeated as the last address line** — your answer — so "number and street, town, postcode" describes the three columns, not three address lines.
- **Australia:** also no header row, and a ragged row — the number of columns varies with the number of lines. It starts with the state and postcode in one cell ("NSW 2000"), then one column per address line, and ends with the state and postcode again. Our export will change to the format below. (The `Aus Delivery Addresses` tab in the spreadsheet is a reworked copy: two columns, the address in the first and "NSW 2000" in the second.)

**Proposal: one format, written by our export, for every country.**

- No header row — the shape of the UK file, which is the one used most.
- **First column: the postcode on its own.** For Australia that means our export writes "2000", not "NSW 2000". Splitting "NSW 2000" in the upload instead is possible — the postcode is the last word — but it is a rule that only holds for Australia, and the UK postcode is two words, so it would need a per-country switch. Better to fix it once, where the file is made. **Agreed: we control all the software that writes these files, so the export changes and the upload does not split anything.**
- **Then the address lines, in order, as many as the address has.** Ragged rows are fine. The state, if wanted, is just another line.
- **The postcode is not repeated** at the end. Today's UK file already does not repeat it, and the Australian export changes anyway, so the upload needs no rule to drop a repeated one. A file that still ends with the postcode stores it as one more address line, which costs nothing: the matcher asks whether what the respondent typed is found in the invited address (§7), so an extra line never counts against them.

**Agreed**, with one later addition: **a country column for jobs across several countries** (§3). With no header row, the file cannot announce it, so the upload would ask: once the project names a country question (§7), the upload offers "the first column is the country", and the postcode moves to the second. Files for single-country jobs keep the format above. The table can get its nullable `country` column when this is built; adding it later is a plain additive migration, so there is nothing to gain by adding it now.

Things that follow:

- **`clean_table` cannot be used as it stands**: it takes the first non-blank row as the header, so it would swallow the first address, and then complain about blank and duplicate header cells. The upload needs its own handling on top of `rows_from_csv`. With the format fixed, it needs no "is the first row a header?" or "which column is the postcode?" choice — but a file with a header row by mistake costs one bogus invited address, silently, so the confirmation step should show the first few rows as they will be stored, and refuse a first row whose "postcode" is obviously a heading.
- **No column mapping.** With no headers there is nothing to match to question keys, which settles that idea. The questions on the respondent side are mapped by the project's settings (§7); the file side is fixed by its format.
- **"Use this address"** still has to fit a variable number of invited lines into the form's fixed questions (§8).
- **Replace, with a download.** Projects that send a second mailing need to add addresses. **Agreed: "replace the whole list" is enough**, provided there is a **download of the current list** in the same format, so the two mailings can be combined outside OpenDLP and uploaded again. A download is worth having anyway, to check what was uploaded. It is generated in memory and never kept (§11), and asks `MANAGE_ADDRESS_CHECK` (below).
- **Size.** A typical invite list is in the low tens of thousands of addresses. That is small: the large-mapping upload already handles 500,000 rows in a request, and even comparing one respondent against a whole 30,000-address list took under a third of a second in the spike (§3). No background task is needed for the upload on size grounds. The whole-pool recheck that follows it is a few hundred respondents (§2): negligible where the postcode narrows, and to be timed where it does not (§3).

### Who may upload and see it

Permissions have changed since this was first written. Code now asks a **permission**, never a role: `ProjectPermission` in `domain/permissions.py` lists them, and the grant tables there are the only place that says which role holds which (`docs/roles-and-permissions.md`). So the question is no longer "assembly managers only?" but "which permission does each action ask?". My proposal:

| Action                                                                                                    | Permission                     | Held today by                         |
| --------------------------------------------------------------------------------------------------------- | ------------------------------ | ------------------------------------- |
| See the Address checking section on Project Details: on or off, how many addresses                        | `VIEW_PROJECT`                 | every project role                    |
| The number waiting — on the review button, and in the warning on the Selection tab                        | `VIEW_RESPONDENT_STATISTICS`   | every project role                    |
| One respondent's address-check state, on their record and through the list filter                         | `VIEW_RESPONDENTS`             | manager, caller, read-only (all data) |
| The settings: the switch, the questions, upload, download and delete of the list                          | **new** `MANAGE_ADDRESS_CHECK` | manager                               |
| The review: the step-through, the plain-text invite list, deciding `OK` or `BAD`, changing or undoing one | **new** `REVIEW_ADDRESS_CHECK` | manager                               |
| Editing a respondent's address, from the review or anywhere else                                          | `EDIT_RESPONDENTS` — unchanged | manager, caller                       |
| Switching the check off for one selection (§6)                                                            | `RUN_SELECTION`                | manager                               |

Why two new permissions, and not existing ones:

- **No existing permission describes the settings.** `EDIT_PROJECT_DETAILS` is closest by where the section sits, but the switch and the list decide who can be selected, which is not a project detail. A permission named for the feature reads plainly in the grant tables, and adding one is cheap: the enum member, its grants, and the test-table rows that say a manager and an admin hold it.
- **The review is separate from the settings** because it is the one the team might one day hand to confirmation callers. With its own permission that is a one-line change to the grant table; reusing `EDIT_RESPONDENTS` would hand it to callers now, which is not what the team asked for.
- **The plain-text invite list goes with the review, not with `VIEW_PROJECT`.** It is the whole list of invited households; a read-only member has no use for it. The download goes with the settings.
- **The three tiers of reading still hold:** Read Only (no personal data) sees the on/off state and the counts, never a respondent's result.
- **Permissions are not stored**, so two new enum members need no migration.

One thing to say out loud: someone holding `EDIT_RESPONDENTS` but not `REVIEW_ADDRESS_CHECK` — a caller — can still change a respondent's address, and if the new address matches, the matcher says `OK`. That is how an edit already works for any answer that feeds a target or `eligible`, the edit is recorded on the respondent, and it clears any earlier decision (§5). I think that is acceptable rather than something to block, but it means "only managers decide" is true of decisions, not of every route to `OK`.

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

The cost is that a query filters on `COALESCE(decision, calc) = 'OK'` and not on one column. At a few hundred respondents per project (§2) that needs no index. **Agreed:** `calc` and `decision` are stored, and the final value is computed.

**Who, when and why go in the comments**, as a `RespondentComment` with `RespondentAction.ADDRESS_CHECK`. A comment already carries the author, the timestamp and free text, and the respondent's activity view already shows comments, so `decided_by` and `notes` columns would duplicate it. Three things to know:

- **Comments survive erasure.** `delete_personal_data` blanks the attributes and keeps the comment text. So the text the system writes must not contain an address: it says something like "Address check: waiting → OK" plus the reviewer's own note, and the address that was identified is the `matched_id` column, not prose. (A reviewer can still type an address into the note, as they can into any comment today.)
- **The new action value needs care on deploy.** Comments are JSON, so no database enum changes. But `RespondentComment.from_dict` does `RespondentAction(value)`, which raises on a value it does not know — so during a rolling deploy, the previous release would fail to load a respondent whose comments include `ADDRESS_CHECK`. Shipping the feature behind a flag that is off for its first release covers this; without a flag, the enum member has to ship one release before anything writes it.
- **The review queue does not need them.** Listing who is waiting reads the columns. Only the single-respondent view reads the comment, to show who decided.

The three columns are nullable additions, which is a backwards-compatible migration. I would store the values as short strings, not a database enum type, so that a later change of values is not a two-release job.

**Not stored: the reason and the candidates.** Why something is `CHECK`, and which invited addresses are closest, can be worked out again by running the matcher when the review screen opens. Storing them would mean keeping them in step with the invite list.

Storing the **matched invited-address id** is worth it. It lets the review screen show what was matched, lets us spot five registrations from one address, makes "how many invited households responded" a query, and helps with erasure (§11).

### When the address changes

Any edit to one of the address questions re-runs the matcher, as it does for computed questions. The question was what happens to an existing human decision. Your answer from review reframes it: in practice the edit and the decision are one act — the reviewer sees a typo, fixes it, and marks it `OK`.

That suggests two rules, both now agreed:

- **An address edit clears the decision, unless the same action sets one.** A decision was about the old address. If the reviewer fixes the address and decides in one go, the decision stands; if someone edits the address later for another reason, the respondent goes back to whatever the matcher now says.
- **"Use this address"** (§8) is the common case made into a button: it copies an invited address into the respondent's address questions. The matcher then says `OK` by construction, so no decision needs recording at all — only the comment saying who did it.

The team's answer (§12) is that reviewers **generally leave what the respondent typed**, and correct it in two situations: a typo in the postcode; and two people at one address who wrote it differently, corrected so that `check_same_address` sees them as one household at selection. A Scottish flat is occasionally put into a standard form, but mostly it is accepted as typed when it is plainly another way of writing an invited address (§3).

So "it is this one" — a decision of `OK` plus the matched id, with the address untouched — is the main button, and "Use this address" is the occasional one. The two rules above still hold; the first simply applies less often than I had assumed.

### Two people at one address

The second of those corrections is a job the matched id can take over. Today it is done by eye, and only when the two rows happen to sit near each other during review; the team would like it checked more broadly.

Two respondents with the **same matched invited-address id** are at the same address, however each of them typed it. That gives us, cheaply:

- **In the review**, a note on each such respondent — "another respondent matched this address" — with a link, across the whole pool and not only among neighbouring rows.
- **A way to make them agree**: "Use this address" on both writes the identical invited address into each, after which the existing `check_same_address` comparison works with no change to selection.

The better fix is for the household rule to compare matched ids instead of typed text (§7), which needs no rewriting of anybody's address. That is a change to how selection reads the pool, and is its own piece of work. Either way it only covers respondents who have a matched id, which is one reason to ask for one whenever there is a candidate (§8).

### Knock-on changes with option A

- **Export and import — wanted, but a second round.** The respondent export should carry the effective value. `IMPORT_LIFTED_COLUMNS` could lift an `address_check` column from a CSV into `address_check_decision`, which gives a migration path for pools that were checked in a spreadsheet — their `ok` / `BAD` decisions arrive as human decisions — and a way to mark an imported top-up group (§6). **Agreed: allow for it now, build it later.** Nothing in the first round should make it harder: a decision is a plain column a later import can write, and the name is reserved now (next point). What an import carrying the column means in detail — case, unknown values, a `CHECK` in the file, whether it overrides an existing decision — is left for that round.
- **`address_check` becomes a reserved name — in the first round.** You have confirmed that no database project uses it today, so nothing existing collides, and reserving it now keeps it that way until the import is built. In code that means adding it to the reserved respondent field names, so a question or a target can no longer be called `address_check`. Adding it to `IMPORT_LIFTED_COLUMNS` — so that an import treats the column as the decision and does not reject the header (`is_reserved_import_header`) — comes with the import. Until then an import carrying the column is refused like any other reserved header, which is the safe default.
- **Erasure.** `delete_personal_data` must clear the three columns. The matched id matters most: the invite list is kept after erasure, so a matched id left behind would still say which address the erased person lived at (§11).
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

**One thing to look at again in the light of the team's answers.** Excluding `CHECK` is the one place this design fails closed, and the team's principle is to fail open. With about 85% of `CHECK`s being legitimate (§2), a selection run over an unreviewed queue leaves out many more invited people than uninvited ones. I still think exclude-and-warn is right: the review is expected to be finished before a real selection, as it is today, and letting unreviewed addresses into a draw quietly would be worse. But it makes the warning do real work. It should give the number, say plainly that most of these people are probably eligible, and sit beside the button that starts the selection. **Agreed: `CHECK` stays excluded, with the blunter warning.**

### Relaxing the check

In the spreadsheet the check is a target, so it can be loosened as well as removed. The team relaxes it in four situations, and a filter covers the three that matter:

| When                                                                                                                | What they do today                                                                                                                                                  | With a filter                                                                                                                                          |
| ------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A few `BAD` addresses, and the targets are hard to hit                                                              | Drop the check entirely                                                                                                                                             | **Switch the check off for this selection** — an option on the selection, recorded in `settings_used`                                                  |
| A very low response rate: take anyone who looks like a real person                                                  | Remove the target                                                                                                                                                   | The same option                                                                                                                                        |
| One or two people have target values that are hard to fill                                                          | Change them from `BAD` to `OK` by hand, if the client agrees                                                                                                        | **Already there:** the reviewer changes the decision to `OK`. The note on the comment is where "client agreed" is recorded (§5)                        |
| A "database top-up": people who stayed on the database from an earlier job are emailed, and have no invited address | Usually switch the check off. Very rarely, set the maximum for `BAD` to 25% or 50% of the panel, so most of those selected still come from this round's invitations | Switch the check off, or see below. **The percentage cap is not carried over** — a filter cannot express "at most N", and the team can live without it |

So the filter stands, and no target-shaped escape hatch is needed.

**A better answer for a top-up than switching the check off.** Switching it off lets in everyone, including this round's `BAD`s. The top-up people are a known group who were never sent a letter, so the check does not apply to them — which is different from failing it. If they can be told apart when they arrive, they can be given a decision of `OK` in bulk, with a comment saying why, and the check then carries on applying to everyone who was invited by post.

The team's answer is that **they mostly come in through the ordinary registration page**, and occasionally by a separate import. Through the ordinary page they cannot be told apart: a top-up respondent's address is not on the list, so they arrive as `CHECK` with "postcode not on the list" or "no number matches" — the same reasons a leaked link produces. The reviewer cannot tell the two groups apart from the address, which is the whole point.

So for a top-up arriving by the registration page, the options are:

- **Switch the check off for the selection**, as today. Always available, and the only option in the first round.
- **A registration page of its own.** A project can already have more than one registration page (`allow_multiple_registration_pages`). A setting on a page — "respondents from this page are not address-checked" — would give them `OK` on arrival with a comment naming the page. Small to build, but it means the team sending top-up emails with a different link, which is a change of habit.
- **For an import**, the lifted `address_check` column (§5) does it: put `OK` in the column for every row. That arrives with the import work in the second round.

I would leave all of this out of the first round and keep "switch it off" as the answer for now. The per-page setting is the one worth coming back to if top-ups turn out to be common.

A middle setting — include those still waiting, but not `BAD` — is as easy to build as the on/off option. Nobody has asked for it, and with `CHECK` staying excluded it is not being built.

---

## 7. Knowing which questions are the address

The matcher needs two roles: **the postcode question** and **the address-line questions, in order**. City is probably not needed in the UK — the postcode already implies it, and it adds another thing to mistype. In Australia it is needed: the suburb is what tells two streets of the same name apart (§3), so there the suburb question is simply listed as one of the address lines.

The two sides will rarely have the same number of lines. A UK invite file often has two after the postcode — number and street, then town — but can have up to seven, and a registration form typically asks for two or three, not always split the same way. So the word comparison has to ask "is what the respondent typed found in the invited address?" and not "are the two strings alike?" — otherwise every respondent who leaves out the county scores badly.

Your options, plus one:

| Option                                            | For                                                                | Against                                                                                                                  |
| ------------------------------------------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------ |
| A setting holding a list of question keys         | Simple; mirrors `check_same_address_cols`                          | A flat list does not say which one is the postcode.                                                                      |
| A setting holding the two roles explicitly        | Says which question is the postcode and what order the lines go in | A little more modelling.                                                                                                 |
| A flag on each question ("use for address check") | Visible where questions are edited                                 | Still needs a role (postcode or line) and an order, so it is really an enum plus the question order, spread across rows. |
| Match CSV headers to question keys                | No configuration                                                   | Fiddly, as you said; and the invite file has no headers to match (§4).                                                   |
| Reuse `check_same_address_cols`                   | One definition of "the address" for both features                  | Same flat-list problem; and a project may want one feature without the other.                                            |

I would go for **explicit roles**: one postcode question, an ordered list of address-line questions, stored with the address-check settings for the project. The file side has the same two roles fixed by its format (§4) — postcode first, lines after — so the two sides never need matching names.

Keys or ids? I found no way to rename a question's key — the schema service's update functions do not take one — so referring to questions by key is as safe here as it is for `derived_from` and `check_same_address_cols`, and is the simpler choice. What does need guarding is **deleting** a question the address check uses, the way `derivations_depending_on` guards a computed question's source.

Worth a thought for later, not now: `check_same_address_cols` answers the same question ("which columns are the address") for the household rule. If the address check introduces a proper definition, the household rule could read it too, and could compare matched invited-address ids, or normalised addresses, instead of raw strings. That is a separate change, and the team's wish to catch two people at one address more reliably (§5) is the reason to do it.

**Switching it on.** I had suggested the check is on whenever the project has address-check settings, with no separate switch. Your sketch of the settings page has an explicit enable/disable, and on reflection that is better: the list can be uploaded and the questions chosen before the check starts counting, and it can be switched off without losing the list. To keep the switch from getting out of step with the rest:

- **It can only be switched on once the questions are chosen and a list is uploaded.** "On, with nothing to check against" would exclude everybody from selection.
- **Switching it on rechecks the whole pool**, so respondents who registered before it was on are checked too.
- **Switching it off keeps everything** — list, `calc` values, decisions — and only stops the gate (§6). Switching it back on rechecks.
- **Deleting the list switches it off**, and the page says so.

This project-level switch is not the same as switching the check off for one selection (§6), which leaves the project's check running. A feature flag (`FF_…`) can hide the whole thing while it is being built.

**Where the set-up lives — decided for the first version.** The candidates and why none is a clean fit:

- **Project Details** — not an obvious home, but it is where project-wide settings already sit.
- **Registration** — the address is made of questions defined there; but the check applies to every respondent, including imported ones, not only to those who register.
- **Respondents** — it adds to them; but no other respondent configuration lives there.

So, for now: a new **"Address checking"** section on Project Details, between "Registration link" and "Team". It shows whether the check is on and how many invited addresses are loaded, and links to a settings page with:

- the on/off switch
- upload, download and delete of the invited addresses (§4)
- the choice of the postcode question and the address-line questions (above)

**A full-page modal, like the registration page editor.** I had argued for a page over a modal: the upload has a confirmation step showing the first rows as they will be stored (§4), and choosing an ordered list of questions is a form of its own, which needs each step to have a URL and a working back button. The registration page editor already does exactly that — a server-rendered modal over the pages list, with its own URL, which survives a reload — so the settings follow the same pattern, over Project Details. The section on Project Details stays small either way. Revisiting the home once the team has used it is cheap: it is one section and one link.

---

## 8. Human review

The reviewer needs, for each `CHECK`:

- the address as the respondent typed it
- the reason (`postcode not on the list`, `no matching number`, …)
- the closest invited addresses, ideally with the differences made obvious
- the actions below

And across the queue: a count, a filter on the respondents list by address-check state and by reason, and a bulk action.

What the team said about the work today (§12) puts three things on the list that I had as optional:

- **A way to look through the whole invite list.** The matcher's suggestions (§3) should make it rare, but when they are wrong the reviewer needs what they have now — the ability to hunt — without leaving the review. **A plain-text view of the whole list is enough**, in a tab of the review: sorted by postcode, one address to a line, so the browser's own find (Ctrl-F) does the searching, as it does in the spreadsheet today. It is far less to build than a search, works the way the reviewers already work, and a search box can come later if Ctrl-F proves too blunt. A few tens of thousands of short lines is a page of one or two megabytes: heavy, but workable, and it can be loaded only when the tab is opened. It shows nothing the reviewer could not already download (§4).

- **A bulk `BAD`.** The large batches of `BAD` come from a sign-up link getting out (once, into a newspaper article), which shows up as a run of "postcode not on the list". Filter by reason, select, reject. The same mechanism gives the bulk `OK` a database top-up needs (§6). On reflection this can wait for a second round — see below.
- **"Another respondent matched this address"**, so that two people at one address are noticed wherever they sit in the queue (§5).

The quick cases today are the ones the matcher is meant to remove altogether: the right address at the right postcode, written in a way the formula does not recognise.

### Where it lives and how it flows

Your sketch: a button on the Respondents tab, "Address check review", with the number waiting. It opens a step-through of the waiting respondents, one at a time, with buttons for "it is this address", `BAD` and "skip", moving on to the next one by itself. You were not sure a list view is needed.

I agree with the shape — one at a time is how the work is done, and moving on by itself is what makes 60 reviews feel like 60 clicks and not 60 errands. Four suggestions:

- **A full-page modal with a URL per respondent**, like the registration page editor, over the Respondents tab. Each respondent's screen holds the typed address, the reason, a few candidates, the invite list to look through, and possibly a link to another respondent at the same address — too much for an ordinary dialog, but fine for a full-page modal. A URL per respondent (`…/address-check/review/<respondent id>`) gives a working back button, survives a reload, and is what the link to the other respondent points at. It looks like a step-through: "12 of 60", Next, Skip.
- **Not a disabled button.** The GOV.UK Design System advises against disabled buttons — low contrast, and no way to find out why. With nobody waiting, show "No addresses waiting for a check" in its place, or keep the button with "0" and let the page say so.
- **One more button: "OK — none of these".** We decided that `OK` does not need a matched address (below). Without the button, a reviewer accepting the "7 Some Street" case has to point at a candidate that is not quite right or skip for ever.
- **Skip leaves the respondent `CHECK`** and puts them at the back of the queue for this session. After each decision, the page says what was recorded and how many are left, and moves focus to the next respondent's heading, so a screen reader user hears where they are.

**A list view: yes, but a cheap one.** A filter on the existing respondents list by address-check state (`OK` / `CHECK` / `BAD` / not checked) answers "who did we reject?" and "who is still waiting?" without a new screen. It is also where a bulk action would hang (below).

### What goes in the first round

Following your "allow for it, don't solve it all now" for the import (§5), I would split the review the same way.

**First round:**

- The step-through page, with "OK — it is this one" against each candidate, "OK — none of these", `BAD` and Skip
- The plain-text view of the whole invite list, for Ctrl-F — the team's most painful case today (§3), so it earns its place
- The "another respondent matched this address" note — cheap, since it reads the matched id
- A link to the respondent's ordinary edit page, for the hand-edited address; the matcher reruns on save, and the save returns to the review. This is the common correction — a mistyped postcode, which once fixed often turns the respondent `OK` by itself — so the round trip has to be smooth. If it proves clunky, a postcode field in the review itself is the next step
- The filter on the respondents list
- On the respondent's own page, the address-check state and a way to change the decision, which covers "a decision can be changed later" and Undo

**Later:**

- **"Use this address"** — the fiddly line-fitting below, for a case reviewers rarely need
- **Bulk actions.** A leaked link is rare, and with the step-through moving on by itself, rejecting fifty in a row is tedious but quick. Bulk `OK` mattered mainly for top-ups, which stay "switch the check off" for now (§6).

**Agreed:** both wait for a later round, and the first round is as listed above.

### The actions

| Action                  | What it does                                                                                           | Stored                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------------ | -------------------------------------------------- |
| **OK — it is this one** | Accepts a suggested invited address and leaves what the respondent typed. **The main action**          | `decision` = `OK`; matched id; comment             |
| **OK — none of these**  | Accepts on the reviewer's judgement, without pointing at an invited address                            | `decision` = `OK`; no matched id; comment          |
| **Use this address**    | Copies a suggested invited address into the respondent's address questions; the matcher then says `OK` | address edited; `calc` = `OK`; matched id; comment |
| **BAD**                 | Rejects                                                                                                | `decision` = `BAD`; comment                        |
| **Skip**                | Moves on; the respondent stays `CHECK`                                                                 | nothing                                            |
| **Edit the address**    | The reviewer retypes it by hand (a typo with no good suggestion); the matcher runs again               | address edited; `calc` recomputed; comment         |
| **Undo**                | Removes the decision; back to what the matcher says                                                    | `decision` emptied; comment                        |

All but "Use this address" are in the first round, "Edit" and "Undo" by way of the respondent's own pages (above).

**Leaving the address alone is the norm.** Reviewers generally keep what the respondent typed, so "OK — it is this one" leads. "Use this address" is for the two cases where they do correct it today — a postcode typo, and two people at one address who wrote it differently (§5) — and the occasional Scottish flat. Three things it needs:

- **Invited addresses stored as lines** (§4). The two sides will not have the same number of them: an invited address has anything from one to seven lines, and a form two or three. The rule I would start with: fill the form's lines one for one, and put whatever is left over into the last, separated by commas; a single invited line goes into the first and the others are emptied. This is the roughest part of the feature, and one more reason it is not the main button.
- **It overwrites what the respondent typed**, and nothing keeps the old value: an edit comment holds the reviewer's words, not the before-and-after. Probably fine, since the old value was a typo, but worth saying out loud.
- **It may change target values**, when the postcode changes (§5).

**`OK` does not require a match.** I had leaned towards requiring one. The team's answer is that this is the reviewer's call: they can judge an address near enough — the strict form is "7B Some Street" and the address in everyday use is "7 Some Street" — and where a match is ambiguous they give the benefit of the doubt, so as not to exclude a legitimate respondent. So the matched id is optional on a decision of `OK`.

The screen should still make pointing at an address the easy path. In the 7B case there is an invited address to point at, and choosing it costs nothing; "none of these" is for when there really is none. The reason to nudge is practical, not a matter of principle: a decision with a matched id is what lets us notice a second respondent at that address (§5) and count how many invited households responded.

### Settled in review

- **Who can review:** project managers only, for now — expressed as a new `REVIEW_ADDRESS_CHECK` permission granted to the assembly-manager role, not as a role check (§4 has the full mapping). Opening the review to confirmation callers later is a change to the grant table.
- **A decision can be changed later.** Every change writes a comment.
- **The registrant is not told.** The registration succeeds as normal either way.

- **The interface words stay `OK` / `CHECK` / `BAD` for now.** The team knows them from the spreadsheet; better names can come later, with the team. They still go through a translated labels dict rather than rendering a stored value, so renaming them later is a change to the dict and the catalogues, not to the data.

This is a new UI surface, so the `ui-components` skill, the accessibility rules and `docs/language.md` all apply when we get there.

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

**Your answer: maybe — we do not keep the full addresses for many past projects, but if the experiment is set up, you can find something.** So the order is: build the experiment first, then go looking for data to feed it. Concretely, a small script that reads one past spreadsheet — the respondents with the formula's and the reviewer's verdicts, and the invite list — runs the matcher, and prints only counts and the reasons for each remaining `CHECK`. No addresses in its output, so what it prints can be pasted back here. It can live in the repository, since it holds no data, and you run it on your own machine against whatever sheets still exist. Even one UK project and one Australian one would tell us a lot; a Scottish one is the bonus.

**It reads the Google Sheet directly** — your suggestion, and better than exporting CSVs, which would be one more copy of the data on disk to remember to delete. The script takes:

- the spreadsheet's URL
- the name of the respondents tab and the name of the invite-list tab
- the path to a service-account JSON file, defaulting to `GOOGLE_AUTH_JSON_PATH` as the app does; the sheet has to be shared with that account
- on the respondents tab, which columns hold the address lines, the postcode, the formula's verdict and the reviewer's verdict, by header name, since those differ from sheet to sheet. If one is missing or not found, the script prints the tab's headers and stops — headers are not personal data, so that output is safe to paste too

Notes on it:

- **gspread is already a dependency**, and `sortition_algorithms.make_gsheet_client` builds a client from a service-account file, as `adapters/gsheet_access.py` does. Read-only use: nothing is written back to the sheet, and nothing is written to disk.
- **The invite tab is read as the old sheets have it**, not in the new upload format (§4): the UK tab with the postcode in its own column, the Australian one with the address in one cell and "NSW 2000" in the next. So the script needs to be told which shape it has, and splits "NSW 2000" itself — the per-country rule I argued against for the upload is fine in a throwaway measuring script.
- **Reading is kept apart from measuring**: one function turns the tabs into rows, another runs the matcher and counts. A CSV reader is then a small addition if a project's data only survives as a downloaded file.
- **Where it lives**: `scripts/measure_address_check.py`, run with `uv run`. It imports the matcher from the domain layer, so it measures exactly the code that will run.

---

## 11. Personal data

The invite list is a new store of personal data and of a new kind: addresses of people who have, for the most part, never interacted with us. An address with no name is still personal data when it points at a household. I am not a lawyer; this section says what the design must allow for, not what the law requires.

- **No raw file is kept.** The upload is parsed in memory and only rows are stored, as with the large mapping. This fits the existing rule against long-term copies of uploaded files.
- **The rows are findable.** One table, keyed by project, so they can be listed and deleted.
- **Retention.** The team's answer is that the invite list is **generally kept after the respondents' details are deleted**. I had assumed it had no purpose after the last replacement selection; evidently it does — it is the record of which households were invited, which is a fact about the mailing, not about any respondent. So the list lives as long as the project's other records, with a manual "delete invited addresses" action (on the settings page, §7) for when it should go sooner. **Decided: it is never deleted automatically** — not on archiving (the 1379 archive work deletes nothing either), and not after a set time. Replacing or deleting the list by hand are the only ways it goes. The app has no way to delete a project today; the table's foreign key to the project should still cascade, like the other per-project tables, so that a project deletion added later takes the list with it rather than failing. What we should write down, in `docs/personal-data.md`, is why the list is kept: an address list held "because nobody deleted it" is hard to defend; one held "as the record of the mailing" is a stated purpose.
- **Erasure of a respondent does not touch the invite list.** **Decided by the team.** The address was invited whether or not the person later asked to be forgotten. What erasure must do is cut the link: `delete_personal_data` clears the respondent's matched invited-address id (§5) along with the other two columns. Otherwise the blanked respondent row would still point at their address, and the erasure would be undone by a join. The comment the system wrote does not name the address (§5), so nothing else needs clearing.
- **The download** (§4) is a fresh copy of the list each time it is used. It is generated in memory and sent, never written to disk or kept, which fits the rule against long-term copies of generated files. Once downloaded it is in the organiser's hands, like any other export.
- **Cloning a project** should copy the address-check settings and not the invited addresses.
- **Logging.** Counts and ids only; never an address or a postcode in a log line. `censor_pii` will not catch an address in free text.
- **`docs/personal-data.md`** needs a section on the invite list when this is built.

---

## 12. Decisions and open questions

### Decided

| What                                | Decision                                                                                                                                   | Section |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | ------- |
| Target or filter                    | Filter                                                                                                                                     | §6      |
| Relaxing the check                  | Off for one selection, or individuals let through. No "at most N `BAD`" quota                                                              | §6      |
| `CHECK` at selection time           | Excluded, with a blunt warning beside the start button. Selection is not blocked                                                           | §6      |
| Where the result is stored          | Dedicated fields on the respondent; who and when in the comments                                                                           | §5      |
| The columns                         | `calc` and `decision` stored, the final value computed; plus the matched id                                                                | §5      |
| Editing an address                  | Clears the decision, unless the same action sets one                                                                                       | §5      |
| Two people at one address           | Flagged in the review now; the household rule reading matched ids is later                                                                 | §5      |
| Database top-ups                    | Switch the check off for the selection, for now; a per-page exemption later if needed                                                      | §6      |
| Postcode not on the list            | The matcher suggests from the whole list, but never says `OK` across postcodes                                                             | §3      |
| A mistyped postcode                 | `CHECK`. The reviewer corrects it if they find the address, which often gives `OK`; if still `CHECK` but plainly legitimate, they say `OK` | §3, §8  |
| Scottish flats                      | Street number matches, flat written differently: `CHECK`, with the flats at that number first                                              | §3      |
| The invite file                     | One format: no header, postcode alone first, then the lines. A country column later, for jobs across several countries                     | §3, §4  |
| The on/off switch                   | On only with questions chosen and a list uploaded; on rechecks the pool; deleting the list turns it off                                    | §7      |
| `address_check` as a name           | Reserved. No database project uses it today                                                                                                | §5      |
| Who may review                      | Project managers only, for now, through a new `REVIEW_ADDRESS_CHECK` permission; the settings through a new `MANAGE_ADDRESS_CHECK`         | §4, §8  |
| Can a decision be changed           | Yes                                                                                                                                        | §8      |
| `OK` without a matched address      | Allowed — it is the reviewer's judgement                                                                                                   | §8      |
| The main review action              | "OK — it is this one", leaving the address as typed. "Use this address" is the exception                                                   | §8      |
| The review actions                  | As in §8, with "OK — none of these"                                                                                                        | §8      |
| Settings and review screens         | Full-page modals with their own URLs, like the registration page editor                                                                    | §7, §8  |
| Looking through the invite list     | A plain-text tab for Ctrl-F; a search box only if that proves too blunt                                                                    | §8      |
| Is the registrant told              | No                                                                                                                                         | §8      |
| Interface words                     | `OK` / `CHECK` / `BAD` for now, through a labels dict; better names later with the team                                                    | §8      |
| Where the review lives              | A button with a count on the Respondents tab, stepping through one respondent at a time                                                    | §8      |
| Where the set-up lives              | An "Address checking" section on Project Details, opening the settings. For now                                                            | §7      |
| Second mailings                     | Replace the whole list; a download makes combining outside OpenDLP possible                                                                | §4      |
| Erasure and the invite list         | Erasing a respondent does not remove their invited address; the list is kept                                                               | §11     |
| Export and import                   | Wanted; a second round. The first round reserves the name and leaves room                                                                  | §5      |
| Outside the UK                      | Must work from the start; Australia is the live case                                                                                       | §3      |
| A code on each letter               | No — identical letters keep the cost down                                                                                                  | §9      |
| Pick your address from a list       | No                                                                                                                                         | §9      |
| A commercial address finder         | Not now; possibly later                                                                                                                    | §9      |
| Sizes to design for                 | A few hundred respondents; low tens of thousands of invited addresses                                                                      | §2, §4  |
| The review button with none waiting | Not disabled: "No addresses waiting for a check" instead                                                                                   | §8      |
| The review's first round            | The step-through, the plain-text invite list, the same-address note, the list filter, and changing a decision from the respondent's page   | §8      |
| Later rounds of the review          | "Use this address" and bulk actions                                                                                                        | §8      |
| The measuring script                | First, reading the past Google Sheets directly; then the hunt for sheets to run it on                                                      | §10     |
| The UK invite file                  | The postcode is not repeated as the last line; up to seven address lines after it                                                          | §4      |
| The Australian invite file          | Our export changes to the one format; the upload does not split "NSW 2000"                                                                 | §4      |
| Deleting the invite list            | Never automatic; by hand only, or by replacing it                                                                                          | §11     |
| The two new permissions             | `MANAGE_ADDRESS_CHECK` and `REVIEW_ADDRESS_CHECK`, project managers only; other actions use existing permissions                           | §4      |
| A caller editing an address         | May turn a respondent `OK` if the new address matches, as for any edited answer; not blocked                                               | §4      |
| A country column                    | Deferred until a job across several countries needs it; the narrowing key is kept in one function                                          | §3, §4  |

### What the team told us

The answers to the questions from the first review, and where each one landed in this document.

| Question                                           | Answer                                                                                                                                                                                                                                                                                                                                            | Where it landed |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| How many `CHECK`, and how many of those `BAD`?     | Five recent jobs: 19% of respondents `CHECK`; 15% of those `BAD`. The team expects the matcher proposed here to cut the `CHECK`s.                                                                                                                                                                                                                 | §2, §10         |
| What does the invite file look like?               | Standard UK: no header row; the postcode, then `address_line_1` to `address_line_7`, filled from the left and empty after the address ends.                                                                                                                                                                                                       | §4              |
| Do reviewers correct the address, or leave it?     | Generally leave it. They correct a typo in the postcode; sometimes standardise a Scottish flat; and make two entries for one address agree so that `check_same_address` works — which today only happens when the two rows are near each other, and which they would like checked more broadly.                                                   | §5, §8          |
| Can something be `OK` without matching an address? | Yes. The reviewer can judge an address near enough ("7B Some Street" strictly, "7 Some Street" in everyday use). An ambiguous match gets the benefit of the doubt: "we don't want to accidentally exclude legitimate respondents", so they fail open.                                                                                             | §3, §8          |
| Which `CHECK`s are quick and which painful?        | Quick: the right address and postcode, written so the formula misses it. Painful: a typo in the postcode, which means searching the whole address file for bits of the address; and Scottish addresses, which are written in many ways.                                                                                                           | §3, §8          |
| What is `BAD` in practice?                         | Typos in the postcode. Someone very near an invited address — a neighbour shown the letter, a letter delivered to the wrong door. Occasionally the sign-up link ends up online (once in a newspaper article) and many uninvited people register. Very occasionally no proper address, only a postcode, or an address outside the area altogether. | §3, §8          |
| When is the check relaxed, and how?                | Dropped entirely when targets are hard to hit or the response is very low. One or two individuals moved from `BAD` to `OK` by hand, with the client's agreement. For a database top-up it is usually switched off; very rarely the maximum for `BAD` was set to 25% or 50% — an ability the team can live without.                                | §6              |
| Outside the UK from the start?                     | Yes. Australia already has its own spreadsheet formula (`gemini-sheets-write-up-aus.md`).                                                                                                                                                                                                                                                         | §2, §3          |

From the third review:

| Question                                      | Answer                                                                                                                                                                                                                                                                                                                 | Where it landed |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| The Australian invite file's columns?         | The spreadsheet tab has the address in one cell and the state with the postcode ("NSW 2000") in another; the formula reads only the first. The original file has no headers and ragged rows: state and postcode, then one column per address line, then state and postcode again. The respondents give a postcode too. | §2, §3, §4      |
| The UK file, and which mailing house?         | No mailing house: we write the files ourselves from the Postcode Address File. Often three lines — number and street, town, postcode — and up to eight.                                                                                                                                                                | §4, §7          |
| How do database top-ups arrive?               | Mostly through the ordinary registration page; occasionally a separate import.                                                                                                                                                                                                                                         | §6              |
| What form are Scottish flats standardised to? | Mostly they are not: if the typed address looks like another form of an invited address at the same postcode, the reviewer says `OK` and leaves it. Notes in `scottish-flat-addresses.md`.                                                                                                                             | §3, §5, §8      |
| Can we measure on past spreadsheets?          | Maybe. Full addresses are not kept for many projects, but if the experiment is set up, some can be found.                                                                                                                                                                                                              | §10             |
| Second mailings: replace or add?              | Replacing with the combined list is fine, with a download so it can be combined outside OpenDLP. A download is worth having anyway.                                                                                                                                                                                    | §4              |
| How long is the invite list kept?             | Generally kept after the respondents' details are deleted. Erasing a respondent does not remove their invited address.                                                                                                                                                                                                 | §11             |
| Where does it live, and the words?            | `OK` / `CHECK` / `BAD` for now. Set-up in a new Project Details section; review from a button on the Respondents tab, one respondent at a time. A list view, maybe.                                                                                                                                                    | §7, §8          |
| Export and import of the result?              | Wanted, but can be a second round. Allow for it; don't solve it all now.                                                                                                                                                                                                                                               | §5              |

From the fourth review:

| Question                       | Answer                                                                                                                                                                                                            | Where it landed |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| Is a postcode typo `BAD`?      | No — it is `CHECK`. A reviewer who finds the address corrects the postcode, and the check often turns `OK` by itself. If it is still `CHECK` and the reviewer is satisfied the address is genuine, they say `OK`. | §3, §8          |
| Searching the invite list?     | A plain-text tab of the whole list, searched with Ctrl-F or by eye, would do.                                                                                                                                     | §8              |
| Pages or modals?               | Full-page modals with their own URLs, as for configuring a registration page.                                                                                                                                     | §7, §8          |
| Jobs across several countries? | Some jobs span the EU, where several countries have four-digit postcodes. Should there be an optional country column?                                                                                             | §3, §4          |

From the fifth review:

| Question                       | Answer                                                                                                                                        | Where it landed |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| No disabled review button?     | Fine.                                                                                                                                         | §8              |
| The first round of the review? | Fine; "Use this address" and bulk actions can wait.                                                                                           | §8              |
| Who may review?                | Permissions have changed: ask a permission from `domain/permissions.py`, not a role.                                                          | §4, §8          |
| The measuring script?          | Data is in Google Sheets: give the script the sheet's URL, the tab names and a service-account JSON file, and let it read the sheet directly. | §10             |
| The country column?            | Defer it.                                                                                                                                     | §3, §4          |

From the sixth review:

| Question                                         | Answer                                                 | Where it landed |
| ------------------------------------------------ | ------------------------------------------------------ | --------------- |
| The two new permissions, and a caller's edit?    | Both fine.                                             | §4              |
| Does the UK file repeat the postcode?            | No.                                                    | §4, §7          |
| Who changes our export software?                 | We control all of it, so fix the format there for now. | §4              |
| Should the invite list be deleted automatically? | No, never.                                             | §11             |

### For you to confirm

Nothing at the moment.

### Still to ask

Nothing at the moment: what remains is to measure or to check, below.

### Still to check, not questions for the team

- The actual UK spreadsheet formulas, against the Gemini description (§2). The Australian write-up already quotes its formulas.
- How long a whole-pool recheck takes for an Australian project, where a postcode still leaves hundreds of candidates, and for the whole-list fallback with no postcode at all — to decide whether it runs in the request or as a background task (§3, §4). For a UK project the pool is a few hundred people and the question does not arise.

---

## 13. A possible order of work

Not a plan — just the dependencies as I see them, to help the team discussion.

1. **Matcher** as pure domain code with a table of test cases — UK, Scottish and Australian. No database, no UI; it can be written and reviewed while the remaining questions are out.
2. **Measuring script**, reading a past Google Sheet directly, then **measure** on whatever past spreadsheets can be found (§10), and adjust the rules. Needs you to run it; nothing else waits on it.
3. **Invited-address table, upload, download and delete, and the settings page** on Project Details, with the two new permissions (§4, §7). Alongside it, outside this repository, we change our Australian export to the one format (§4).
4. **Result storage and the four write paths, plus whole-pool recheck**, and the on/off switch. `address_check` reserved. Behind a feature flag from here on (§5 explains why the flag also matters for the deploy).
5. **The selection gate** — possibly preceded by pulling the "available for selection" rule into one place. Erasure clears the three columns in the same step, since the gate is when the columns start to matter.
6. **Review step-through, list filter, counts on the Selection tab**, with the plain-text invite list and the same-address note (§8).
7. **Clone, documentation** (`docs/personal-data.md`, the explainer).

**Second round:** export and the lifted import column (§5); "Use this address" and bulk actions (§8); a registration page whose respondents are not checked, for top-ups (§6); the household rule reading matched ids (§7); a country column for jobs across several countries (§3, §4).

Nothing in the order above waits on an answer from the team: the formats, permissions and first-round scope are all agreed (§12).
