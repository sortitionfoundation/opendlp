---
name: move-agent-plans-to-history
description: Find old agent plans and move them from docs/agent/ to docs/agent/history and then fix up any links that refer to them.
---

# move-agent-plans-to-history

The `docs/agent/` directory fills up with plans made. Periodically we want to move the old plans to `docs/agent/history/` - files in there are no longer maintained. They may become out of date, but still often contain useful context for later planning (though it should be checked against the actual code and maintained docs, which generally win if there is a mismatch).

The task is to find any directories under `docs/agent/` which have not changed (or had any of their files change) for at least 4 weeks. These are assumed to be old and candidates to move to history. There are exceptions:

- the `history/` directory itself
- the `future_work/` directory is notes about work to do in the future, not past work that is already done
- any directory containing a file named `NOT_HISTORY`

## The move

A straight `mv docs/agent/<old-dir-name> docs/agent/history/` (or tool equivalent) should do the job.

## Link clean up

There are often links from the maintained docs files to the agent plans, or between plans. When moving, we should find such links and fix them to add `history/` to the link to keep the link working.

## Other notes

You may want to write scripts to have deterministic code to help you find things - feel free to add those scripts to this skill, as appropriate.
