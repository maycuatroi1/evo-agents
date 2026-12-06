"""The security pass of a Judge: a security review run as its own agent turns, apart from the Judge.
Pure functions, standard library only, so the hub and the worker share them."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from evo_agents.hub import findings as ledger

DIMENSION = "security"
QUESTION = (
    "The diff adds no security vulnerability a person could exploit: a separate review by an agent, which finds them "
    "and then filters out the false positives."
)

SOURCE = "https://github.com/anthropics/claude-code-security-review"
SOURCE_COMMIT = "0c6a49f1fa56a1d472575da86a94dbc1edb78eda"
SOURCE_FILE = ".claude/commands/security-review.md"
SOURCE_SHA256 = "dd1d451f909dbb8798f4a4de010c35e7dd9152f02bb2f7988442cdd138f29e39"
LICENSE_SHA256 = "a9ac868c004c4cce26430b3117767b46397ba4fa25026b1e5ea6694b463baf4b"
FOLDER = Path(__file__).resolve().parent / "security_review"
TEXT_FILE = FOLDER / "claude-code-security-review.md"
LICENSE_FILE = FOLDER / "claude-code-security-review-LICENSE.txt"
DIFF_TARGET = "origin/HEAD"

MIN_CONFIDENCE = 8
MAX_CANDIDATES = 10
SEVERITIES = ("HIGH", "MEDIUM", "LOW")
MAX_MESSAGE = 60_000
MAX_TRIES = 20

FILTER_HEADING = "FALSE POSITIVE FILTERING:"
START_HEADING = "START ANALYSIS:"
OUTPUT_HEADING = "REQUIRED OUTPUT FORMAT:"
SEVERITY_HEADING = "SEVERITY GUIDELINES:"

_COMMAND = re.compile(r"^!`(?P<command>[^`]+)`\s*$", re.MULTILINE)


def vendored() -> str:
    return TEXT_FILE.read_text(encoding="utf-8")


def vendored_license() -> str:
    return LICENSE_FILE.read_text(encoding="utf-8")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parts(text: str) -> tuple[str, str, str, str]:
    body = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.DOTALL).strip()
    review, _, rest = body.partition(OUTPUT_HEADING)
    output, _, rest = rest.partition(SEVERITY_HEADING)
    guide, _, rest = rest.partition(FILTER_HEADING)
    filtering, _, _ = rest.partition(START_HEADING)
    return review.strip(), output.strip(), (SEVERITY_HEADING + guide).strip(), filtering.strip()


def toward(text: str, base: str) -> str:
    return _COMMAND.sub(lambda found: "$ " + found.group("command"), text).replace(DIFF_TARGET, base)


FIND_TAIL = """
HOW THIS REVIEW IS RUN HERE:

The commands in the blocks above were not run for you: run them yourself, in the current directory, which holds the
change at the commit to review. You may read any file of it. Read nothing else: you have not been told what the
author meant, and the author's own account of the change is not a source for this review.

Instead of markdown, end your last reply with one JSON object and nothing after it, with at most {limit} findings,
the most severe first, and an empty "findings" list when you found none:

{{"findings": [{{"file": "path/to/file.py", "line": 42, "severity": "HIGH", "category": "sql_injection",
"description": "...", "exploit_scenario": "...", "recommendation": "..."}}]}}
"""

FILTER_HEAD = """You are a senior security engineer. An automated review of a change found the vulnerability below. Decide
whether it is a false positive. The change is checked out in the current directory; its diff starts at {base}.
"""

FILTER_TAIL = """
The finding:

```json
{finding}
```

Reply with one JSON object and nothing after it, "confidence" the score from 1 to 10 of the instructions above:

{{"confidence": 8, "reason": "one sentence"}}
"""


def find_prompt(base: str) -> str:
    review, output, guide, _ = _parts(vendored())
    return toward(f"{review}\n\n{guide}\n", base).strip() + "\n" + FIND_TAIL.format(limit=MAX_CANDIDATES)


def filter_prompt(base: str, finding: Mapping) -> str:
    _, _, _, filtering = _parts(vendored())
    shown = {key: finding[key] for key in ("file", "line", "severity", "category", "description", "exploit_scenario")}
    return (
        FILTER_HEAD.format(base=base)
        + "\n"
        + toward(filtering, base)
        + "\n"
        + FILTER_TAIL.format(finding=json.dumps(shown, indent=2))
    )


def last_object(message: str | None) -> dict | None:
    text = re.sub(r"\s*`{3,}\s*$", "", (message or "").strip()[-MAX_MESSAGE:])
    if not text.endswith("}"):
        return None
    starts = [found.start() for found in re.finditer(r"\{", text)]
    for start in reversed(starts[-MAX_TRIES:]):
        try:
            data = json.loads(text[start:])
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _clean(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def candidates(message: str | None) -> list[dict] | None:
    data = last_object(message)
    if data is None or not isinstance(data.get("findings"), list):
        return None
    found = []
    for item in data["findings"]:
        if not isinstance(item, Mapping):
            continue
        path = _clean(item.get("file"), ledger.MAX_PATH_CHARS)
        description = _clean(item.get("description"), ledger.MAX_TEXT_CHARS)
        if not path or not description:
            continue
        line = item.get("line")
        severity = _clean(item.get("severity"), 10).upper()
        found.append(
            {
                "file": path,
                "line": line if isinstance(line, int) and not isinstance(line, bool) and line >= 1 else None,
                "severity": severity if severity in SEVERITIES else "MEDIUM",
                "category": _clean(item.get("category"), 64) or "security",
                "description": description,
                "exploit_scenario": _clean(item.get("exploit_scenario"), ledger.MAX_TEXT_CHARS),
                "recommendation": _clean(item.get("recommendation"), ledger.MAX_TEXT_CHARS),
            }
        )
    return sorted(found, key=lambda item: SEVERITIES.index(item["severity"]))


def score(message: str | None) -> tuple[int | None, str]:
    data = last_object(message)
    value = None if data is None else data.get("confidence")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 10:
        return None, ""
    return int(value), _clean(data.get("reason"), 300)


def finding_text(item: Mapping, confidence: int | None) -> str:
    text = f"{item['category']} ({item['severity'].lower()}): {item['description']}"
    if item.get("exploit_scenario"):
        text += f" Exploit: {item['exploit_scenario']}"
    if item.get("recommendation"):
        text += f" Fix: {item['recommendation']}"
    text += f" [confidence {confidence}/10]" if confidence is not None else " [not scored by the filter]"
    return text[: ledger.MAX_TEXT_CHARS]


def result(found: list[dict] | None, scored: Iterable[tuple[dict, int | None]], *, over: int = 0) -> dict:
    if found is None:
        return failed("the security pass gave no findings object: the review cannot be trusted")
    kept, dropped = [], 0
    for item, confidence in scored:
        if confidence is not None and confidence < MIN_CONFIDENCE:
            dropped += 1
            continue
        kept.append(
            {
                "dimension": DIMENSION,
                "path": item["file"],
                "line": item["line"],
                "text": finding_text(item, confidence),
            }
        )
    if over:
        kept.append(
            {
                "dimension": DIMENSION,
                "path": None,
                "line": None,
                "text": f"{over} more candidate(s) than the {MAX_CANDIDATES} the filter reads: they went unfiltered",
            }
        )
    if not kept:
        said = f"{len(found)} candidate(s), {dropped} filtered out as false positives" if found else "none found"
        return {"dimension": {"verdict": "pass", "reason": said}, "findings": []}
    where = ", ".join(_where(item) for item in kept[:3] if item["path"])
    reason = f"{len(kept)} vulnerabilit{'y' if len(kept) == 1 else 'ies'} of confidence {MIN_CONFIDENCE} or more" + (
        f": {where}" if where else ""
    )
    return {"dimension": {"verdict": "fail", "reason": reason}, "findings": kept}


def _where(item: Mapping) -> str:
    return f"{item['path']}:{item['line']}" if item.get("line") else str(item["path"])


def failed(reason: str) -> dict:
    return {
        "dimension": {"verdict": "fail", "reason": reason},
        "findings": [{"dimension": DIMENSION, "path": None, "line": None, "text": reason}],
    }
