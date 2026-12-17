# Address Check — Domain, Data and Service Layer Plan

**Status:** Third draft. Nothing implemented. Two rounds of answers (2026-12-15, 2026-12-16) are integrated and **every question is decided** — the outcomes are in one table in §14. Ready to implement, starting at step 1 of §12, when you say so.
**Date:** 2026-12-15
**Issue:** 1335
**Reads from:** [research.md](research.md) — section references (§3, §5 …) are to that document. Its decisions are taken as given and not reopened here, except where the code has moved since (Q8) or where building it raises something the research did not cover (Q5, Q6, Q11).

**Scope:** the domain model, the tables and repositories, and the service functions. No routes, templates or JavaScript — but the service functions the screens will call are listed, so the UI plan can be written against them.

All addresses in this document are made up.

---

## 1. The shape in one page

Three new things are stored, and one pure function sits in the middle:

```
invited_addresses          address_check_settings        respondents (+4 columns)
  one row per address        one row per project           address_check_calc
  keyed by project +         enabled, postcode question,   address_check_reason     (Q4)
  normalised postcode        address-line questions        address_check_decision
                                                           address_check_matched_id
            \                        |                        ^
             \                       v                        |
              +-->  domain/address_matching.py  (pure)  ------+
                    check_address(entered, candidates) -> MatchResult
                    suggest_addresses(entered, whole list) -> ranked candidates
```

- **`domain/address_matching.py`** — the matcher. No database, no Flask. Two entry points: one gives the verdict from the invited addresses _at the respondent's postcode_; the other ranks suggestions from the _whole list_ for the reviewer. The verdict never needs the whole list (§3: a different postcode is never matched automatically), which is what keeps every write path and the whole-pool recheck cheap.
- **`domain/address_check.py`** — the small value objects: the enums, `InvitedAddress`, `AddressCheckSettings`.
- **Three service modules** (Q1):
  - `service_layer/invited_address_service.py` — upload, download and delete of the list.
  - `service_layer/address_check_service.py` — the settings and the switch, applying the check to one respondent, the whole-pool recheck, the counts, the helpers the gate's callers use. The only one `respondent_service` imports.
  - `service_layer/address_review_service.py` — the review queue and the decisions.
- **The gate** — one more condition on "available for selection", preceded by pulling that rule into one place (§6).

### What I checked in the code

Things the research said that I confirmed, and things that have changed since it was written:

| Research says                                                        | In the code today                                                                                                                                                                                                                          |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| The availability rule is written out in five places (§6)             | Confirmed: `Respondent.is_available_for_selection`; `get_by_assembly_id(eligible_only=True)`; `get_by_assembly_id_paginated(eligible_only=True)`; `count_available_for_selection`; `get_attribute_value_available_counts`. Plus the fake repository's copies. The dashboard and `replacement_targets` call the last one; `target_checking` calls the count. |
| A question's key cannot be renamed (§7)                              | True for ordinary questions. `rename_derived_field` re-keys a _computed_ question, so an address question must not be a computed one (Q14).                                                                                                 |
| `can_manage_assembly` covers upload and review (§4, §8)              | **Out of date.** Permissions are now `ProjectPermission` members asked through `require_project_permission_for`, with a `WITHHELD_WHILE_ARCHIVED` set. See Q8.                                                                              |
| `RespondentComment.from_dict` raises on an unknown action (§5)       | Confirmed (`RespondentAction(data.get("action", …))`). The flag-off-for-one-release rule stands.                                                                                                                                            |
| The four write paths call `apply_derivations` (§2)                   | Confirmed: `create_respondent`, `import_respondents_from_rows`, `update_respondent`, and `registration_submission_service` (line 235).                                                                                                      |
| `clean_table` cannot be used for the invite file (§4)                | Confirmed. `rows_from_csv` can.                                                                                                                                                                                                             |
| Selection settings are recorded in `settings_used` (§6)              | Confirmed, written in `start_db_select_task` and `start_db_replace_task`. The pool itself is read later, in the Celery worker, through `OpenDLPDataAdapter` — which matters for "off for one selection" (Q18).                              |
| Cloning copies settings (§11)                                        | `_clone_settings` copies `selection_settings` and `csv`; `_clone_respondents` builds new `Respondent`s field by field, so new columns are not copied unless we add them. We now do add them (Q20).                                         |

---

## 2. Domain: the matcher

`src/opendlp/domain/address_matching.py`. Pure functions and frozen dataclasses.

### Types

```python
@dataclass(frozen=True)
class EnteredAddress:
    postcode: str            # as typed
    lines: tuple[str, ...]   # the address-line answers, in the settings' order

@dataclass(frozen=True)
class ListedAddress:          # one invited address, as the matcher needs it
    invited_address_id: uuid.UUID
    postcode: str
    lines: tuple[str, ...]

@dataclass(frozen=True)
class ParsedAddress:
    numbers: tuple[str, ...]  # tokens containing a digit, in the order they appear: ("2", "12")
    words: tuple[str, ...]    # the rest, normalised, abbreviations expanded

@dataclass(frozen=True)
class Candidate:
    invited_address_id: uuid.UUID
    postcode: str
    lines: tuple[str, ...]
    word_score: int           # 0-100
    numbers_match: bool
    same_postcode: bool

@dataclass(frozen=True)
class MatchResult:
    calc: AddressCheckCalc             # OK or CHECK - never BAD
    reason: AddressCheckReason         # NONE when OK
    matched_id: uuid.UUID | None       # set only when OK
    candidates: tuple[Candidate, ...]  # same-postcode candidates, best first

@dataclass(frozen=True)
class MatchRules:
    word_threshold: int = 80           # numbers agree: how alike must the words be
    no_number_threshold: int = 95      # named houses: stricter (§3 spike)
    abbreviations: Mapping[str, str] = DEFAULT_ABBREVIATIONS
    low_weight_words: frozenset[str] = DEFAULT_LOW_WEIGHT_WORDS  # street types, compass words
```

`MatchRules` exists so the measuring script (§10 of this plan) can try different thresholds without a code change, and so the tests can pin the defaults. The numbers above are the spike's guesses, to be replaced by measurement.

### Functions

| Function                                                              | What it does                                                                                                                                             |
| --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `postcode_key(postcode) -> str`                                       | The narrowing key. Today: `normalise_lookup_key` (upper-case, no whitespace). The one function to change when a country is added (§3).                    |
| `parse_address(lines, rules) -> ParsedAddress`                        | Normalise, glue a lone letter to the number before it, split into number and word tokens, expand abbreviations.                                           |
| `check_address(entered, candidates, rules) -> MatchResult`            | The verdict. `candidates` are the invited addresses with the respondent's `postcode_key`; none at all means the postcode is not on the list. Used by every write path and the recheck. |
| `suggest_addresses(entered, addresses, rules, limit) -> list[Candidate]`     | Ranked suggestions from any set of addresses — the whole list, for the review screen. Never produces a verdict.                                    |

The matcher takes plain data (`ListedAddress`) and returns ids. It never sees a `Respondent` or a repository.

### The reasons

`AddressCheckReason`, with a translated labels dict in `value_objects.py`:

| Value                  | Meaning                                                                    |
| ---------------------- | -------------------------------------------------------------------------- |
| `NONE`                 | The verdict is `OK`                                                        |
| `NO_ADDRESS`           | Nothing typed in the address lines (a postcode alone counts as nothing)    |
| `POSTCODE_NOT_ON_LIST` | No invited address has this postcode key                                   |
| `NO_NUMBER_MATCH`      | Postcode on the list; no candidate shares the numbers                      |
| `FLAT_DIFFERS`         | A candidate shares the street number, the flat token differs (§3 Scottish) |
| `PART_MISSING`         | The numbers typed are some, not all, of one candidate's (Q3)               |
| `WORDS_DIFFER`         | Numbers match; the words are not alike enough                              |
| `SEVERAL_MATCH`        | More than one candidate fits                                               |

### Q1. Module and table names

**Decided:** `domain/address_matching.py` (matcher), `domain/address_check.py` (value objects), tables `invited_addresses` and `address_check_settings`, repository `uow.invited_addresses`, settings reached through `assembly.address_check`. Three service modules from the start: `invited_address_service.py` (list upload/download/delete), `address_check_service.py` (settings, apply, recheck, gate helpers), `address_review_service.py` (decisions, queue). The three have different callers and different permissions, and `respondent_service` needs to import only the middle one.

### Q2. The starting rule for "the numbers are the same"

§3 leaves this open ("set or sequence?") for measurement. The code needs a starting rule before any measurement happens. The options, strictest first:

- **A. Same tokens in the same order, nothing split.** `("2", "12")` equals `("2", "12")` only. "Flat 2, 12 Elm Road" against "12 Elm Road, Flat 2" is `CHECK`; "Unit 5 12 Sample St" against "5/12 Sample St" is `CHECK`. No false `OK` I can construct.
- **B. Same tokens in any order, nothing split.** Fixes the reordered-lines case. But "Flat 12, 2 Elm Road" then equals "Flat 2, 12 Elm Road" — a false `OK` if only one of them was invited.
- **C. Split `5/12` into 5 and 12, any order.** Fixes Australian units. Makes a Scottish `2/1` equal `1/2`: a false `OK`.

**Decided: A**, on the "say `OK` only when sure" principle (§3, failing open): an automatic `OK` is the one verdict nobody looks at, so the first version makes the strict choice and lets the measurement show what loosening is worth. Where A says `CHECK` but B or C would have said `OK`, the reason is `FLAT_DIFFERS` and the candidate is at the top of the list, so the reviewer's cost is one click. The measuring script counts exactly these, which tells us whether to loosen.

### Q3. Two other starting rules the spike left open

**Decided:**

1. **Entered numbers are a subset of one candidate's** ("Flat 2 Oak Mansions" against "FLAT 2 OAK MANSIONS 12 ELM ROAD"): `CHECK`, with its own reason `PART_MISSING`, counted by the measuring script.
2. **No numbers on either side** (named houses): `OK` only at the stricter `no_number_threshold`, and only when exactly one candidate at the postcode clears it.

### As built (step 1)

**Rules in use:** measuring against the UK address file and one reviewed project led to different rules from the ones described in this section. See [The address check](../../address-check.md#the-matcher).

Details settled while writing it, each pinned by a test in `tests/unit/domain/test_address_matching.py`:

- **Tokens.** Text is NFKC-normalised (so full-width digits read as digits) and upper-cased; apostrophes are dropped; everything but letters, digits, `/` and `-` separates tokens. A token with a digit is a number token and keeps its `/` and `-` (`2/1`, `12-14`, `U5/12`); a word is split on them (`Stoke-on-Trent`).
- **Low-weight words** (street types, compass words, `FLAT`, `UNIT`, `THE`) are left out of the word score unless they are all there is — so "5 The Avenue" is still told from "5 The Crescent".
- **Words run together.** Each typed word is also scored against each pair of neighbouring listed words joined, so "Meadowview" finds "MEADOW VIEW". Not the other way round: "Meadow View" typed against "MEADOWVIEW" is `CHECK`.
- **Extra words are not waved through.** "12 High Street, Anytown" against a listed "12 HIGH STREET" with no town is `CHECK` (`WORDS_DIFFER`): the score asks whether what was typed is found in the invited address. One for the measuring script to count.
- **`FLAT_DIFFERS` is chosen by shared pieces of the numbers**: `50/3` gives 50 and 3, `42B` gives 42B and 42. So "42" against "42B", and "1F2, 50" against "50/3", both get that reason. The pieces only choose the reason and the ranking; they never produce an `OK`.
- **A named house typed against a numbered address** is `PART_MISSING` when its words are found there, `WORDS_DIFFER` otherwise.
- **Bounded cost.** An address is cut at 500 characters and 60 tokens before scoring.
- **Suggestions** from 30,000 made-up addresses take about a quarter of a second, with or without numbers typed. Without numbers, only addresses where some word starts with the same three letters are scored.

### Words: "found in", not "alike"

§7: the two sides rarely have the same number of lines, so the word score asks how much of what the respondent typed is found in the invited address, not how alike the two strings are. In practice: score the entered word tokens against the candidate's word tokens (best match per entered token, `difflib.SequenceMatcher`), ignoring `low_weight_words` on both sides, averaged over the entered tokens. A respondent who leaves out the county loses nothing; one who types a different street scores low. No new library (§3).

One consequence to accept: a respondent who types _only_ "12" and a postcode has no words to score. I would treat that as "numbers match, no words": `OK` only if exactly one candidate at the postcode has those numbers. That is what the UK spreadsheet formula does today for every address.

---

## 3. Domain: the stored result

### On `Respondent`

Four new constructor arguments and attributes:

| Attribute                  | Type                 | Values                              |
| -------------------------- | -------------------- | ----------------------------------- |
| `address_check_calc`       | `AddressCheckCalc`   | `""` (not checked), `OK`, `CHECK`   |
| `address_check_reason`     | `AddressCheckReason` | as above; `NONE` unless `CHECK`     |
| `address_check_decision`   | `AddressCheckDecision` | `""` (no decision), `OK`, `BAD`   |
| `address_check_matched_id` | `uuid.UUID \| None`  | an invited-address id               |

Stored as short strings through `EnumAsString`, each enum having an empty-string member, as `DataSource` does on `assemblies` — not `NULL`, following the project's "prefer the empty string" rule. `NOT NULL` with `server_default=""`, which is a backwards-compatible addition.

New methods on `Respondent`:

| Method                                                           | Does                                                                                                                                             |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `address_check` (property) → `AddressCheckState`                 | The effective value: the decision if there is one, otherwise the calculated value. `NOT_CHECKED`, `OK`, `CHECK` or `BAD`.                         |
| `record_address_check(result: MatchResult) -> bool`              | The matcher's write. Sets `calc`, `reason`; sets `matched_id` only when there is **no decision** (a reviewer's pick is not overwritten). No comment. Returns whether anything changed. |
| `decide_address_check(decision, author_id, matched_id, note="")` | The reviewer's write. Sets `decision` and (for `OK`) `matched_id`; appends an `ADDRESS_CHECK` comment "Address check: CHECK → OK. <note>". The note is optional (Q17). |
| `clear_address_check_decision(author_id, note)`                  | Empties `decision`; `matched_id` falls back to nothing until the matcher next runs; appends a comment.                                            |
| `clear_address_check()`                                          | Empties all four. Used by erasure. No comment.                                                                                                    |
| `is_available_for_selection(address_check: bool)`                | Gains the gate (§7 of this plan).                                                                                                                 |

`delete_personal_data` calls `clear_address_check()`. `create_detached_copy` carries the four fields. `_RESERVED_FIELD_NAMES` gains the four names plus `address_check` (see Q21 — this has a pre-deploy check attached).

`RespondentAction.ADDRESS_CHECK` is added, with its label. The comment text is stored in English like the existing "Status: OLD → NEW." comments, and never contains an address (§5).

### As built (step 4)

- The enums, their label dicts, `InvitedAddress` and `AddressCheckSettings` are all in `domain/address_check.py`, the labels beside the enums they name (not in `value_objects.py`). `AddressCheckState.is_waiting` is the one statement of "waiting": `CHECK` or not checked.
- One method does both of the matcher's writes: `record_address_check(result, clear_decision_by=None, clear_reason="")`. Without `clear_decision_by` a decision and the address picked for it are left alone. With it, an existing decision is cleared, the matcher's address taken, and a comment written in that user's name — which is what an address edit (step 6) and the recheck's `BAD` → `OK` (Q11) both need.
- `decide_address_check` with `BAD` always empties the matched id.
- `AddressCheckSettings.entered_values(attributes)` returns the postcode and lines as text; the service builds the matcher's `EnteredAddress` from it, so the settings do not import the matcher.
- `RespondentAction.ADDRESS_CHECK` has no label of its own: no action has one today. That is for the UI plan.
- Repository methods as listed in §4, except `has_postcode_key` (no rows back from `get_by_postcode_keys` is the answer) and `get` (inherited). `count_by_address_check` takes an optional `status`; the gate's counts pass `POOL`.
- Migration `5684a1654418`. The foreign key is named `respondents_address_check_matched_id_fkey`.

### Q4. Store the reason?

§5 says the reason and the candidates are not stored, because they would have to be kept in step with the invite list. I agree about the candidates. I would store the **reason**:

- It is produced by the same call that produces `calc`, from the same inputs, and is rewritten whenever `calc` is. It cannot be staler than `calc` is.
- Without it, ordering or filtering the review queue by reason (§3: "they also sort the queue"; §8: "filter by reason, select, reject") means running the matcher over the whole queue each time the page opens.
- "How many of the queue are Scottish-flat cases?" becomes a `GROUP BY` (§3).

**Decided:** store it — one more short string column.

### `InvitedAddress` and `AddressCheckSettings`

```python
@dataclass
class InvitedAddress:
    assembly_id: uuid.UUID
    postcode: str                 # as supplied, trimmed
    lines: list[str]              # as supplied, in order, empties dropped
    postcode_key: str = ""        # set in __post_init__ from postcode
    id: uuid.UUID | None = None
    created_at: datetime | None = None

@dataclass
class AddressCheckSettings:
    assembly_id: uuid.UUID
    enabled: bool = False
    postcode_field_key: str = ""
    address_line_field_keys: list[str] = field(default_factory=list)
    address_check_settings_id: uuid.UUID | None = None
    created_at / updated_at

    def is_configured(self) -> bool      # a postcode question and at least one line
    def field_keys(self) -> list[str]    # postcode + lines, for "is this question used?"
    def entered_address(self, respondent) -> EnteredAddress
```

---

## 4. Data

### One migration, all additive

1. **New table `invited_addresses`**: `id`, `assembly_id` (FK, `ON DELETE CASCADE`), `postcode_key` `String(32)`, `postcode` `String(32)`, `lines` `JSON`, `created_at`. Index on `(assembly_id, postcode_key)`.
2. **New table `address_check_settings`**: `address_check_settings_id`, `assembly_id` (FK, `CASCADE`, unique), `enabled` `Boolean` `server_default false`, `postcode_field_key` `String(255)`, `address_line_field_keys` `JSON`, `created_at`, `updated_at`.
3. **Four columns on `respondents`**: the three strings `NOT NULL server_default ''`; `address_check_matched_id` nullable UUID, FK to `invited_addresses.id` `ON DELETE SET NULL`, indexed.

All backwards compatible: the previous release never reads the new tables or columns, and its inserts get the server defaults. **No `update-with-downtime` needed.** The index on `address_check_matched_id` is there for two reasons: the `SET NULL` when addresses are deleted would otherwise scan `respondents` per deleted row, and "who else matched this address" (§5) reads it.

Test cleanup: `invited_addresses` and `address_check_settings` are added to `_delete_all_test_data()` and `delete_all_except_standard_users()`. Their order relative to `respondents` does not matter (the foreign key from `respondents` is `SET NULL`), but both must be deleted before `assemblies`.

### Repositories

**`InvitedAddressRepository`** (`uow.invited_addresses`), built around bulk operations like `RespondentFieldMappingEntryRepository`:

| Method                                                    | For                                                                    |
| --------------------------------------------------------- | ---------------------------------------------------------------------- |
| `bulk_add(items)`                                         | Upload                                                                 |
| `delete_many(ids)` / `delete_all_for_assembly(id) -> int` | Replace (Q5), delete the list                                          |
| `count_for_assembly(id) -> int`                           | Settings section, the "can it be switched on?" rule                    |
| `get_by_postcode_keys(assembly_id, keys) -> list`         | The verdict: one query for one respondent or for a whole batch         |
| `has_postcode_key(assembly_id, key) -> bool`              | Folded into the above in practice: no rows back means not on the list  |
| `list_for_assembly(assembly_id) -> list`                  | Download, the plain-text view, the whole-list suggestions (Q6), replace-as-diff |
| `get(id)`                                                 | Validating a reviewer's pick; showing what was matched                 |

**`RespondentRepository`** gains:

| Method                                                                 | For                                                         |
| ---------------------------------------------------------------------- | ----------------------------------------------------------- |
| `count_by_address_check(assembly_id) -> dict[AddressCheckState, int]`  | The button's count, the Selection tab warning, `settings_used` |
| `get_waiting_for_address_check(assembly_id) -> list[Respondent]`       | The review queue (POOL and test submissions; not DELETED), ordered by reason then `created_at` |
| `get_by_matched_address(assembly_id, invited_address_id) -> list`      | "Another respondent matched this address"                   |
| `address_check` filter on `get_by_assembly_id_paginated`               | The respondents-list filter (§8)                            |
| the gate on the availability queries                                   | §7 of this plan                                             |

The effective value in SQL is one expression, defined once in `sql_repository.py` and used by all of the above:

```python
_effective_address_check = case(
    (orm.respondents.c.address_check_decision != "", orm.respondents.c.address_check_decision),
    else_=orm.respondents.c.address_check_calc,
)
```

Each new method gets a fake in `tests/fakes/repositories/` and a contract test that runs against both.

### Q5. Replacing the list: wipe and reload, or apply the difference?

§4 decided "replace the whole list". How it is done matters because of `address_check_matched_id`:

- **A. Delete every row, insert the new file.** Every invited address gets a new id. Every respondent's `matched_id` is set to `NULL` by the foreign key. The recheck that follows restores it where the matcher says `OK` — but a reviewer's "OK — it is this one" loses its address for good. The decision survives; which address it pointed at does not. After a second mailing, "two people at one address" and "how many invited households responded" (§5) silently stop counting everyone who was reviewed by hand.
- **B. Apply the difference.** Compare old and new on `(postcode_key, normalised lines)`. Rows in both are left alone and keep their ids; rows only in the old list are deleted; rows only in the new file are inserted. From the user's side it is still "upload the whole combined list" — the format, the screen and the report are the same. The report can also say "1,204 added, 3 removed, 28,950 unchanged", which is a useful check that the right file was uploaded.

B costs one pass over the existing rows in memory (tens of thousands of short rows) and a set comparison. Duplicated rows within a file collapse to one either way.

**Decided: B.**

### Q6. Finding suggestions across the whole list: in memory, or a stored number key?

The review screen's suggestions for a mistyped postcode (§3) search every invited address in the project. Two ways:

- **A. Load the list and filter in Python.** `list_for_assembly`, parse each address, keep those with the same numbers, score the survivors. The spike put one respondent against 30,000 addresses at under a third of a second (§4). It happens once per review page, only when the same-postcode candidates do not already include a good match.
- **B. Store a `number_key` column** (the number tokens joined, e.g. `"2|12"`), indexed with `assembly_id`. The whole-list search becomes one indexed query returning a handful of rows. But the normalisation rules are then baked into stored data: changing how numbers are read (Q2 — the very thing we expect to tune) means re-keying every invited address.

**Decided: A for now**, timed on a 30,000-row list as part of the work. If a review page takes more than about half a second, B is an additive column and a re-key function, and nothing else changes: the matcher's interface is the same.

### Q7. Where the project's settings live

- **A. A one-to-one table, `address_check_settings`**, mapped onto `Assembly.address_check` as `selection_settings` and `csv` are. Follows the existing pattern; cloning copies it in `_clone_settings`; absent row means "never set up".
- **B. Columns on `assemblies`.** Three more columns on a table that already has a few of these (`allow_multiple_registration_pages`). Less code, but the address-line list is JSON and the table is getting wide.
- **C. The existing `assemblies.config` JSON column.** No migration. Nothing else uses it (the module design doc proposes dropping it), and it would be untyped.

**Decided: A.**

---

## 5. Permissions

### Q8. Which permissions?

The research's `can_manage_assembly` no longer exists as the way to ask. An assembly manager holds every `ProjectPermission` automatically, so any new member satisfies "assembly managers only, for now" (§8) with no change to the role tables. What needs deciding is how many members, and which are withheld while a project is archived.

What the actions are, and what I think should happen to each while archived (by analogy with the existing set: looking and exporting stay, erasing personal data stays, changing the project does not):

| Action                                             | While archived                                                                                  |
| -------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Choose the questions, upload a list, switch on/off | Withheld — it changes the project                                                               |
| Review: set or change a decision                   | Withheld — it changes who can be selected, and selection is withheld                            |
| Download the list; read the plain-text view        | Stays — every export stays                                                                      |
| Delete the invited addresses                       | Stays — it removes personal data, like erasing a respondent; and an archived project is exactly when someone tidies up |

Options:

- **A. Four permissions**, one per row: `MANAGE_ADDRESS_CHECK`, `REVIEW_ADDRESS_CHECK`, `EXPORT_INVITED_ADDRESSES`, `DELETE_INVITED_ADDRESSES`. The first two join `WITHHELD_WHILE_ARCHIVED`. Follows the stated rule ("an action that stays allowed has a permission of its own").
- **B. Two**: `MANAGE_ADDRESS_CHECK` (settings, upload, download, delete) and `REVIEW_ADDRESS_CHECK`. Both withheld while archived — so the list of an archived project can be neither downloaded nor deleted without unarchiving first.
- **C. Reuse existing ones**: `EDIT_PROJECT_DETAILS` for set-up, `EXPORT_RESPONDENTS` for download, `DELETE_RESPONDENTS` for deleting the list, `EDIT_RESPONDENTS` for review. No new members — but a confirmation caller holds `EDIT_RESPONDENTS`, so review would not be managers-only.

**Decided: A.** It is four lines in an enum and two in a set, it matches how archiving already treats respondents, and `REVIEW_ADDRESS_CHECK` being its own member is what §8 asked for if confirmation callers are ever added.

### Q9. A confirmation caller's edit can undo a review

Confirmation callers hold `EDIT_RESPONDENTS`. Under the agreed rule (§5: an address edit clears the decision), a caller who corrects a typo in someone's address on the phone clears a reviewer's `OK`; if the matcher then says `CHECK`, that respondent is back in the queue and out of the pool until a manager looks again. The caller cannot re-decide (Q8).

By then the respondent is normally `SELECTED` or `CONFIRMED`, so the gate no longer applies to them — it only bites if they are later reset to the pool. I think this is acceptable and correct as the rule stands; the `ADDRESS_CHECK` comment records that the edit cleared the decision.

Options: **A.** accept it; **B.** an address edit clears the decision only for respondents in `POOL` or `TEST_SUBMISSION`.

**Decided: A** — one rule, no exceptions by status.

---

## 6. Service layer

Every function takes `uow` first and assumes the context is open. None opens or commits one.

### 6.1 The invited-address list

| Function                                                                    | Permission                 | Does                                                                                                                  |
| --------------------------------------------------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `parse_invited_addresses(csv_content) -> ParsedInviteFile`                  | none — pure                | Rows, and what had to be flagged. Raises `TabularDataError` on an unreadable or empty file.                              |
| `preview_invited_addresses(uow, user_id, assembly_id, csv_content)`         | `MANAGE_ADDRESS_CHECK`     | The parse, plus the first few rows as they will be stored and the added / removed / unchanged counts (Q5). Stores nothing. |
| `replace_invited_addresses(uow, user_id, assembly_id, csv_content)`         | `MANAGE_ADDRESS_CHECK`     | Parses again, applies the difference (Q5), rechecks the pool if the check is on. Returns `InviteUploadReport` + `RecheckReport`. |
| `invited_addresses_table(uow, user_id, assembly_id) -> list[list[str]]`     | `EXPORT_INVITED_ADDRESSES` | The list in the upload format, sorted by postcode key then lines. Built in memory; the route streams it. Also feeds the plain-text view. |
| `delete_invited_addresses(uow, user_id, assembly_id) -> int`                | `DELETE_INVITED_ADDRESSES` | Deletes the rows, switches the check off (§7), leaves `calc` and decisions as they are.                                |

**Parsing rules** (§4), in `parse_invited_addresses`:

1. `rows_from_csv`; trim every cell; drop wholly blank rows.
2. First cell is the postcode; the remaining non-empty cells are the lines, in order.
3. Drop a last line whose `postcode_key` equals the row's (the repeated postcode in today's files).
4. If the first row's first cell, normalised, is a known heading (`postcode`, `postcodes`, `post code`, `zip`, `zip code`, `zip_royal_mail` …), skip that row and say so in the report and the preview ("The first row looked like a heading and was left out"). Only the first row is tested. A header row would otherwise become one bogus invited address.
5. A row with a postcode and no lines: skipped and counted.
6. A row with lines and no postcode: see Q10.
7. Identical rows (same key, same normalised lines): stored once, and counted.
8. A cap on rows — proposed 200,000, well clear of "low tens of thousands".
9. A cap on a cell's length (255) and on the number of lines (12); a row over either is refused with its row number.

Rule 4 was "refuse the file" in the first draft; skipping is kinder and loses nothing, because no real postcode normalises to one of those words, and the preview shows the skipped row before anything is stored.

`InviteUploadReport`: rows stored, added / removed / unchanged, whether a heading row was skipped, duplicates dropped, rows skipped with no lines, rows with no postcode, distinct postcodes. Counts and row numbers only — nothing from it may be logged with an address in it (§11).

**Between preview and confirm**, the file has to be held somewhere that is not the database or the disk. `csv_upload_stash` does this in Redis for the respondent import (30-minute TTL). It is written for that one use (`StashedUpload` carries `id_column` and `replace_existing`); the address upload needs the same thing with a different key prefix and payload. That is entrypoint-side plumbing, but it constrains the services: `preview_…` and `replace_…` both take the CSV text, and the second parses it again instead of trusting anything from the first.

### Q10. An invite row with no postcode

§3 keeps a "whole-list path … for a list that genuinely has no postcode". The agreed format (§4) always has a postcode in the first column, and we write the files ourselves.

- **A. Store them, never auto-match them.** Rows with an empty postcode get `postcode_key = ""`. They can turn up as _suggestions_ in the review (the whole-list search includes them) but `check_address` is never given them as candidates, so they can never produce an automatic `OK`. The upload report counts them, so a file with the postcode in the wrong column is obvious.
- **B. Refuse the file** if any row has no postcode.
- **C. Match them properly**: a respondent with no postcode, or a list with none at all, is matched on numbers and words across the whole list.

**Decided: A.** It is the fail-safe reading, costs nothing, and C can be added later without a data change if a list without postcodes ever turns up (see "What this is not" under Q14).

### 6.2 Settings and the switch

| Function                                                                                        | Does                                                                                                         |
| ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `get_address_check_overview(uow, user_id, assembly_id) -> AddressCheckOverview`                 | `VIEW_PROJECT`. Enabled?, configured?, address count, the questions, the counts by state. For the Project Details section and the settings page. |
| `set_address_check_questions(uow, user_id, assembly_id, postcode_field_key, address_line_field_keys)` | `MANAGE_ADDRESS_CHECK`. Validates (Q14), saves, rechecks the pool if the check is on, keeping decisions (Q12). Returns `RecheckReport \| None`. |
| `enable_address_check(uow, user_id, assembly_id) -> RecheckReport`                              | `MANAGE_ADDRESS_CHECK`. Refuses unless configured and the list is not empty. Switches on, rechecks the whole pool. |
| `disable_address_check(uow, user_id, assembly_id)`                                              | `MANAGE_ADDRESS_CHECK`. Switches off. Touches nothing else.                                                  |
| `address_check_is_on(uow, assembly_id) -> bool`                                                 | No permission check; for the gate's callers and the write paths.                                             |
| `questions_used_by_address_check(uow, assembly_id) -> list[str]`                                | For the delete guard (Q14).                                                                                  |

All of this is on database projects only. For a project whose respondents are in Google Sheets, `enable_address_check` refuses (§2).

### Q11. When the list changes under a decision

A list replace can contradict a decision already made. Two cases:

1. **A decision of `OK` pointing at an address that is no longer on the list.** The foreign key empties `matched_id`. The decision stays `OK` — it never required a match (§8). I think that is right and needs no question.
2. **A decision of `BAD`, and the matcher now says `OK`** — the address is on the new list. How this happens: the wrong file was uploaded first and corrected later; or a second mailing went to the address of someone who had registered through a shared link.

For (2):

- **A. Leave the decision.** `BAD` stands, the person stays out. The recheck report says "3 respondents marked BAD now match an invited address" and the review screen can list them, but nothing changes until a reviewer acts.
- **B. Clear it.** The decision was a judgement against the old list, in the same way that a decision is about the old address when the address is edited (§5). The respondent becomes `OK`; a comment by the uploader records "Address check: BAD → OK (now on the invited list)"; the report counts them.

**Decided: B** — it has never been seen to happen, and if it did, nobody would want to go back through every `BAD` by hand.

The exact rule, narrower than "decision is `BAD` and the matcher says `OK`", and confirmed:

> During a whole-pool recheck, a decision of `BAD` is cleared when the matcher's verdict for that respondent **changes** to `OK` in that recheck (it was `CHECK` or not checked before).

Why "changes": a reviewer can mark `BAD` someone whose address matches perfectly — the batch from a leaked link who typed real invited addresses. Their calculated value was `OK` before and is `OK` after, so the recheck leaves the decision alone. Without the word "changes", every recheck would quietly put those people back in the pool.

What follows:

- `recheck_pool` takes the id of the user who caused it, and writes the comment in their name: "Address check: BAD → OK. Decision cleared: the address now matches the invited list."
- `RecheckReport` counts the decisions cleared, so the upload screen can say "3 respondents marked BAD now match an invited address and are OK."
- The rule lives in the recheck, so it applies to all three things that recheck — a new list, switching on, and a change of questions. The first is the case you answered. Switching on needs it too, because a list can be replaced while the check is off (Q13: off is inert) and the recheck on switching on is the first time the new list is read. The third is a small exception to Q12's "keep every decision", noted there.
- A decision of `OK` is never cleared by a recheck, whatever the matcher now says.

### Q12. Changing the address questions while the check is on

`set_address_check_questions` on a live check re-reads everyone's address through different questions. The respondent typed nothing new.

- **A. Allow it; recheck; keep every decision.** The decisions were about the person's address, which has not changed — only which answers we read it from.
- **B. Allow it; recheck; clear every decision.**
- **C. Refuse while the check is on** — switch off, change, switch on (which rechecks). Decisions kept.

**Decided: A.** C adds a step for no gain, and B throws away review work because of a settings correction.

One exception, from Q11: a `BAD` whose calculated value changes to `OK` in this recheck is cleared, as in any recheck. The case is a project whose questions were set up wrongly, so that everyone came out `CHECK` and some were marked `BAD` on that basis. Confirmed.

### Q13. Does anything get calculated while the check is off?

§7: the list can be uploaded and the questions chosen before the check "starts counting"; switching on rechecks; switching off keeps everything and only stops the gate.

- **A. Off is inert.** The write paths skip the matcher; `calc` values from an earlier "on" period go stale and the screens do not show them; switching on rechecks everyone. One rule: the columns mean something only while the check is on.
- **B. Calculate whenever the check is configured** (questions chosen, list uploaded), and let the switch control only the gate. A manager could then see the size of the queue, and even work through it, before the check starts excluding anyone.

B is attractive for the first day of a project: with A, switching on immediately takes about one respondent in five (§2) out of the pool until they are reviewed. But review is expected to be finished before a real selection either way, and under B "off" has two meanings depending on whether a list is loaded.

**Decided: A.**

### Q14. What may be an address question, and guarding it

**Decided.** Validation in `set_address_check_questions`:

- every key names an existing question of the project
- none is a computed (`is_derived`) question — their keys can be renamed, and their values are ours, not the respondent's
- none is a yes/no question (`FieldType.BOOL`, `BOOL_OR_NONE`) — there is nothing in one to match against an address
- the postcode question is not also a line; no line is listed twice
- at least one line
- any other field type is allowed (a suburb may be a choice question, a house number an integer); the value is read as text

There is **no rule about fixed fields**: they are being rethought, and this should not depend on how. As it happens the yes/no rule already excludes four of today's five (`consent`, `stay_on_db`, `eligible`, `can_attend`). The fifth, `email`, could be chosen; the value is read with `Respondent.get_attribute`, which today finds nothing for it, so every respondent would come out `NO_ADDRESS` — wrong, obvious at once, and harmless. I would leave that rather than write a rule that has to be unpicked.

And one guard elsewhere: `delete_field` refuses to delete a question the address check uses — "'%(key)s' cannot be deleted — it is used by the address check" — next to the existing guard for computed-question sources. It calls `questions_used_by_address_check`; to keep `respondent_field_schema_service` from importing the whole address-check service, that reader lives beside `AddressCheckSettings` access (it needs only `uow.assemblies`).

Retyping an address question (text to choice, say) is allowed: the matcher reads text either way.

#### A generic "this question is used elsewhere", and the same-address columns

You asked whether there should be a general way to register that a question is used elsewhere, and whether the same-address columns in the selection settings should have a delete guard too.

What uses a question's key today, and what happens on delete:

| Used by                                              | On delete today                                                        |
| ---------------------------------------------------- | ---------------------------------------------------------------------- |
| A computed question's sources                        | Refused (`derivations_depending_on`)                                   |
| The same-address columns (`check_same_address_cols`) | Allowed. `SelectionSettings` has a "which of these columns are missing" check, so it surfaces later, at selection |
| The columns to keep (`columns_to_keep`)              | Allowed, same                                                          |
| The address check (this plan)                        | Refused                                                                |

So with this plan there are four users of a question's key and two guards written two different ways — past your threshold of three. I agree an abstraction is now justified, and I agree with not designing it inside this work. **For this plan:** the address-check guard is written as a second `if` in `delete_field`, beside the first, and nothing else changes. **Separately:** [future_work/what_uses_a_question.md](../future_work/what_uses_a_question.md) describes "one way to ask what uses a question", covering all four rows (and targets), written to be pasted into an issue. It is also where "should deleting a same-address column be refused?" gets answered. My view there: yes — a selection that silently stops checking households is a worse failure than a refused delete — but it changes the behaviour of an existing feature, so it does not belong here.

#### What this is not

You asked whether this should work without postcodes (a very local assembly), or be broadened into "match any answer against a list held in the database" (phone numbers from random dialling, email addresses). **Decided: no, on YAGNI — your lean, and mine.** The reasons are worth a line each, because they are why the narrow design is not a trap:

- **A phone or email check is a different, far simpler feature**: exact match after normalising, no reasons, no candidates, probably no review queue. Building the address check as a general list-matcher would mean carrying the address machinery's weight for cases that need none of it, or a matcher interface vague enough to fit both. If someone asks, it is a small feature of its own, and it can reuse the upload, the gate and the review columns.
- **No postcodes** is closer, and the door is left open without paying for it now: rows with no postcode are already stored (Q10), the whole-list search already exists for suggestions (Q6), and `postcode_key` is one function. What is _not_ built is an automatic `OK` from a whole-list match, because without a postcode to narrow by, "exactly one address fits" is a much weaker claim across 30,000 addresses than across thirty. That would want measuring before anyone trusted it.
- So in the first round **a postcode question is required** (`is_configured`), and a project without one cannot switch the check on.

### 6.3 Applying the check to a respondent

```python
@dataclass(frozen=True)
class AddressCheckContext:
    settings: AddressCheckSettings
    candidates_for: Callable[[str], list[InvitedAddress]]   # by postcode key
    rules: MatchRules

def load_address_check_context(uow, assembly_id) -> AddressCheckContext | None:
    """None when the project's check is off. Each lookup is one indexed query."""

def load_address_check_context_for_batch(uow, assembly_id, postcodes) -> AddressCheckContext | None:
    """One query for all the batch's distinct postcode keys, closed over a dict."""

def apply_address_check(respondent, context, *, address_changed: bool, author_id) -> bool:
    """Run the matcher and write the result on the respondent. Pure in-memory."""
```

This mirrors `load_mapping_lookups` / `load_mapping_lookups_for_batch` / `apply_derivations`. The four write paths gain a few lines each, directly after their `apply_derivations` call (Q15):

| Write path                          | Context                     | `address_changed`                                               |
| ----------------------------------- | --------------------------- | --------------------------------------------------------------- |
| `create_respondent`                 | single                      | n/a — new                                                       |
| `import_respondents_from_rows`      | batch, loaded once outside the row loop | n/a — new                                           |
| `registration_submission_service`   | single                      | n/a — new                                                       |
| `update_respondent`                 | single                      | compares the address answers before and after `apply_edit`      |

On an edit:

- address answers unchanged → nothing happens (no matcher run, decision untouched)
- address answers changed → the matcher runs; an existing decision is cleared, with an `ADDRESS_CHECK` comment by the editor ("Address check: OK → CHECK. Decision cleared: the address was edited"). The "unless the same action sets one" half of the rule (§5) has no caller in the first round — "Use this address" is second-round — but `apply_address_check` takes the flag so that function can be added without changing this one.

A calculated value changing produces **no comment** — like a recomputed derivation, it is not a user's act. Only a decision being set, changed or cleared writes one.

The matcher is total: any input gives a result (`NO_ADDRESS` at worst). So the write paths do not wrap it in a `try` — a registration must not fail because of the check, and the way to guarantee that is a matcher that cannot raise, tested with hostile input (empty strings, only punctuation, 10,000 characters, non-Latin scripts), not a blanket `except`.

`RespondentsChanged` is already recorded by all four paths.

### Q15. One call or two on each write path?

Each write path would now have to remember two calls: `apply_derivations` and `apply_address_check`. A future fifth path that forgets the second leaves respondents unchecked.

- **A. Two calls**, and a bullet in `AGENTS.md` beside the events rule. A forgotten call is not silent: with the check on, a `NOT_CHECKED` respondent is excluded and counted as waiting (§7 of this plan), so it shows up in the queue.
- **B. One wrapper**, `apply_computed_values(uow, respondent, …)`, that does both, and the four paths call only that. One thing to remember; but it means touching the derivation call sites, whose arguments differ between the paths (`keep_supplied_on_fallback`, batch lookups).
- **C. An event and a handler**, listed in `service_layer/handlers.py`.

**Decided: A.**

Why not C, since it was looked at properly — kept here so it is not looked at again without new information. It would work, and it fits the handler row of the table in `docs/architecture.md`. But:

- The existing `RespondentsChanged` carries only the project id, so a handler on it would recheck the whole pool on every registration, could not know whether an edit touched the address or who made it, and would be re-triggered by `recheck_pool` itself. So C needs a new event carrying respondent ids.
- A fifth write path would have to remember to record that event, exactly as it would have to remember the call. The forgetting moves; it does not go away.
- `update_respondent` would still have to know about the address check: only it can compare the address answers before and after the edit.
- The handler would re-read respondents the caller already holds.
- `FakeUnitOfWork` runs no handlers, so the write paths' unit tests could only assert that the event was recorded.
- Derivations are computed on write by a direct `apply_derivations` call in these same four places. The address check is the same kind of thing, and would work a different way for no difference in what it is.

The existing events earn their keep because they have many recorders and a reaction none of them should know about. Here there are four recorders, all of which already call the sibling `apply_derivations`, and one reaction.

`AGENTS.md` gains the bullet in step 9: a function that creates a respondent, or changes a respondent's answers, calls `apply_address_check` after `apply_derivations`.

### 6.4 The whole-pool recheck

```python
def recheck_pool(uow, assembly_id, *, caused_by: uuid.UUID) -> RecheckReport
```

Internal; called by `enable_address_check`, `replace_invited_addresses` and `set_address_check_questions`. Modelled on `_recompute`:

1. Load every non-deleted respondent (`get_by_assembly_id`).
2. Collect their distinct postcode keys; **one** `get_by_postcode_keys` query; index the results by key in memory.
3. Run `check_address` for each and `record_address_check` the result. No comment for a calculated value changing.
4. Where a respondent has a decision of `BAD` and the calculated value has just changed to `OK`, clear the decision, with a comment in the name of `caused_by` (Q11).
5. Record `RespondentsChanged`.
6. Return `RecheckReport`: total, `OK`, `CHECK`, changed, newly `CHECK`, `BAD` decisions cleared (Q11), and how many completed selection runs the project has (as `RecomputeReport` does — a recheck after a selection deserves a warning).

Because the verdict needs only same-postcode candidates, the recheck never loads the whole list. For a UK pool of a few hundred that is a query returning a thousand or two rows. For an Australian pool it is a few tens of postcodes with a few hundred addresses each; within each postcode the candidates are bucketed by their number tokens first, so each respondent is scored against a handful. I expect this to be well under a second and would time it on a made-up 30,000-address Australian-shaped list as part of the work; it stays in the request unless that timing says otherwise. That closes the "still to check" item in §12 for the recheck; the whole-list search remains only in the review suggestions (Q6).

### Q16. Direct calls or events?

The project's convention is that a service says what happened with `uow.record(event)` and does not call the reaction itself. Here the reaction to "the invited addresses changed" is the recheck.

- **A. Direct calls.** `replace_invited_addresses` calls `recheck_pool` and returns its report, the way `create_derived_field` calls `_recompute`. The recheck is part of the same feature, in the same module, and the caller needs its numbers to show the user — which an event handler cannot return.
- **B. An event**, `InvitedAddressesChanged(assembly_id)`, with the recheck as its handler. Decoupled, but the upload screen then has to count the result separately to say what happened.

**Decided: A.** The caller needs the recheck's numbers, which is the "direct call, not an event" row of the table in `docs/architecture.md`. (If the household rule later reads matched ids — §7 of the research — that would be a real second listener, and the moment to add an event.) This is separate from Q15, which is about the single-respondent write paths.

### 6.5 Review

The shape of these will be confirmed by the UI plan; listed so the data layer supports them.

| Function                                                                                   | Permission             | Does                                                                                                   |
| ------------------------------------------------------------------------------------------ | ---------------------- | ------------------------------------------------------------------------------------------------------ |
| `address_check_counts(uow, assembly_id) -> dict[AddressCheckState, int]`                   | caller's               | For the button, the Selection tab warning, `settings_used`.                                            |
| `address_review_queue(uow, user_id, assembly_id) -> list[ReviewQueueEntry]`                | `REVIEW_ADDRESS_CHECK` | Ids, reasons and display names of those waiting, in queue order. Drives "12 of 60" and Next.           |
| `get_address_review(uow, user_id, assembly_id, respondent_id) -> AddressReview`            | `REVIEW_ADDRESS_CHECK` | The typed address, state, reason, same-postcode candidates, whole-list suggestions when those are thin, what is currently matched, and other respondents matched to the same address. |
| `decide_address_check(uow, user_id, assembly_id, respondent_id, decision, matched_id=None, note="")` | `REVIEW_ADDRESS_CHECK` | Sets the decision. Validates that `matched_id` is an invited address of this project. Records `RespondentsChanged`. |
| `clear_address_check_decision(uow, user_id, assembly_id, respondent_id, note="")`          | `REVIEW_ADDRESS_CHECK` | Undo.                                                                                                  |

"Skip" stores nothing (§8), so it has no service function: it is queue position, kept by the screen.

Refusals: a `DELETED` respondent; a project whose check is off; a `matched_id` from another project.

### Q17. Is a note required on a decision?

An ordinary edit requires a comment. A review is sixty decisions in a row (§8).

- **A. Optional always.** The comment still records who, when and the change; the note is extra.
- **B. Required for `BAD`**, optional for `OK`.
- **C. Required when changing an existing decision** (`BAD` → `OK` is where "the client agreed" belongs — §6), optional on a first decision.

**Decided: A.** Optional always. The comment records who, when and the change either way.

---

### As built (step 5)

- Two modules: `invited_address_service.py` (the list) and `address_check_service.py` (settings, switch, and applying the check). The list service imports the check service, never the other way.
- `recheck_pool`, `apply_address_check`, the two context loaders and `RecheckReport` were written in this step, because switching on and replacing the list both need the recheck. Step 6 is left with calling them from the write paths.
- `replace_invited_addresses` returns `InviteUploadResult(report, recheck)`; `recheck` is None when the check is off. `preview_invited_addresses` returns the same `InviteUploadReport` plus the first five rows.
- A file whose rows are all headings, blank or without address lines is refused as empty.
- `switch_off_address_check(uow, assembly)` asks no permission: `delete_invited_addresses` has asked `DELETE_INVITED_ADDRESSES` and must switch the check off on an archived project too. Switching off records `RespondentsChanged`, because who is available changes.
- `enable_address_check` refuses a Google Sheet project (`DataSource.GSHEET`).
- `AddressCheckError` (curated) is raised for every refusal of settings or the switch. The delete guard raises the existing `FieldDefinitionConflictError`.
- Clone: `counts["invited_addresses"]` is reported when respondents are cloned.
- The SQL `delete_many` and `delete_all_for_assembly` flush before they expire the session, so a change waiting in it is not lost.

### As built (step 6)

- The import checks its batch through `apply_address_check_to_new(uow, assembly_id, respondents)`, after the row loop and before `bulk_add`, so the invited addresses at every postcode in the file come back in one query.
- `update_respondent` takes `address_answers(respondent, context)` before and after the edit and its derivations. The answers are compared as the check reads them (trimmed), so an edit that only adds a space is not an address change.
- The flag on `apply_address_check` is `address_edited_by: uuid.UUID | None`, the editor's id, rather than a boolean plus an author.

## 7. The gate

### First, one rule in one place

A change of its own, before the gate, with no change in behaviour: the SQL condition for "available for selection" becomes one private helper in `sql_repository.py`, used by `get_by_assembly_id`, `get_by_assembly_id_paginated`, `count_available_for_selection` and `get_attribute_value_available_counts`; the fake repository's four copies call `Respondent.is_available_for_selection`. The existing contract tests are the safety net. I would make this its own commit and, if you like, its own small PR.

(One wrinkle to keep: `get_by_assembly_id(eligible_only=True)` does not itself require `POOL` — its callers pass `status=POOL` — whereas the other three do. The helper covers the `eligible` / `can_attend` part, and `POOL` stays where it is.)

### Then the gate

With the check on, a respondent is available only if their effective address check is `OK`. `CHECK`, `BAD` **and `NOT_CHECKED`** are all out — the last so that a respondent some code path failed to check is excluded and visible in the queue, never quietly included. "Waiting" everywhere (the count on the button, the warning, the queue) therefore means "effective value is `CHECK` or `NOT_CHECKED`".

With the check off, nothing changes.

### Q18. How the rule learns that the check is on

The rule lives on respondents; whether it applies lives on the project. And one selection can override it (§6: "switch the check off for this selection").

- **A. A required keyword argument**, `address_check: bool`, with no default, on the four repository methods and on `Respondent.is_available_for_selection`. The caller says whether the gate applies; `address_check_is_on(uow, assembly_id)` is the one helper that answers for the project. Because the argument has no default, mypy fails any call site that leaves it out — including ones written later.
- **B. The repository works it out**, with a sub-select on `address_check_settings.enabled` inside the shared SQL helper. Callers change nothing. But the per-selection override then needs a second way in, and the domain method and the fake still need to be told.
- **C. Make the columns self-sufficient**: clear everyone's `calc` when the check is switched off, so the rule is simply "not `CHECK`, not `BAD`". No flag anywhere — but it contradicts "switching it off keeps everything" (§7).

**Decided: A.** The override means the selection path needs the argument whatever we choose, and a required argument turns "someone forgot the gate" into a type error.

The call sites and what each passes:

| Caller                                                        | Passes                                           |
| ------------------------------------------------------------- | ------------------------------------------------ |
| `OpenDLPDataAdapter.read_people_data` (a selection run)       | what the run record says (below)                 |
| `check_db_selection_data` (the "check data" button)           | the project's switch                             |
| `dashboard_stats`, `replacement_targets` (available counts)   | the project's switch                             |
| `target_checking` (is anyone available?)                      | the project's switch                             |

### Off for one selection

`start_db_select_task` and `start_db_replace_task` gain `apply_address_check: bool = True`. They work out whether the gate applies to this run (project switch on **and** not overridden), count the respondents by state, and store both in the run record:

```python
settings_used["address_check"] = {"applied": True, "ok": 240, "waiting": 12, "bad": 5}
```

Absent key means the project's check was off, which is also how every existing run reads.

The worker then needs to know. `run_db_select` already has the `task_id` and reads the run record; I would have `load_db_selection_data` take `address_check: bool` and the task read it from `settings_used`, instead of adding a new argument to the Celery task. Two reasons: the record is then the single statement of what the run did, so the history cannot disagree with the selection; and the task's signature — an interface between a web process and a worker that may be on different releases during a deploy — does not change at all.

`OpenDLPDataAdapter` gains an `address_check: bool` constructor argument and passes it to `get_by_assembly_id`. Its "No eligible respondents found" message gains a clause about the address check when the gate applied.

A replacement selection's "people already holding a place" (`load_already_selected`) is not gated: they hold a place whatever their address check says.

### Q19. Test selections

**Decided:** a test selection (`TEST_SELECT_FROM_DB`) uses the same loading path and applies the gate exactly as a real one does, with the same per-run override.

### As built (step 8)

- `address_review_service.py`: `address_review_queue`, `get_address_review`, `decide_address_check`, `clear_address_check_decision`, with `ReviewQueueEntry` and `AddressReview`. `address_check_counts` is in `address_check_service.py`, where the gate also uses it.
- Review is for assembly managers (and admins) only: no other role holds `REVIEW_ADDRESS_CHECK` (Q8).
- `get_address_review` stores nothing. It shows at most 20 candidates at the postcode typed (`CANDIDATE_LIMIT`), best first, and looks through the rest of the list for up to 10 suggestions only when the matcher says `CHECK` and no address at that postcode has both the numbers and the words typed.
- Undo runs the matcher again after clearing the decision, so the address the matcher had matched comes back; the domain method alone empties it.
- A decision of `OK` may name no address. An address named must be one of this project's.
- Refusals are `AddressCheckError`: the check is off, the respondent is `DELETED`, the address is another project's, or the decision is neither `OK` nor `BAD`.

**Timing (Q6, and the recheck in §6.4), on a made-up list of 30,000 addresses in 30 postcodes and a pool of 2,000:**

| | First measured | As built |
| --- | --- | --- |
| `recheck_pool` | 52 s | 1.0 s |
| A review page needing whole-list suggestions | 0.25 s | 0.27 s |
| A review page with candidates at the postcode | 0.04 s | 0.04 s |

The first recheck figure was the plan's assumption failing: every check read every address at the postcode again and compared its words. Two changes in the matcher fixed it, neither of which changes a verdict (240 matcher tests, including one that runs every case both ways under each number rule):

- `PreparedAddresses` reads a set of addresses into numbers and words once. The check's context holds one per postcode.
- `check_address(..., rank_candidates=False)` is what the write paths and the recheck use. With numbers typed it compares words only for addresses with those numbers, and under the `EXACT` rule finds them by lookup. The review uses the full ranking.

So Q6 stays at A: no stored number key is needed. These timings are against the in-memory repositories; the database adds one query per recheck and one `list_for_assembly` per review page that needs suggestions.

### As built (step 7)

One departure from Q18, on the two methods that return a list:

- `count_available_for_selection`, `get_attribute_value_available_counts` and `Respondent.is_available_for_selection` take the required keyword `address_check: bool`, as decided. So do `OpenDLPDataAdapter` and `load_db_selection_data`. Leaving it out is a type error.
- `get_by_assembly_id` and `get_by_assembly_id_paginated` do **not** take a required boolean. `get_by_assembly_id` has about 150 callers, nearly all of which are not asking about availability, and the paginated method already had `address_check: AddressCheckState | None` as its list filter (§4) — the same name with another meaning. Instead `get_by_assembly_id` gained that same optional filter, and the one caller that reads a selection's pool, `OpenDLPDataAdapter`, passes `address_check=AddressCheckState.OK` when its own required `address_check` is true. The adapter cannot be built without saying, so the guarantee holds at the only place that reads the pool.
- In SQL the rule is `_available_for_selection(address_check)`, beside `_passes_selection_checks()`.
- `address_check_run_settings(uow, assembly_id, apply=...)` builds the `settings_used["address_check"]` entry; `selection_run.run_applies_address_check(uow, task_id)` is what the task reads. A run record without the key, or a task whose record cannot be found, does not apply the check.
- The dashboard and the replacement plan read the project's switch once and pass it to each category, instead of once per category.
- `OpenDLPDataAdapter`'s "No eligible respondents" message is still English and untranslated, as it was; the address check clause is added to it in the same way.

---

## 8. Erasure, cloning, reserved names

- **Erasure.** `delete_personal_data` → `clear_address_check()`: all four columns emptied, the matched id first among them (§11). The invited address is untouched. Unit-tested on the domain object, and once through `delete_respondent` against the database.
- **Cloning.** Depends on whether the clone copies respondents — see Q20.
- **"Replace existing" on a respondent import** deletes the respondents; the new ones are checked as they are created. Nothing extra.
- **Logging.** Counts and ids only. No address, no postcode, not even in a debug line (§11).

### Q20. What a cloned project gets

**Decided:** respondents are only copied for a project of dummy data, used for a demo or training, so a clone that copies respondents should be an exact copy.

An exact copy needs more than the decisions. A copied respondent who shows as `OK` in a project with no invited addresses and the check switched off would be a broken demo: nothing to review against, and the gate not running. So "exact" has to mean the whole working check:

| The clone…                            | Settings                                 | Invited addresses                  | Respondents' four columns                                             |
| ------------------------------------- | ---------------------------------------- | ---------------------------------- | --------------------------------------------------------------------- |
| does **not** copy respondents         | questions copied, `enabled = False`      | none                               | n/a                                                                   |
| **copies respondents**                | copied whole, including `enabled`        | all copied, under new ids          | all copied; `matched_id` rewritten to the copied address's new id     |

Details:

- `_clone_invited_addresses` returns an old-id → new-id map, as `_clone_targets` does for categories, and `_clone_respondents` uses it. A matched id is never copied as it stands — it would point into the source project.
- If the source's address questions are among the keys the clone strips (`stripped_keys`), the settings are copied with those questions removed and `enabled = False`: the check cannot be on without its questions.
- Respondent comments are never copied by a clone, so the "who decided and when" history does not come across. That is the existing rule and I would not change it for this.
- **This reverses a decision in the research** (§11: "no invited addresses are copied"). That was written to stop a clone multiplying a list of 30,000 real addresses. The code has no notion of "dummy data" — the respondents option is a tick-box anyone with `VIEW_RESPONDENTS` can tick on a real project — so the protection is now the same as for respondents themselves: don't tick it on a real project. `docs/personal-data.md` will say that a clone with respondents also copies the invited addresses.

### Q20a. Tied to the respondents option, or its own?

- **A. Tied.** Copying respondents copies the invited addresses and the check's state. One tick-box; the clone always works; the dialog's wording for that option gains "and the invited addresses".
- **B. A separate option**, "Invited addresses", only offered with respondents. Lets someone copy respondents without the list — but then the clone is the broken demo described above.

**Decided: A.** No new member of `CloneOptions`; the `projects clone` CLI needs no new flag, only a line in its help for the respondents option.

### Q21. Reserved names — and a check to run on production first

`_RESERVED_FIELD_NAMES` is "kept in sync with the Respondent constructor signature", so it gains `address_check_calc`, `address_check_reason`, `address_check_decision`, `address_check_matched_id`, and `address_check` itself (§5). From then on a question, target or import column with one of those names is refused.

`validate_no_field_name_collisions` runs in `Respondent.__init__`, which `create_detached_copy` calls. So if any existing respondent has an attribute with one of these names, **every service function that returns that respondent would start raising** after the release. You confirmed that no database project uses `address_check`; the other four names are unlikely but not checked. Before the release that adds them, this needs running against production (normalised comparison, so `Address Check Calc` counts too):

```sql
SELECT DISTINCT r.assembly_id, k.key
FROM respondents r, json_object_keys(r.attributes) AS k(key)
WHERE regexp_replace(lower(k.key), '[^a-z0-9]', '', 'g') IN
  ('addresscheck', 'addresscheckcalc', 'addresscheckreason', 'addresscheckdecision', 'addresscheckmatchedid');

SELECT assembly_id, field_key FROM respondent_field_definitions
WHERE regexp_replace(lower(field_key), '[^a-z0-9]', '', 'g') IN
  ('addresscheck', 'addresscheckcalc', 'addresscheckreason', 'addresscheckdecision', 'addresscheckmatchedid');
```

Both should return nothing. That is a job for you, since you have the access; I would put it in the PR description as a pre-deploy step.

Until the import is built (second round), an import carrying an `address_check` column is refused as a reserved header (§5) — no change to `IMPORT_LIFTED_COLUMNS` now.

**Decided:** a manual step, in the description of the PR that adds the names (step 4).

---

## 9. Deploying it

Nothing here needs downtime, but three things need care, and the feature flag (`FF_ADDRESS_CHECK`) covers all of them:

1. **`RespondentAction.ADDRESS_CHECK`.** A release that does not know the member fails to load a respondent whose comments contain it (§5). So the flag must be **off in every environment for the first release that contains the enum member**, and switched on only once that release is fully out. Since only the entrypoints read flags, the rule in practice is: no route that can enable the check exists without the flag, so nothing can write the comment.
2. **The migration** is additive (§4 of this plan).
3. **The reserved names** need the query in Q21 run first.

The services do not read the flag: with it off, no project can have `enabled = true`, and everything is inert.

---

## 10. The measuring script

§10 of the research: build it first, then look for sheets. It depends only on the matcher.

- `scripts/measure_address_matcher.py`, run as

  ```
  uv run python -m scripts.measure_address_matcher \
      --sheet-url https://docs.google.com/spreadsheets/d/… \
      --respondents-tab "Respondents" --invited-tab "Addresses" \
      --postcode-col … --line-col … --line-col … --formula-col … --final-col …
  ```

- Reads the two tabs straight from one "our working version" Google Sheet with `gspread`, which is already a dependency — no exporting to CSV, so no files of real addresses left on a laptop. The invited tab is read in the upload format (postcode first, no heading needed; a heading row is skipped by the same rule as the upload). Runs `check_address` on each respondent.
- Read-only: it opens the sheet and reads two tabs, and never writes to it. Nothing is cached or saved.
- Prints **counts only**: the formula's `CHECK`s the matcher clears; the matcher's `OK`s a person had marked `BAD` (the number that must be zero); remaining `CHECK`s by reason; and, for `POSTCODE_NOT_ON_LIST`, how often `suggest_addresses` finds any candidate in the whole list (the sheet does not record which address the reviewer accepted, so "was the right one suggested?" cannot be counted). No address or postcode in the output, so it can be pasted back.
- Options to vary `MatchRules` (thresholds, the Q2 rule) and print the table for each, so one run answers "what would loosening cost?".
- The counting is a pure function over two lists of rows, with unit tests on invented data; reading the sheet is the thin shell around it. So the tests need no Google access, and a `--respondents-csv` / `--invited-csv` pair could be added later for a sheet that only exists as an export, without touching the counting.

**As built (step 2):**

- `--formula-col` and `--final-col` are both optional, because a sheet may hold only the reviewed column (the reviewer overwrites the formula's `CHECK`). The counts that need a missing column are left out of the report.
- The Q2 rule is varied through `MatchRules.number_rule` (`exact`, `any_order`, `split_any_order`). Only `exact` is used by the application; the other two exist for this script. `--number-rule` and `--word-threshold` can each be repeated, and a report is printed for every combination.
- Reading the rows of an invite file (rules 2–9 of §6.1) is a pure function, `read_invite_table` in `domain/address_check.py`, written now so that the script reads the invited tab by exactly the rules the upload will use. `parse_invited_addresses` in step 5 wraps it.
- Extra counts: "formula said ok, the matcher says `CHECK`" and "marked ok by a person, the matcher says `CHECK`" — the new work the matcher would create.

### Q25. Which credentials does the script use?

- **A. The app's service account** — the file at `GOOGLE_AUTH_JSON_PATH`, opened with `gspread.service_account`, as `adapters/gsheet_export.py` does. Nothing new to set up; but each sheet to be measured has to be shared with the service account's address first, as a sheet used for selection is.
- **B. Your own Google login** — `gspread.oauth()`, which opens a browser the first time. Reads anything you can already open, with no sharing; needs an OAuth client file set up once on your machine.

**Decided: A**, with a `--credentials` argument defaulting to `GOOGLE_AUTH_JSON_PATH`, so it runs on your laptop with the same file local development already uses. Old sheets are likely to be shared with the service account already if they were used for a selection. A sheet the account cannot open gives a message naming the service account's address to share it with, not a traceback.

### Q22. Where does it live, and does it block anything?

**Decided:** in `scripts/` beside `check_architecture.py`, committed, with no data. It is step 2 in the order below and nothing waits on its results — the rules it informs are `MatchRules` defaults, changeable in one place.

---

## 11. Tests

- **Unit — matcher.** A table of cases per rule, all invented: the eleven from the spike (§3), the UK formula's failures (§2), Scottish flats in each notation, Australian units, named houses, postcode typos, empty and hostile input. One test per `AddressCheckReason`. A test that `check_address` never returns `BAD` and never matches across postcodes.
- **Unit — domain.** `Respondent`: the effective value for every combination; a matcher write never changes a decision; erasure clears all four; the gate with the check on and off. `InvitedAddress` key normalisation. `AddressCheckSettings` validation.
- **Unit — services, with `FakeUnitOfWork`.** Parsing (every rule in §6.1, including a skipped heading row and a repeated postcode); replace-as-diff keeps ids; the switch rules; each write path with the check on and off; an edit that does and does not touch the address; recheck reports; a recheck clears a `BAD` whose verdict changes to `OK` and leaves one whose verdict was `OK` all along; a clone with and without respondents; decisions and their comments; permissions (each function refuses without its permission, and the withheld ones refuse on an archived project); events asserted on `uow.events`.
- **Contract.** Every new repository method against both the SQL and fake repositories, the effective-value expression and the gate above all.
- **Integration.** The migration up and down; `OpenDLPDataAdapter` with the gate on, off and overridden; deleting invited addresses empties `matched_id` through the foreign key; a 30,000-address recheck timing (asserted loosely, or just reported — see Q23).

### Q23. End-to-end tests

Your rule is unit, integration **and** end-to-end for every piece of work. This plan stops at the service layer, and an end-to-end test needs a screen. **Decided:** they go in the UI plan, where the routes they drive are defined; this plan's PRs carry unit, contract and integration tests only. While the service layer is merged and no UI exists, the feature is unreachable (and behind a flag), so there is nothing for an end-to-end test to reach.

[ui-plan.md](ui-plan.md) has been started as a skeleton so that this is written down where it will be acted on: it records this decision and the list of journeys the end-to-end tests must cover, and is otherwise "to be determined".

---

## 12. Order of work

Each step is a commit or a few, leaves `just test` and `just check` green, and could be its own PR.

| #   | Step                                                                                                                                       | Depends on | Notes                                                           |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------ | ---------- | --------------------------------------------------------------- |
| 1   | **Matcher** — `domain/address_matching.py` with its test table                                                                             | —          | No database. Reviewable alone.                                  |
| 2   | **Measuring script**                                                                                                                       | 1          | Then you run it on whatever sheets can be found.                |
| 3   | **Availability rule in one place** — refactor, no behaviour change                                                                         | —          | Independent of everything else; could go first.                 |
| 4   | **Data** — enums and labels, `InvitedAddress`, `AddressCheckSettings`, the `Respondent` fields, ORM, migration, repositories and fakes, contract tests, test-cleanup entries, permissions, reserved names | —          | The `RespondentAction` member ships here, written by nothing yet. The Q21 query goes in this PR's description. |
| 5   | **Invite list and settings services** — parse, preview, replace, download, delete; questions; the switch; the question-delete guard; clone | 4          | The clone's respondent columns wait for step 6.                 |
| 6   | **Applying the check** — the four write paths, edit clears the decision, recheck, erasure                                                  | 1, 5       |                                                                 |
| 7   | **The gate** — the argument on the availability rule, `settings_used`, the per-selection override, the adapter                             | 3, 6       |                                                                 |
| 8   | **Review services** — queue, review item, decide, clear, counts                                                                            | 6          | Shape to be confirmed against the UI plan.                      |
| 9   | **Documentation** — `docs/personal-data.md` (the invite list: what, why kept, how deleted), `docs/roles-and-permissions.md`, `AGENTS.md` (the write-path rule), a new `docs/address-check.md` | all        | The explainer `fields-and-targets.html` waits for the UI.       |

### Progress

Each step is on its own branch, stacked on the one before, so each can be its own PR (Q24).

- [x] 1. Matcher — branch `1335-address-check-1-matcher`
- [x] 2. Measuring script — branch `1335-address-check-2-measure`
- [x] 3. Availability rule in one place — branch `1335-address-check-3-availability`. SQL: `_passes_selection_checks()`; domain: `Respondent.passes_selection_checks()`
- [x] 4. Data — branch `1335-address-check-4-data`
- [x] 5. Invite list and settings services — branch `1335-address-check-5-list-and-settings`
- [x] 6. Applying the check — branch `1335-address-check-6-apply`
- [x] 7. The gate — branch `1335-address-check-7-gate`
- [x] 8. Review services — branch `1335-address-check-8-review`
- [x] 9. Documentation — branch `1335-address-check-9-docs`

No step waits on an open question. Steps 1 and 3 are independent of each other and of everything else, and go first (Q24).

### Q24. One branch or several?

Steps 4–8 are a lot of code that nothing can reach until the UI exists.

- **A. One long-lived branch** (`1335-address-check`) for 4–8, merged with or just before the UI.
- **B. Merge each step to `main`** as it is done, inert behind the flag. Smaller reviews; the migration and the enum member are out a release early, which is what §9 wants anyway.

**Decided: B**, with steps 1 and 3 going first as plain improvements.

---

## 13. Risks

- **The matcher's rules are guesses until measured.** Mitigated by starting strict (Q2, Q3), keeping every tunable in `MatchRules`, and the script.
- **A wrong automatic `OK` is invisible.** The measuring script's "matcher `OK`, human `BAD`" count is the check; the test table pins every known near-miss.
- **Switching on excludes one respondent in five until reviewed** (§2), and a `NOT_CHECKED` respondent is excluded too. The Selection tab warning (UI plan) is what makes this safe; the counts it needs are in `settings_used` and `address_check_counts`.
- **A recheck while a selection is running.** A selection reads the pool once, when the worker starts; a recheck or a decision after that does not affect the run, and `settings_used` records the counts as they were at the start. I do not think the "one writing task per assembly" guard needs to cover uploads or decisions — they do not change selection statuses — but say if you see it differently.
- **Thirty thousand JSON rows on the review page** (Q6 option A) is the one place where size could bite; it is timed in step 8.
- **A clone with respondents now copies the invited addresses** (Q20). Right for dummy data; on a real project it doubles a list of real addresses, and nothing in the code tells the two apart. Mitigated only by the wording of the clone option and `docs/personal-data.md`.
- **A recheck can clear a `BAD`** (Q11). Narrowed to a verdict that changes to `OK`, commented and counted — but it is the one place the system changes a person's decision without a person looking.
- **Scope.** This plan adds two tables, four columns, four permissions, three service modules and touches the four write paths and the selection loading path. Step 3 and the flag keep each piece small enough to review alone.

---

## 14. Decisions at a glance

| #    | Question                                                    | Outcome                                                              |
| ---- | ----------------------------------------------------------- | -------------------------------------------------------------------- |
| Q1   | Module and table names; one service module or three         | Three service modules                                                |
| Q2   | Starting rule for "same numbers"                            | Same tokens, same order, nothing split                               |
| Q3   | Missing parts; named houses                                 | `CHECK` (`PART_MISSING`); strict threshold                           |
| Q4   | Store the reason                                            | Yes                                                                  |
| Q5   | Replace the list by wipe or by difference                   | By difference — ids stay stable                                      |
| Q6   | Whole-list suggestions in memory or a stored number key     | In memory for now; time it                                           |
| Q7   | Where the settings live                                     | A one-to-one table                                                   |
| Q8   | Which permissions                                           | Four new ones; two withheld while archived                           |
| Q9   | A confirmation caller's address edit clears a decision      | Accepted                                                             |
| Q10  | An invite row with no postcode                              | Store, never auto-match                                              |
| Q11  | A `BAD` whose address is now on the list                    | Cleared by the recheck, only when the verdict changes to `OK`         |
| Q12  | Changing the questions while on                             | Allow, recheck, keep decisions (bar the Q11 case)                    |
| Q13  | Calculate while off                                         | No — off is inert                                                    |
| Q14  | What may be an address question; the delete guard           | No yes/no questions, no computed ones; no rule about fixed fields; guard in `delete_field`. Postcode required. Not broadened to other lists |
| Q15  | Write paths: direct call, wrapper, or event                 | A direct call after `apply_derivations`; no event                    |
| Q16  | Direct calls or events for the recheck                      | Direct calls                                                         |
| Q17  | Is a note required on a decision                            | Never                                                                |
| Q18  | How the gate learns the check is on                         | A required keyword argument                                          |
| Q19  | Test selections apply the gate                              | Yes, with the same override                                          |
| Q20  | What a clone gets                                           | With respondents: an exact copy, invited addresses included          |
| Q20a | Invited addresses tied to the respondents option            | Tied — one option copies both                                        |
| Q21  | Reserved names: manual pre-deploy query                     | Manual, in the PR description                                        |
| Q22  | Where the measuring script lives                            | `scripts/`, step 2, blocks nothing                                   |
| Q23  | End-to-end tests                                            | In the UI plan (skeleton started)                                    |
| Q24  | One branch or several                                       | Merge each step, behind the flag                                     |
| Q25  | Credentials for the measuring script                        | The app's service account, `--credentials` to override               |

Outside this plan: [future_work/what_uses_a_question.md](../future_work/what_uses_a_question.md) (from Q14), ready to be pasted into an issue.
