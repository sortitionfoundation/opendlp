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

All commands below run from the `backend/` directory. `S` is short for the skill's scripts directory:

```bash
S=.claude/skills/move-agent-plans-to-history/scripts
```

## Finding the candidates

```bash
uv run python $S/find_stale_plans.py            # date and path, oldest first
uv run python $S/find_stale_plans.py --weeks 6  # a different cutoff
```

It uses each directory's last git commit date, not file mtimes (a checkout resets those), and skips a directory with uncommitted changes. Show the user the list and confirm before moving: a quiet plan is not always a finished one, and the answer to "keep this one" is to add a `NOT_HISTORY` file to it.

The script only looks at directories. Loose `.md` files at the top of `docs/agent/` are mostly the permanent guidelines listed in `docs/agent/ABOUT.md`; a loose file that is really a plan is for a human to judge.

## The move

Use `git mv` so git records a rename:

```bash
for d in $(uv run python $S/find_stale_plans.py --names-only); do git mv "$d" docs/agent/history/; done
```

(or move just the confirmed ones by hand: `git mv docs/agent/<old-dir-name> docs/agent/history/`).

## Link clean up

A move breaks two kinds of reference:

1. Anything pointing *at* the moved plan - a Markdown link from a maintained doc or another plan, or a bare path such as `docs/agent/<plan>/` in `AGENTS.md`, a code comment or a test fixture README. These need `history/` adding.
2. Relative links *inside* the moved plan that climb out of it (`../../language.md`, `../future_work/x.md`). The plan is now one directory deeper, so these need another `../`.

`fix_history_links.py` finds and fixes both, across every git-tracked text file in `backend/` (not just `docs/`). It only rewrites a reference whose target is missing and whose rewritten target exists, so it is safe to re-run:

```bash
uv run python $S/fix_history_links.py        # report only; exits 1 if anything is broken
uv run python $S/fix_history_links.py --fix  # rewrite in place
uv run python $S/fix_history_links.py        # should now report 0
```

Run it after `git mv` - the moved files need to be in place for the rewritten targets to exist. Then read `git diff` before committing: the script cannot tell a link from a historical sentence like "create `docs/agent/582-foo/`" inside a plan, and rewrites both.

What it does not catch: links that were already broken for some other reason (a renamed or deleted file), and references from outside `backend/` (e.g. the repo-root `README.md` or `docs/`). For the latter, `grep -rn "docs/agent/<plan>" ..` from `backend/` is quick.

## Committing

Commit the moves and the link fixes together, so no commit has broken links:

```bash
git add -A docs/agent && git add -u   # the moves, then link fixes elsewhere
just check
git commit -m "docs: move finished agent plans to docs/agent/history/"
```

## Other notes

If a run needs a check the scripts lack, add it to a script here rather than doing it by hand, so the next run is deterministic too.
