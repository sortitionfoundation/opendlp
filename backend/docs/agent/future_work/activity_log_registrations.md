# Future work: public registrations in the activity log

Decided while planning the activity log (sc-922): see
[Q7 in the plan](../922-activity-log/plan.md#q7-public-registrations-and-their-auto-reply-emails).
The first version logs no registrations and no auto-reply emails. **The team has
still to be asked** whether that is right. Written to be pasted into an issue.

## Where things stand

- A registration records `RespondentsChanged`, which drives the automatic
  export and is not an activity log event. So the log shows a page being
  published and closed, and nothing about who registered in between.
- The facts are stored elsewhere: the respondents table has each registration,
  and `RespondentEmailSendRecord` has each auto-reply.
- A project can take thousands of registrations.

## Options

1. **One entry per registration**, and one per auto-reply sent. Complete, but
   most of a busy project's log would be registrations, so the UI would need to
   collapse or filter them.
2. **A daily summary**: "42 people registered on the English page". A Celery
   beat job counts yesterday's registrations per page and writes one entry each.
   Readable, but it arrives a day late.

Option 2 suits a timeline better, if the team wants either.

## What the change would be

**Option 1**

- Add `RespondentRegistered(ActivityEvent, RespondentsChanged)` with
  `respondent_id` and `page_id`, flagged as personal data, and record it in
  `registration_submission_service._create_and_save_respondent` in place of
  `RespondentsChanged`.
- That function records its event *after* its own `uow.commit()`. The entry has
  to be in the same transaction as the respondent, so record before the commit.
- The actor is `Actor.public()`, which the registration route already sets.
- Auto-replies need an event of their own, recorded where the send record is
  written. See
  [registration_auto_reply_as_event.md](registration_auto_reply_as_event.md).

**Option 2**

- Add a `RegistrationsCounted` event with `page_id`, `count` and the day it
  covers. It is a count, so it is not flagged as personal data.
- The beat job must write nothing for a day it has already covered, and its
  actor is `Actor.system()`.
- Decide which time zone a "day" is in, and leave out test submissions.

## Questions for the team

- Does anyone need registrations in the timeline, given the Respondents tab and
  the dashboard?
- If so, is a daily count enough?
