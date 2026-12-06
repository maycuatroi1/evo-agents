"""The problems of a project as the hub models them: pure functions and constants shared by the api, the command
line and the core plugin builder. ``evo_agents.hub.server.problems`` holds the routes and the writes."""

from __future__ import annotations

import re
from collections.abc import Mapping

from evo_agents.hub import goals

STATUSES = ("open", "solved", "dropped")
OPEN, SOLVED, DROPPED = STATUSES
CLOSED = (SOLVED, DROPPED)
MAX_STATEMENT_CHARS = 2000
MAX_TEXT_CHARS = 2000
MAX_REASON_CHARS = 1000
MAX_NOTE_CHARS = 1000
MAX_RANK = 10_000
AGGREGATES = goals.AGGREGATES
DEFAULT_WINDOW_DAYS = goals.DEFAULT_WINDOW_DAYS
MAX_WINDOW_DAYS = goals.MAX_WINDOW_DAYS
MAX_TENANT_CHARS = goals.MAX_TENANT_CHARS
CODE = re.compile(r"P-([1-9][0-9]{0,8})")
REF = r"^P-[1-9][0-9]{0,8}$"
EVIDENCE_REF = r"^E-[1-9][0-9]{0,8}$"
FIELDS = ("statement", "who", "when", "workaround", "metric", "rank", "owner", "status", "close_reason")
TEXTS = ("statement", "who", "when", "workaround")
CLEARABLE = ("metric", "close_reason")
METRIC_FIELDS = ("key", "aggregate", "window_days", "tenant")

SOURCE_KINDS = ("hub_chat", "messenger", "chat_fpt", "email", "file", "harness", "other")
SIGNALS = (
    "complaint",
    "workaround",
    "repeated_request",
    "blocker",
    "commitment",
    "proposed_solution",
    "contradiction",
    "decision_without_reason",
)
EVIDENCE_LABELS = ("public", "internal")  # a line labelled personal stays on the member's machine
MAX_EXCERPT_CHARS = 300
MAX_URI_CHARS = 2000
MAX_LOCATOR_CHARS = 500
MAX_SPEAKER_CHARS = 200
MAX_EVIDENCE = 200
MAX_PROPOSED_EVIDENCE = 20
EVIDENCE_FIELDS = ("source_kind", "source_uri", "locator", "speaker", "excerpt", "signal", "label")


def code(number: int) -> str:
    return f"P-{number}"


def number_of(ref: str) -> int | None:
    found = CODE.fullmatch(ref)
    return int(found[1]) if found else None


def changed(before: Mapping, after: Mapping) -> list[str]:
    return [name for name in FIELDS if before.get(name) != after.get(name)]


def metric_text(metric: Mapping | None) -> str:
    if not metric:
        return "no metric"
    days = metric.get("window_days") or DEFAULT_WINDOW_DAYS
    text = f"{metric.get('key')} {metric.get('aggregate')} over {days} days"
    return text + (f" for tenant {metric['tenant']}" if metric.get("tenant") else "")


def status_text(problem: Mapping) -> str:
    return problem["status"] + (f" ({problem['close_reason']})" if problem.get("close_reason") else "")


def evidence_code(number: int) -> str:
    return f"E-{number}"


def sources_of(lines) -> int:
    return len({(line["source_kind"], line["source_uri"]) for line in lines})
