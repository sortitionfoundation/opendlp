# One way to ask "what uses this question?"

Turned up while planning `1335-address-check`
([domain-service-plan.md](../1335-address-check/domain-service-plan.md), Q14).
Written to be pasted into an issue.

## Problem

Several parts of a project refer to a registration question by its key. Deleting
the question breaks each of them, and each is handled differently - or not at
all:

| Used by                                                         | When the question is deleted                                                                                   |
| --------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| A computed question's sources (`derived_from`)                  | Refused, in `delete_field`, through `derivations_depending_on`                                                 |
| The address check's postcode and address-line questions (1335)  | Refused, in `delete_field`, through a second `if` beside the first (once 1335 is built)                        |
| The same-address columns (`SelectionSettings.check_same_address_cols`) | Allowed. `address_columns_missing` reports the gap later, when a selection is checked or run            |
| The columns to keep (`SelectionSettings.columns_to_keep`)       | Allowed. Nothing reports it                                                                                    |
| A target category paired with the question by name              | Not checked here - see [targets-and-registration-questions.md](../../targets-and-registration-questions.md) for what keeps the two in step, and confirm whether a delete is covered |

So there are four or five users of a question's key and, after 1335, two guards
written as two separate `if`s in `delete_field`. Each new feature that reads a
question by key has to remember to add a third. The ones that were not
remembered fail late: the household rule stops comparing a column that is no
longer there, and the first anyone hears of it is at selection.

The same list matters for more than delete:

- **Renaming a key.** Only a computed question can be re-keyed today
  (`rename_derived_field`), which is why the address check refuses computed
  questions. If ordinary questions ever become renameable, every user in the
  table has to follow the rename.
- **Telling the user.** "Used by: the address check, the household rule" on the
  question's own page would explain a refused delete before it is attempted.
- **Cloning.** A clone that strips some questions (`stripped_keys`) has to
  decide what happens to each thing that used them; the address check plan does
  this by hand for its own settings.

## Proposal

One function, beside the schema service, that answers the question for all
users at once - something like:

```python
def uses_of_question(uow, assembly_id, field_key) -> list[QuestionUse]:
    """Everything in the project that reads this question by its key."""
```

where a `QuestionUse` names the user (a translated label) and whether it blocks
a delete. `delete_field` asks it once and refuses with every blocking use
listed in one message, instead of stopping at the first.

Each user contributes its own small reader, listed in one place, so that adding
a feature that reads a question means adding one entry - the same shape as the
event handlers table in `service_layer/handlers.py`. The readers must need only
`uow`, so the schema service does not import the services of every feature that
uses a question.

## Decisions the issue needs

1. **Should deleting a same-address column be refused?** Suggested: yes. A
   selection that silently stops checking households is a worse failure than a
   refused delete, and the user can take the column out of the selection
   settings first. This changes the behaviour of an existing feature, which is
   why it was kept out of 1335.
2. **And a column to keep?** Suggested: warn, do not refuse - it only changes
   what is written to the output.
3. **Targets**: confirm what happens today before deciding.
4. Whether the question's page shows its uses, or only the delete does.

## Not part of this

Google Sheets projects, whose columns are not questions in the database.
