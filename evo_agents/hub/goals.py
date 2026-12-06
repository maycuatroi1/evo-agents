"""The goals of a project as the hub models them: pure functions and constants, standard library only.

The api, the command line and the core plugin builder share them; ``evo_agents.hub.server.goals`` holds the routes."""

from __future__ import annotations

import re
from collections.abc import Mapping

STATUSES = ("active", "paused", "closed")
ACTIVE, PAUSED, CLOSED = STATUSES
CLOSE_REASONS = ("achieved", "dropped", "expired")
AGGREGATES = ("last", "mean", "sum", "count", "p50", "p90")
COMPARATORS = (">=", ">", "<=", "<")
DEFAULT_WINDOW_DAYS = 90
MAX_WINDOW_DAYS = 90
MAX_STATEMENT_CHARS = 2000
MAX_NOTE_CHARS = 1000
MAX_TENANT_CHARS = 100
MAX_RANK = 10_000
MAX_NUMBER = 999_999_999
ALIAS = r"^[a-z0-9][a-z0-9-]{0,63}$"
CODE = re.compile(r"G-([1-9][0-9]{0,8})")
REF = r"^(?:G-[1-9][0-9]{0,8}|[a-z0-9][a-z0-9-]{0,63})$"
FIELDS = (
    "statement",
    "metric",
    "deadline",
    "canvas",
    "problem",
    "opportunity",
    "srs_document",
    "srs_heading",
    "rank",
    "owner",
    "status",
    "close_reason",
)
CLEARABLE = (
    "metric",
    "deadline",
    "canvas",
    "problem",
    "opportunity",
    "srs_document",
    "srs_heading",
    "close_reason",
)
METRIC_FIELDS = ("key", "aggregate", "window_days", "comparator", "target", "tenant")


def code(number: int) -> str:
    return f"G-{number}"


def number_of(ref: str) -> int | None:
    found = CODE.fullmatch(ref)
    return int(found[1]) if found else None


def changed(before: Mapping, after: Mapping) -> list[str]:
    return [name for name in FIELDS if before.get(name) != after.get(name)]


def _figure(value: float) -> str:
    return f"{value:g}"


def metric_text(metric: Mapping | None) -> str:
    if not metric:
        return "no metric"
    days = metric.get("window_days") or DEFAULT_WINDOW_DAYS
    text = (
        f"{metric.get('key')} {metric.get('aggregate')} over {days} days {metric.get('comparator')} "
        f"{_figure(float(metric.get('target') or 0))}"
    )
    return text + (f" for tenant {metric['tenant']}" if metric.get("tenant") else "")


def curator_line(goal: Mapping) -> dict:
    ref = goal["code"] + (f" ({goal['alias']})" if goal.get("alias") else "")
    what = " ".join(str(goal["statement"]).split())
    if goal.get("metric"):
        what += f"; reached when {metric_text(goal['metric'])}"
    if goal.get("deadline"):
        what += f"; by {goal['deadline']}"
    if goal.get("canvas"):
        what += f"; drives canvas {goal['canvas']}"
    if goal.get("problem"):
        what += f"; answers problem {goal['problem']}"
    if goal.get("opportunity"):
        what += f"; answers opportunity {goal['opportunity']}"
    if goal.get("srs_document"):
        what += f"; delivers the use cases of SRS document {goal['srs_document']}"
    return {"id": ref, "what": what}
