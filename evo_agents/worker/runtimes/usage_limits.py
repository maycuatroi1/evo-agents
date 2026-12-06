"""The usage limit of an account, read from the error a runtime other than Claude Code ends its turn with: codex and
opencode put it in ``Outcome.limit`` as ``claude_events.limit_of_text`` does for Claude Code, ``{status: rejected}``
with ``resets_at`` (ISO 8601, UTC) when the error says when the limit resets, and ``rate_limit_type`` when it names the
window. ``runner.limits`` reports it to the hub, which moves the run to another account or has it wait for one.

An error reads as a usage limit when its text does (``claude_events.USAGE_LIMIT``, or EXHAUSTED: a provider's plan
whose weekly or monthly quota is spent), when it carries the code of one (USAGE_CODES: OpenAI's
``usage_limit_reached``, codex's ``usageLimitExceeded``), or when Anthropic's headers say the unified limit refused
it. Its reset is, first found: a unix time in the text (``|<seconds>``, as Claude Code writes it), a moment the text
names (RESET_AT, "will reset at 2026-12-07 19:56:07"), the body's ``resets_at`` or ``resets_in_seconds``, the header
``anthropic-ratelimit-unified-reset``, the header ``retry-after`` in seconds, or a span in the text such as "try again
in 2 days 3 hours 14 minutes". A request refused for its rate alone (a 429 the runtime retries) is no usage limit:
nothing here reads it as one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from evo_agents.worker.runtimes.claude_events import RESET_STAMP, USAGE_LIMIT, unix_time

USAGE_CODES = re.compile(r"usage_limit_reached|usagelimitexceeded|usage_limit_exceeded", re.I)
# The words of a provider's plan whose quota is spent: "Weekly/Monthly Limit Exhausted. Your limit will reset at
# 2026-12-07 19:56:07" (an opencode run of 2026-12-05); a rate limit exhausted is the request rate, no usage limit.
EXHAUSTED = re.compile(r"(?<!rate )\blimit exhausted\b", re.I)
# A reset the text names as a moment. A moment with no offset reads as UTC: a provider east of UTC then has the run
# wait longer than it needs, and never wakes it before the quota is back.
RESET_AT = re.compile(
    r"resets?\s+(?:at|on)\s+(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)"
    r"(?:\s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})\b)?",
    re.I,
)
SPAN = re.compile(
    r"(?:try again|resets?|available again)\s+in\s+((?:\d+(?:\.\d+)?\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|"
    r"seconds?|secs?|s)\b[\s,]*(?:and\s+)?)+)",
    re.I,
)
SPAN_PART = re.compile(r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", re.I)
SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
MAX_SPAN = timedelta(days=31)  # a span past this reads as nothing


def _time(value) -> str | None:
    """A unix time, as a number or its text, as ISO 8601 in UTC; None for anything else."""
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return unix_time(value)


def _after(seconds, now: datetime) -> str | None:
    """``now`` plus ``seconds`` (a number or its text), as ISO 8601; None for anything else or past MAX_SPAN."""
    if isinstance(value := seconds, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= MAX_SPAN.total_seconds():
        return None
    return (now + timedelta(seconds=value)).isoformat()


def span_of(text: str | None, now: datetime | None = None) -> str | None:
    """When a span the text names ("try again in 4 days 2 hours 5 minutes", "resets in 3h 20m") ends from ``now``, as
    ISO 8601; None when it names none."""
    found = SPAN.search(text or "")
    if found is None:
        return None
    seconds = sum(float(amount) * SECONDS[unit[0].lower()] for amount, unit in SPAN_PART.findall(found[1]))
    return _after(seconds, now or datetime.now(UTC))


def at_of(text: str | None, now: datetime | None = None) -> str | None:
    """The moment the text names as the reset ("will reset at 2026-12-07 19:56:07", "resets at 2026-12-07T11:56Z"),
    as ISO 8601 in UTC, with no offset read as UTC; None when it names none, or one past MAX_SPAN from ``now``."""
    found = RESET_AT.search(text or "")
    if found is None:
        return None
    offset = (found[2] or "").upper()
    if offset in ("", "Z", "UTC", "GMT"):
        offset = "+00:00"
    elif ":" not in offset:
        offset = f"{offset[:3]}:{offset[3:]}"
    try:
        moment = datetime.fromisoformat(f"{found[1].replace(' ', 'T')}{offset}")
    except ValueError:
        return None
    if moment - (now or datetime.now(UTC)) > MAX_SPAN:
        return None
    return moment.astimezone(UTC).isoformat()


def _body(value) -> dict:
    """A response's body as a JSON object: the object itself, or the text of one; empty for anything else."""
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            found = json.loads(value)
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}
    return {}


def limit_of(
    text: str | None,
    *,
    coded: bool = False,
    resets_at: str | None = None,
    rate_limit_type: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """The limit an error's ``text`` names, as the module says; ``coded`` when the runtime's error code says it is a
    usage limit whatever the text. ``resets_at`` is the reset the runtime gave apart from the text, which a unix time
    or a moment in the text comes before, and a span in the text after. None when it is no usage limit."""
    if not (coded or (text and (USAGE_LIMIT.search(text) or EXHAUSTED.search(text) or USAGE_CODES.search(text)))):
        return None
    stamp = RESET_STAMP.search(text or "")
    reset = (unix_time(int(stamp[1])) if stamp else None) or at_of(text, now) or resets_at or span_of(text, now)
    limit = {"status": "rejected", "resets_at": reset, "rate_limit_type": rate_limit_type}
    return {key: value for key, value in limit.items() if value is not None}


def limit_of_api_error(error, now: datetime | None = None) -> dict | None:
    """The limit an error of opencode names (``{"name": "APIError", "data": {"message", "statusCode",
    "responseHeaders", "responseBody"}}``), as the module says; None when it is no usage limit."""
    if not isinstance(error, Mapping):
        return limit_of(str(error) if error else None, now=now)
    data = error.get("data")
    data = data if isinstance(data, Mapping) else {}
    message = data.get("message") if isinstance(data.get("message"), str) else ""
    raw_body = data.get("responseBody")
    body = _body(raw_body)
    raw_inner = body.get("error")
    inner = raw_inner if isinstance(raw_inner, Mapping) else body
    headers = data.get("responseHeaders")
    headers = {str(k).lower(): v for k, v in headers.items()} if isinstance(headers, Mapping) else {}
    text = " ".join(part for part in (message, raw_body if isinstance(raw_body, str) else "") if part)
    code = " ".join(str(inner.get(key) or "") for key in ("type", "code"))
    coded = bool(USAGE_CODES.search(code)) or headers.get("anthropic-ratelimit-unified-status") == "rejected"
    now = now or datetime.now(UTC)
    resets_at = (
        _time(inner.get("resets_at"))
        or _after(inner.get("resets_in_seconds"), now)
        or _time(headers.get("anthropic-ratelimit-unified-reset"))
        or _after(headers.get("retry-after"), now)
    )
    return limit_of(text or str(error.get("name") or ""), coded=coded, resets_at=resets_at, now=now)
