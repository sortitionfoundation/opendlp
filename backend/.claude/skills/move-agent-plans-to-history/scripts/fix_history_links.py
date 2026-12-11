# ABOUTME: Finds references to agent plans that broke when the plans moved into docs/agent/history/.
# ABOUTME: Reports them, and with --fix rewrites each one to point at the plan's new home.
"""
Two kinds of breakage follow a move from docs/agent/<plan> to docs/agent/history/<plan>:

1. Anything pointing *at* the plan - a Markdown link `[x](../agent/<plan>/a.md)` or a
   bare path mention such as `docs/agent/<plan>/` in a doc or a code comment - needs
   `history/` adding.
2. Relative Markdown links *inside* the moved plan that climb out of it
   (`../code_quality_rules.md`) now start one directory deeper, so need an extra `../`.

A reference is only rewritten when the original target is missing and the rewritten
one exists, so the script is safe to run at any time and does nothing when there is
nothing to fix.

Usage, from the backend/ directory:

    uv run python .claude/skills/move-agent-plans-to-history/scripts/fix_history_links.py
    uv run python .claude/skills/move-agent-plans-to-history/scripts/fix_history_links.py --fix
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

AGENT_DIR = Path("docs/agent")
HISTORY_DIR = AGENT_DIR / "history"
TEXT_SUFFIXES = {".md", ".py", ".html", ".js", ".mjs", ".toml", ".yml", ".yaml", ".txt", ".cfg", ".ini", ".sh"}
TEXT_NAMES = {"justfile", "Dockerfile"}

# [text](target) - target stops at whitespace or the closing paren. Skips images too, which is fine.
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
# A bare mention of a path under docs/agent/, as written in CLAUDE.md, comments, etc.
BARE_PATH = re.compile(r"(?<![\w/.-])((?:backend/)?docs/agent/[\w.\-/]+)")


def tracked_text_files(root: Path) -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True, text=True).stdout
    files = []
    for name in out.split("\0"):
        if not name:
            continue
        path = Path(name)
        full = root / path
        # Skip symlinks (CLAUDE.md -> AGENTS.md) so each file is read and reported once.
        if (path.suffix in TEXT_SUFFIXES or path.name in TEXT_NAMES) and full.is_file() and not full.is_symlink():
            files.append(path)
    return files


def in_history(rel: Path) -> bool:
    return rel.parts[: len(HISTORY_DIR.parts)] == HISTORY_DIR.parts


def to_history(rel: Path) -> Path | None:
    """docs/agent/<plan>/... -> docs/agent/history/<plan>/..., or None if not under docs/agent/<plan>."""
    parts = rel.parts
    n = len(AGENT_DIR.parts)
    if parts[:n] != AGENT_DIR.parts or len(parts) <= n or in_history(rel):
        return None
    return HISTORY_DIR.joinpath(*parts[n:])


def out_of_history(rel: Path) -> Path:
    """docs/agent/history/<plan>/... -> docs/agent/<plan>/... (where the file lived before the move)."""
    return AGENT_DIR.joinpath(*rel.parts[len(HISTORY_DIR.parts) :])


def normalise(path: Path) -> Path:
    return Path(os.path.normpath(path))


def exists(root: Path, rel: Path) -> bool:
    return (root / rel).exists()


def fix_md_target(root: Path, source: Path, target: str) -> str | None:
    """Return a replacement for a broken relative Markdown link target, or None to leave it alone."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith(("#", "/")):
        return None
    path_part, sep, anchor = target.partition("#")
    if not path_part:
        return None
    resolved = normalise(source.parent / path_part)
    if exists(root, resolved):
        return None

    candidates = []
    moved_target = to_history(resolved)
    if moved_target:
        candidates.append(moved_target)
    if in_history(source):
        # Resolve as if the source file were still where it was written.
        old_resolved = normalise(out_of_history(source).parent / path_part)
        candidates.append(old_resolved)
        moved_old = to_history(old_resolved)
        if moved_old:
            candidates.append(moved_old)

    for candidate in candidates:
        if exists(root, candidate):
            new_path = os.path.relpath(candidate, source.parent)
            if path_part.endswith("/") and not new_path.endswith("/"):
                new_path += "/"
            return new_path + sep + anchor
    return None


def fix_bare_path(root: Path, path_text: str) -> str | None:
    """Return a replacement for a broken repo-relative docs/agent/ mention, or None."""
    prefix = "backend/" if path_text.startswith("backend/") else ""
    rel_text = path_text[len(prefix) :].rstrip(".")  # a sentence may end with the path
    rel = Path(rel_text)
    if exists(root, rel):
        return None
    moved = to_history(rel)
    if moved and exists(root, moved):
        trailing = "/" if rel_text.endswith("/") else ""
        return prefix + str(moved) + trailing + path_text[len(prefix) + len(rel_text) :]
    return None


def process(root: Path, source: Path, apply: bool) -> list[str]:
    text = (root / source).read_text(encoding="utf-8")
    findings: list[str] = []

    def line_of(pos: int) -> int:
        return text.count("\n", 0, pos) + 1

    def md_sub(match: re.Match[str]) -> str:
        new = fix_md_target(root, source, match.group(1))
        if new is None:
            return match.group(0)
        findings.append(f"{source}:{line_of(match.start())}: ({match.group(1)}) -> ({new})")
        return f"]({new})"

    def bare_sub(match: re.Match[str]) -> str:
        new = fix_bare_path(root, match.group(1))
        if new is None:
            return match.group(0)
        findings.append(f"{source}:{line_of(match.start())}: {match.group(1)} -> {new}")
        return new

    new_text = text
    if source.suffix == ".md":
        new_text = MD_LINK.sub(md_sub, new_text)
    new_text = BARE_PATH.sub(bare_sub, new_text)

    if apply and new_text != text:
        (root / source).write_text(new_text, encoding="utf-8")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fix", action="store_true", help="rewrite the broken references in place")
    args = parser.parse_args()

    root = Path.cwd()
    if not (root / AGENT_DIR).is_dir():
        print("Run this from the backend/ directory (the one containing docs/agent/).", file=sys.stderr)
        return 2

    all_findings: list[str] = []
    for source in tracked_text_files(root):
        all_findings.extend(process(root, source, args.fix))

    for finding in all_findings:
        print(finding)
    verb = "Fixed" if args.fix else "Found"
    print(f"{verb} {len(all_findings)} broken reference(s) to moved plans.", file=sys.stderr)
    return 0 if args.fix or not all_findings else 1


if __name__ == "__main__":
    sys.exit(main())
