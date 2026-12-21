# Address Check — UI Plan

**Status:** Skeleton only. Started so that decisions made in [domain-service-plan.md](domain-service-plan.md) which land on the UI are written down where they will be acted on. Everything not listed under "Already decided" is to be determined.
**Date:** 2026-12-15
**Issue:** 1335
**Reads from:** [research.md](research.md) (§8 and §12 for the screens) and [domain-service-plan.md](domain-service-plan.md) (the service functions the screens call).

---

## Already decided

### End-to-end tests live here

From Q23 of the domain and service plan: that plan's PRs carry unit, contract and integration tests only, because until a screen exists the feature cannot be reached. **The end-to-end tests for the whole feature are this plan's job**, and no step of this plan is finished without the ones for the journeys it adds.

The journeys they must cover between them:

1. Set up: choose the questions, upload a list (preview, then confirm), switch the check on, and see the counts.
2. A registration through the public form with a matching address is `OK`; one with an address not on the list waits for review.
3. Review: work through the queue, mark one `OK` by picking an invited address and one `BAD`; undo one.
4. Selection: with respondents waiting, the Selection tab warns and shows the count; a selection leaves out everyone not `OK`; a selection with the check switched off for that run includes them, and the run's history says so.
5. Replace the list with a longer one and see the added / removed / unchanged report.
6. Download the list; delete the list, and see the check switched off.
7. An archived project: set-up and review are not offered; download and delete are.
8. With `FF_ADDRESS_CHECK` off, none of it is reachable.

### Fixed by the service layer

- The feature flag is `FF_ADDRESS_CHECK`, read only by entrypoints. It must be off everywhere for the first release that contains `RespondentAction.ADDRESS_CHECK` (domain and service plan, §9).
- Permissions: `MANAGE_ADDRESS_CHECK` (set-up, upload, the switch), `REVIEW_ADDRESS_CHECK` (the queue and decisions), `EXPORT_INVITED_ADDRESSES` (download, plain-text view), `DELETE_INVITED_ADDRESSES`. The first two are withheld while a project is archived.
- A note on a decision is always optional (Q17).
- **The set-up screen tells managers not to pick the city question as an address question.** The postcode has to match already, so the city adds almost nothing, and people often type a different place name from the one on the list. On a past project of 381 respondents, picking it took the `CHECK`s from 64 to 129. Picking every question that holds part of the street address (line 1, line 2, a separate flat number) does matter: leaving one out causes `CHECK`s too. Whether this is only a hint, or also a warning when a question that looks like a city is picked, is to be decided.
- **The review screen shows the best 10 matches at the respondent's postcode, and always says how many invited addresses there are in total**: "Showing the best 10 of 214 invited addresses at this postcode". With 10 or fewer it shows them all, and says so. UK postcodes mostly fit; Australian ones can hold hundreds. `check_address` already returns every candidate ranked best first, so this is only a cut-off, but `AddressReview` does not yet hold the total and needs it. Beside the count is a link to the full invited address list, opened at that postcode, where the reviewer can do their own search. The spreadsheet used before showed at most six and did not say when there were more: on two past projects, 11 of the 26 respondents marked `BAD` had been marked so by mistake, many of them for this reason.
- **When the postcode may be the mistake, the review screen shows the suggestions from other postcodes, with the difference in the postcode marked.** A mistyped postcode stays `CHECK` by design, so the suggestion is how the reviewer finds the match. There are two cases, and the heading above the suggestions says which:
    - The postcode is not on the list. This is the usual case in the UK.
    - The postcode is on the list, but nothing there matches: "No invited address at 2038 matches. This one at 2048 looks like it." This is the likely case in Australia, where a typo often lands on another real postcode. The suggestions go above the addresses at the typed postcode, which are probably all wrong.

    `get_address_review` fills `suggestions` in both cases, so the screen only has to show them when there are any. A typed M for an N, or 2038 for 2048, is easy to miss. The mark must not rely on colour alone, and a screen reader must be told which characters differ.
- "Skip" in the review stores nothing; the queue position is the screen's.
- The upload is two requests — preview, then confirm — with the file held in Redis between them, never in the database or on disk. `csv_upload_stash` needs a second kind of entry for this.
- An enum's value is never rendered. `AddressCheckState`, `AddressCheckReason`, `AddressCheckCalc` and `AddressCheckDecision` each have a labels dict in `domain/address_check.py`; the screens expose them to Jinja and use them.
- **The values are written "OK", "Bad" and "Check" on every screen**, as the labels have them, never "BAD" or "CHECK". The comments stored on a respondent keep the capitals ("Address check: CHECK → BAD."), as the status comments do.
- **`RespondentAction.ADDRESS_CHECK` needs a label on the respondent page.** `action_labels` in `templates/backoffice/assembly_view_respondent.html` falls back to the raw value, so a decision's comment would be headed `ADDRESS_CHECK`. Add `"ADDRESS_CHECK": _("Address check")` there with the first screen that can record a decision.
- **The review queue comes a page at a time.** `address_review_queue` takes `limit` and `offset` and returns the entries with the total waiting, 50 to a page by default. The queue screen needs paging, and "next respondent" on the review screen has to work across pages.
- **The queue, the Selection tab's counts and the recheck report count different sets of respondents** (see "Three counts that differ on purpose" in `docs/address-check.md`). Where two appear together, say what each counts.

## To be determined

- Where each screen lives (Project Details section, a settings page, the review page, the Selection tab warning, the respondents-list filter and column).
- Routes and blueprints.
- The review screen's layout and keyboard use.
- The wording of every string, against `docs/language.md`.
- What the clone dialog says about invited addresses (Q20 / Q20a).
- The explainer page (`fields-and-targets.html`) and user documentation.
- Second-round items from the research: export and import of the decision, "Use this address", bulk actions.
- Order of work.
