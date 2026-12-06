"""The usage windows of a model account that no run CLI reports: provider quota APIs (Z.ai, Kimi Code) and an
owner-given weekly budget, in the shape a run CLI reports (``docs/credentials.md``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from evo_agents.hub.accounts import FIVE_HOUR, SEVEN_DAY

ZAI_PROVIDER = "zai"
ZAI_QUOTA_PATH = "/api/monitor/usage/quota/limit"
ZAI_UNITS = {3: FIVE_HOUR, 6: SEVEN_DAY}
ZAI_NAMES = {"5_HOUR": FIVE_HOUR, "FIVE_HOUR": FIVE_HOUR, "WEEKLY": SEVEN_DAY, "WEEK": SEVEN_DAY, "7_DAY": SEVEN_DAY}
MONTHLY = "monthly"
KIMI_PROVIDER = "kimi-coding-apikey"
KIMI_QUOTA_PATH = "/coding/v1/usages"
KIMI_RATIOS = {"limit_5h": FIVE_HOUR, "limit_7d": SEVEN_DAY, "limit_month_total": MONTHLY}
KIMI_UNIT_MINUTES = {
    "TIME_UNIT_MINUTE": 1,
    "TIME_UNIT_HOUR": 60,
    "TIME_UNIT_DAY": 24 * 60,
    "TIME_UNIT_WEEK": 7 * 24 * 60,
}
KIMI_SPANS = {5 * 60: FIVE_HOUR, 7 * 24 * 60: SEVEN_DAY}
WEEK = timedelta(days=7)
MONDAY = datetime(2024, 1, 1, tzinfo=UTC)
MAX_PERCENT = 100.0


def _number(value) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _zai_window(limit: dict) -> str | None:
    unit = limit.get("unit")
    if isinstance(unit, int) and not isinstance(unit, bool):
        return ZAI_UNITS.get(unit)
    for key in ("unit", "type", "window"):
        value = limit.get(key)
        if isinstance(value, str) and value.upper() in ZAI_NAMES:
            return ZAI_NAMES[value.upper()]
    return None


def _zai_reset(limit: dict) -> str | None:
    ms = _number(limit.get("nextResetTime"))
    if ms is None or ms <= 0:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _zai_share(limit: dict) -> float | None:
    percent = _number(limit.get("percentage"))
    if percent is None:
        used, total = _number(limit.get("currentValue")), _number(limit.get("usage"))
        percent = used / total * MAX_PERCENT if used is not None and total else None
    return None if percent is None else min(max(percent / MAX_PERCENT, 0.0), 1.0)


def zai_windows(body) -> dict[str, dict]:
    data = body.get("data") if isinstance(body, dict) else None
    limits = data.get("limits") if isinstance(data, dict) else None
    windows: dict[str, dict] = {}
    for limit in limits if isinstance(limits, list) else []:
        name = _zai_window(limit) if isinstance(limit, dict) else None
        share = _zai_share(limit) if name else None
        if name is None or share is None:
            continue
        window: dict = {"utilization": share}
        reset = _zai_reset(limit)
        if reset is not None:
            window["resets_at"] = reset
        windows[name] = window
    return windows


def usage_of(windows: dict[str, dict]) -> dict:
    usage: dict = {"status": "allowed", "windows": windows}
    shares = [w["utilization"] for w in windows.values()]
    if shares:
        usage["utilization"] = max(shares)
    full = [(w.get("resets_at") or "", name) for name, w in windows.items() if w["utilization"] >= 1.0]
    if full:
        reset, name = max(full)
        usage |= {"status": "rejected", "rate_limit_type": name}
        if reset:
            usage["resets_at"] = reset
    return usage


def zai_usage(body) -> dict | None:
    windows = zai_windows(body)
    return usage_of(windows) if windows else None


def _amount(value) -> float | None:
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return _number(value)


def _instant(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def _window(share: float, reset) -> dict:
    window: dict = {"utilization": min(max(share, 0.0), 1.0)}
    resets_at = _instant(reset)
    if resets_at is not None:
        window["resets_at"] = resets_at
    return window


def _kimi_ratio(item) -> dict | None:
    ratio = _amount(item.get("used_ratio")) if isinstance(item, dict) else None
    return None if ratio is None else _window(ratio, item.get("reset_time") or item.get("resetTime"))


def _kimi_count(detail) -> dict | None:
    if not isinstance(detail, dict):
        return None
    limit = _amount(detail.get("limit"))
    if not limit or limit <= 0:
        return None
    used, remaining = _amount(detail.get("used")), _amount(detail.get("remaining"))
    if used is None:
        used = limit - remaining if remaining is not None else 0.0
    return _window(used / limit, detail.get("resetTime") or detail.get("reset_time"))


def _kimi_span(window) -> str | None:
    if not isinstance(window, dict):
        return None
    duration, unit = _amount(window.get("duration")), KIMI_UNIT_MINUTES.get(window.get("timeUnit"))
    return KIMI_SPANS.get(int(duration * unit)) if duration and unit else None


def kimi_windows(body) -> dict[str, dict]:
    if not isinstance(body, dict):
        return {}
    usages = body.get("usages")
    windows: dict[str, dict] = {}
    for key, name in KIMI_RATIOS.items():
        found = _kimi_ratio(usages.get(key)) if isinstance(usages, dict) else None
        if found is not None:
            windows[name] = found
    limits = body.get("limits")
    for item in limits if isinstance(limits, list) else []:
        name = _kimi_span(item.get("window")) if isinstance(item, dict) else None
        found = _kimi_count(item.get("detail")) if name and name not in windows else None
        if found is not None:
            windows[name] = found  # pyright: ignore[reportArgumentType]
    if SEVEN_DAY not in windows and (weekly := _kimi_count(body.get("usage"))) is not None:
        windows[SEVEN_DAY] = weekly
    return windows


def kimi_usage(body) -> dict | None:
    windows = kimi_windows(body)
    return usage_of(windows) if windows else None


@dataclass(frozen=True)
class QuotaApi:
    label: str
    path: str
    key_header: str
    usage: Callable[[object], dict | None]


QUOTA_APIS = {
    ZAI_PROVIDER: QuotaApi("Z.ai", ZAI_QUOTA_PATH, "authorization", zai_usage),
    KIMI_PROVIDER: QuotaApi("Kimi Code", KIMI_QUOTA_PATH, "x-api-key", kimi_usage),
}


def week_bounds(anchor: datetime | None, now: datetime) -> tuple[datetime, datetime]:
    anchor = anchor or MONDAY
    weeks = (now - anchor) // WEEK
    start = anchor + weeks * WEEK
    return start, start + WEEK


def budget_window(cost_usd: float, budget_usd: float, end: datetime) -> dict:
    share = min(max(cost_usd / budget_usd, 0.0), 1.0) if budget_usd > 0 else 1.0
    return {"utilization": round(share, 6), "resets_at": end.astimezone(UTC).isoformat()}


def with_budget(usage, window: dict) -> dict:
    kept = dict(usage) if isinstance(usage, dict) else {"status": "allowed"}
    given = kept.get("windows")
    windows: dict[str, dict] = dict(given) if isinstance(given, dict) else {}
    windows[SEVEN_DAY] = window
    merged = usage_of(windows)
    if kept.get("status") == "rejected" and merged["status"] != "rejected":
        return kept | {"windows": windows}
    return kept | merged
