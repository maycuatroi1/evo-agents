"""The usage limit of an account, read from the error a Codex or opencode turn ends with."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from evo_agents.worker.runtimes.claude_events import RESET_STAMP, USAGE_LIMIT, unix_time

USAGE_CODES = re.compile(r"usage_limit_reached|usagelimitexceeded|usage_limit_exceeded", re.I)
EXHAUSTED = re.compile(r"(?<!rate )\blimit exhausted\b", re.I)
# A moment with no offset reads as UTC, so a run waits too long rather than wakes before the quota is back.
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
MAX_SPAN = timedelta(days=31)


def _time(value) -> str | None:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return unix_time(value)


def _after(seconds, now: datetime) -> str | None:
    if isinstance(value := seconds, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= MAX_SPAN.total_seconds():
        return None
    return (now + timedelta(seconds=value)).isoformat()


def span_of(text: str | None, now: datetime | None = None) -> str | None:
    found = SPAN.search(text or "")
    if found is None:
        return None
    seconds = sum(float(amount) * SECONDS[unit[0].lower()] for amount, unit in SPAN_PART.findall(found[1]))
    return _after(seconds, now or datetime.now(UTC))


def at_of(text: str | None, now: datetime | None = None) -> str | None:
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
    if not (coded or (text and (USAGE_LIMIT.search(text) or EXHAUSTED.search(text) or USAGE_CODES.search(text)))):
        return None
    stamp = RESET_STAMP.search(text or "")
    reset = (unix_time(int(stamp[1])) if stamp else None) or at_of(text, now) or resets_at or span_of(text, now)
    limit = {"status": "rejected", "resets_at": reset, "rate_limit_type": rate_limit_type}
    return {key: value for key, value in limit.items() if value is not None}


def limit_of_api_error(error, now: datetime | None = None) -> dict | None:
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
