# Future work: a reviewer's note on an address check survives erasure

Found by the review of the address check's domain and service layer
(sc-1335, 2026-12-19). The behaviour wanted has still to be agreed with the
team. Written to be pasted into an issue.

## Problem

Erasing a respondent blanks their details and keeps the row.
`Respondent.delete_personal_data` blanks the four address check columns, but it
keeps the respondent's comments, as it does for every comment today.

A reviewer deciding an address is OK or Bad can add a note, and the note is
stored in a comment with the action `RespondentAction.ADDRESS_CHECK`. That note
is the one place where a reviewer is likely to type an address: "really lives
at 14B Elm Road, confirmed by phone". After erasure that text is still on the
row, and `docs/personal-data.md` does not mention it.

Comments in general have the same gap. This one is worth its own decision
because the note box invites exactly the data that erasure is meant to remove.

## Options

1. **Blank the text of `ADDRESS_CHECK` comments on erasure**, keeping who made
   the decision and when. The record that a decision was made survives; what
   was typed does not.
2. **Blank the text of every comment on erasure.** Wider, and closes the same
   gap for the other comments. It loses notes that were not personal data.
3. **Leave the comments, and tell the reviewer not to type an address.** A hint
   beside the note box, and a line in `docs/personal-data.md` saying the note
   is kept. Cheapest, and relies on people reading the hint.

Option 1 is the smallest change that makes erasure do what it says. Option 2
is the question to settle first, since it decides whether option 1 is a special
case or the general rule.

## What to check when doing it

- `docs/personal-data.md`, "Erasing one respondent", should say what happens to
  the comments whichever option is chosen.
- If the text is blanked, the comment should still say that a decision was made
  ("Address check: CHECK → OK."), which is not personal data.
- A test in `tests/unit/domain/test_respondent_address_check.py` beside the one
  for blanking the columns.
