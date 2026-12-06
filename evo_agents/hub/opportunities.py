"""The opportunities of a project as the hub models them: pure functions and constants shared by the api, the
command line and the core plugin builder (docs/opportunities.md)."""

from __future__ import annotations

import re
from collections.abc import Mapping

from evo_agents.hub import problems

STATUSES = ("open", "captured", "missed", "dropped")
OPEN, CAPTURED, MISSED, DROPPED = STATUSES
CLOSED = (CAPTURED, MISSED, DROPPED)
MAX_STATEMENT_CHARS = problems.MAX_STATEMENT_CHARS
MAX_TEXT_CHARS = problems.MAX_TEXT_CHARS
MAX_REASON_CHARS = problems.MAX_REASON_CHARS
MAX_NOTE_CHARS = problems.MAX_NOTE_CHARS
MAX_RANK = problems.MAX_RANK
MAX_ANSWERS = 20
CODE = re.compile(r"O-([1-9][0-9]{0,8})")
REF = r"^O-[1-9][0-9]{0,8}$"
ANSWER = re.compile(r"(?:([a-z0-9][a-z0-9-]{0,99})/)?(P-[1-9][0-9]{0,8})")
FIELDS = (
    "statement",
    "beneficiary",
    "leverage",
    "window_until",
    "window_note",
    "answers",
    "metric",
    "rank",
    "owner",
    "status",
    "close_reason",
)
TEXTS = ("statement", "beneficiary", "leverage")
CLEARABLE = ("window_until", "window_note", "metric", "close_reason")

OPPORTUNITY_SIGNALS = (
    "wish",
    "external_demand",
    "window",
    "reusable_asset",
    "pull",
    "intro",
    "idle_capacity",
)
SIGNALS = problems.SIGNALS + OPPORTUNITY_SIGNALS
MAX_EVIDENCE = problems.MAX_EVIDENCE
MAX_PROPOSED_EVIDENCE = problems.MAX_PROPOSED_EVIDENCE


def code(number: int) -> str:
    return f"O-{number}"


def number_of(ref: str) -> int | None:
    found = CODE.fullmatch(ref)
    return int(found[1]) if found else None


def answer_of(text: str) -> tuple[str | None, int] | None:
    found = ANSWER.fullmatch(text.strip())
    return (found[1], int(found[2][2:])) if found else None


def answer_text(project: str | None, number: int) -> str:
    return problems.code(number) if project is None else f"{project}/{problems.code(number)}"


def changed(before: Mapping, after: Mapping) -> list[str]:
    return [name for name in FIELDS if before.get(name) != after.get(name)]


def status_text(opportunity: Mapping) -> str:
    return opportunity["status"] + (f" ({opportunity['close_reason']})" if opportunity.get("close_reason") else "")


def window_text(opportunity: Mapping) -> str:
    until, note = opportunity.get("window_until"), opportunity.get("window_note")
    if not until and not note:
        return "no window"
    return " ".join(part for part in (f"until {until}" if until else "", f"({note})" if note else "") if part)
