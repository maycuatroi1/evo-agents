"""The Curator's playbook: what a project's review runs learned, kept as entries that change by deltas alone.
docs/curator.md, "Memory", has the design."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

OPS = ("add", "helpful", "harmful", "retire")
TAGS = ("helpful", "harmful")
PREFIX = "pb-"
MAX_TEXT_CHARS = 500
MAX_NOTE_CHARS = 1000
MAX_LIVE = 200
MAX_DELTAS = 100
MAX_SHOWN = 40
REF = re.compile(r"^(?:pb-)?([1-9][0-9]{0,17})$")
UNTIL = re.compile(r"\buntil\s+(?:proposal\s+)?#([1-9][0-9]{0,17})\b|#([1-9][0-9]{0,17})\s+lands\b", re.IGNORECASE)
CURATOR_ACTOR = "curator"
LANDED = ("merged",)
EXPOSURE_LIMIT = 30


class PlaybookProblem(ValueError):
    pass


def ref(entry_id: int) -> str:
    return f"{PREFIX}{int(entry_id)}"


def parse_ref(text: str) -> int:
    found = REF.match(str(text or "").strip())
    if found is None:
        raise PlaybookProblem(f"an entry of the playbook is pb-N or N, not {text!r}")
    return int(found.group(1))


def clean_text(text: str | None, what: str = "text", limit: int = MAX_TEXT_CHARS) -> str:
    line = " ".join(str(text or "").split())
    if not line:
        raise PlaybookProblem(f"the {what} is empty")
    if len(line) > limit:
        raise PlaybookProblem(f"the {what} is at most {limit} characters, not {len(line)}")
    return line


def score(entry: Mapping) -> int:
    return int(entry.get("helpful") or 0) - int(entry.get("harmful") or 0)


def ranked(entries: Iterable[Mapping], lenses: Iterable[str] | None = None) -> list[Mapping]:
    wanted = None if lenses is None else set(lenses)
    live = [
        entry
        for entry in entries
        if not entry.get("retired_at") and (wanted is None or entry.get("lens") is None or entry.get("lens") in wanted)
    ]
    return sorted(live, key=lambda entry: (-score(entry), -int(entry.get("helpful") or 0), int(entry["id"])))


def line_of(entry: Mapping) -> str:
    lens = entry.get("lens") or "every lens"
    counts = f"helpful {int(entry.get('helpful') or 0)}, harmful {int(entry.get('harmful') or 0)}"
    return f"- {ref(entry['id'])} ({lens}, {counts}): {entry.get('text')}"


def prompt_lines(entries: Iterable[Mapping], lenses: Iterable[str], most: int = MAX_SHOWN) -> list[str]:
    return [line_of(entry) for entry in ranked(entries, lenses)[:most]]


def until_proposal(text: str | None) -> int | None:
    found = UNTIL.search(str(text or ""))
    return int(found.group(1) or found.group(2)) if found else None


def until_of(entry: Mapping) -> int | None:
    named = entry.get("until_proposal_id")
    if isinstance(named, int) and not isinstance(named, bool) and named > 0:
        return named
    return until_proposal(entry.get("text"))


def due_retires(
    entries: Iterable[Mapping], landed: Mapping[int, str], exposure_limit: int = EXPOSURE_LIMIT
) -> list[tuple[int, str]]:
    due = []
    for entry in sorted(entries, key=lambda item: int(item["id"])):
        if entry.get("retired_at"):
            continue
        until = until_of(entry)
        exposures = int(entry.get("prompt_exposures") or 0)
        if until is not None and landed.get(until) in LANDED:
            due.append((int(entry["id"]), f"proposal #{until} it held until is {landed[until]}"))
        elif exposure_limit > 0 and exposures >= exposure_limit and not int(entry.get("helpful") or 0):
            due.append((int(entry["id"]), f"shown in {exposures} review runs and never found helpful"))
    return due
