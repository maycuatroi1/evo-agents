"""A merge approval bound to one head of a pull or merge request and the scope of what the request touches.

A push that moves the head or changes the scope leaves the approval behind, so the gate asks again."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping

MIGRATION = re.compile(r"(^|/)(migrations?|alembic)/|\.sql$", re.IGNORECASE)
NEEDS_YOU = re.compile(r"needs[-_ ]?you", re.IGNORECASE)
HEAD = re.compile(r"^[0-9a-f]{7,64}$")
PULL = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*[#!][1-9][0-9]{0,9}$")
SCOPE = re.compile(r"^sha256:[0-9a-f]{64}$")
SHORT = 12


def migrations(files: Iterable[str]) -> list[str]:
    return sorted({path for path in files if MIGRATION.search(path)})


def needs_you(body: str | None) -> list[str]:
    return [line.strip() for line in (body or "").splitlines() if NEEDS_YOU.search(line)]


def scope_of(files: Iterable[str], body: str | None = None) -> str:
    touched = sorted(set(files))
    shown = {"files": touched, "migrations": migrations(touched), "needs_you": needs_you(body)}
    text = json.dumps(shown, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def approval(head: str | None, scope: str | None, pull: str | None = None) -> dict | None:
    if not head:
        return None
    return {"pull": pull, "head": head.lower(), "scope": scope}


def holds(kept: Mapping | None, head: str | None, scope: str | None) -> bool:
    if not kept:
        return True
    return bool(head) and kept.get("head") == head.lower() and kept.get("scope") == scope


def short(value: str | None) -> str:
    if not value:
        return "unknown"
    return value.removeprefix("sha256:")[:SHORT]


def line(kept: Mapping | None) -> str:
    if not kept:
        return ""
    what = f" of {kept['pull']}" if kept.get("pull") else ""
    scope = f" and scope {short(kept.get('scope'))}" if kept.get("scope") else ""
    return (
        f"This answer holds for head {short(kept['head'])}{what}{scope} alone: a push that moves the head, or changes "
        "the files, the migrations or the needs-you lines, asks again."
    )


def stale(kept: Mapping | None, head: str | None, scope: str | None) -> str:
    if holds(kept, head, scope):
        return ""
    if not head:
        return f"it was given for head {short(kept['head'])}, and the head of this act could not be read"
    if kept.get("head") != head.lower():
        return f"it was given for head {short(kept['head'])}, and the head is {short(head)} now"
    return f"it was given for scope {short(kept.get('scope'))}, and the scope is {short(scope)} now"
