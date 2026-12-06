"""Which commits of a repo's history are questions, and which files answer them, for ``kg rank train`` and the hub's
starter questions."""

from __future__ import annotations

import re

MIN_WORDS = 4
MAX_FILES = 8
BOTS = re.compile(r"\[bot\]|dependabot|renovate|pre-commit-ci|github-actions|greenkeeper", re.I)
GENERATED = re.compile(
    r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|uv\.lock|Pipfile\.lock|Cargo\.lock|go\.sum|"
    r"composer\.lock|Gemfile\.lock|.*\.min\.(js|css)|.*\.map|.*_pb2\.py|.*\.pb\.go|.*\.snap|CHANGELOG[^/]*|CHANGES[^/]*|"
    r"NEWS[^/]*|HISTORY[^/]*)$|(^|/)(dist|build|vendor|node_modules|third_party|changelog\.d|newsfragments|"
    r"changes|doc/whatsnew|docs/release)/",
    re.I,
)
PR_REF = re.compile(r"\(#\d+\)|#\d+")


def commit_label(commit: dict, held: set[str], min_words: int, max_files: int) -> tuple[str, frozenset[str]] | None:
    if BOTS.search(commit["author"]):
        return None
    text = PR_REF.sub(" ", commit["message"])
    text = "\n".join(line for line in text.splitlines() if not re.match(r"^\s*[\w-]+-by:", line, re.I))
    if len(re.findall(r"\w+", text)) < min_words:
        return None
    changed = [f for f in commit["files"] if not GENERATED.search(f)]
    if not changed or len(changed) > max_files:
        return None
    gold = frozenset(f for f in changed if f in held)
    return (text.strip(), gold) if gold else None
