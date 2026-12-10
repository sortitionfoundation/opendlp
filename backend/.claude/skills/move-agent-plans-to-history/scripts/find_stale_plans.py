# ABOUTME: Lists plan directories under docs/agent/ that git says have not changed for some weeks.
# ABOUTME: These are the candidates to move into docs/agent/history/; exceptions are skipped.
"""
A directory is stale when its newest commit is older than the cutoff and it has no
uncommitted changes. Git dates are used rather than file mtimes, because a checkout
or a branch switch resets mtimes.

Skipped: history/, future_work/, and any directory containing a NOT_HISTORY file.

Usage, from the backend/ directory:

    uv run python .claude/skills/move-agent-plans-to-history/scripts/find_stale_plans.py
    uv run python .claude/skills/move-agent-plans-to-history/scripts/find_stale_plans.py --weeks 6

Prints one directory per line (docs/agent/<name>), oldest first, with its last
commit date. Pass --names-only for output to feed to a loop.
"""

import argparse
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

AGENT_DIR = Path("docs/agent")
SKIP_NAMES = {"history", "future_work"}
MARKER = "NOT_HISTORY"


def git(*args: str) -> str:
    # The arguments are fixed git subcommands and paths under docs/agent/, not outside input.
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()  # noqa: S603


def last_commit(path: Path) -> datetime | None:
    stamp = git("log", "-1", "--format=%cI", "--", str(path))
    return datetime.fromisoformat(stamp) if stamp else None


def has_uncommitted_changes(path: Path) -> bool:
    return bool(git("status", "--porcelain", "--", str(path)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--weeks", type=int, default=4, help="unchanged for at least this many weeks (default 4)")
    parser.add_argument("--names-only", action="store_true", help="print just the directory paths")
    args = parser.parse_args()

    if not AGENT_DIR.is_dir():
        print("Run this from the backend/ directory (the one containing docs/agent/).", file=sys.stderr)
        return 2

    cutoff = datetime.now(UTC) - timedelta(weeks=args.weeks)
    stale: list[tuple[datetime, Path]] = []
    for path in sorted(p for p in AGENT_DIR.iterdir() if p.is_dir()):
        if path.name in SKIP_NAMES or (path / MARKER).exists():
            continue
        when = last_commit(path)
        if when is None or has_uncommitted_changes(path):
            # Never committed, or being worked on now: not history yet.
            continue
        if when < cutoff:
            stale.append((when, path))

    for when, path in sorted(stale):
        print(path if args.names_only else f"{when.date()}  {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
