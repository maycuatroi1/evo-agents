"""The night shift: the charter, the window or pacing of its schedule, the caps of each run it queues, its cost and
its circuit breaker. Pure functions, standard library only; docs/curator.md has the design."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal, get_args

ScheduleKind = Literal["night_shift"]
SCHEDULE_KINDS: tuple[str, ...] = get_args(ScheduleKind)
Tier = Literal[0, 1, 2, 3]
TIERS: tuple[int, ...] = get_args(Tier)
AutoMergeTier = Tier
AUTO_MERGE_TIERS = TIERS
Answerer = Literal["owner", "agent"]
ANSWERERS: tuple[str, ...] = get_args(Answerer)
DEFAULT_RUNTIME = "claude-code"

TIME_OF_DAY = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
TIME_ZONE = r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$"
GOAL_ID = r"^[a-z0-9][a-z0-9-]{0,63}$"
MAX_TIME_ZONE_CHARS = 64
MAX_GOALS = 20
MAX_GOAL_CHARS = 2000
MAX_NIGHT_PLANS = 50
MAX_PROTECTED_PATHS = 200
MAX_PATH_CHARS = 500
MAX_HIDDEN_CHECKS = 50
MAX_CHECK_CHARS = 2000
MAX_ENV_SECRETS = 20
MAX_READ_GIT_SECRETS = 20
MAX_CHARTER_BYTES = 64 * 1024

MAX_NIGHT_BUDGET_USD = 1000.0
MAX_PERIOD_BUDGET_USD = 7 * MAX_NIGHT_BUDGET_USD
PacingPeriod = Literal["day", "week"]
PACING_PERIODS: tuple[str, ...] = get_args(PacingPeriod)
PACING_MARGIN = 0.1
MIN_RUN_USD = 0.01
RUN_MINUTES = (10, 720)
MAX_TURNS = 10_000
MAX_RUNS_PER_NIGHT = 100
MAX_DECISIONS_PER_DAY = 100
MAX_REVIEW_DAYS = 30
CIRCUIT_BREAKER = (1, 10)
INFRA_CAUSES = (
    "account_auth",
    "account_disabled",
    "rate_limit",
    "network",
    "hub_5xx",
    "worker_stopped",
    "lease_lost",
    "runtime",
    "missing_tool",
    "remote_unavailable",
)
# a remote no worker reaches is held off by the hub's outage of it, not by this breaker
REMOTE_CAUSES = ("remote_unavailable",)
UNSTARTED_CAUSES = ("checkout",)
ENVIRONMENT_RUN_CAUSES = (
    *INFRA_CAUSES,
    *UNSTARTED_CAUSES,
    "credentials",
    "environment",
    "no_worker",
    "worker_revoked",
    "origin",
)
REVIEW_TRIGGER_NEW = (1, 1000)
REVIEW_TRIGGER_GAP_HOURS = (0, MAX_REVIEW_DAYS * 24)
REVIEW_TRIGGER_DAYS = (1, MAX_REVIEW_DAYS)
HUB_CAUSES = ("network", "hub_5xx")
HUB = "hub"
INFRA_BACKOFF_MINUTES = (
    15,
    30,
    60,
    240,
)
INFRA_PROBES_PER_DAY = 6
INFRA_BACKOFFS = (1, 10)
INFRA_BACKOFF_RANGE = (1, 24 * 60)
INFRA_PROBES = (1, 48)
INFRA_JITTER = 0.2
INFRA_LOOKBACK = timedelta(days=2)
PROBE_DAY = timedelta(days=1)
BUDGET_GRACE_SECONDS = 300
BRIEF_GRACE = timedelta(hours=3)
MAX_MISSED_BRIEFS = 7

CHARTER_META = ("project", "revision", "updated_by", "updated_at", "schedule_owner")
BUDGET_KEYS = ("max_usd", "max_turns", "max_seconds")
SPENT_KEYS = ("spent_usd", "spent_seconds")

_TIME = re.compile(TIME_OF_DAY)


def parse_time(text: str) -> time:
    if not isinstance(text, str) or not _TIME.match(text):
        raise ValueError(f"{text!r} is not a time of day as HH:MM, 00:00 to 23:59")
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))


def in_window(local: time, start: time, end: time) -> bool:
    if start < end:
        return start <= local < end
    return local >= start or local < end


def night_of(local_now: datetime, start: time) -> date:
    opened_today = local_now.time() >= start
    return local_now.date() if opened_today else local_now.date() - timedelta(days=1)


def window_state(local_now: datetime, start: str, end: str) -> tuple[bool, date]:
    opens, closes = parse_time(start), parse_time(end)
    return in_window(local_now.time(), opens, closes), night_of(local_now, opens)


def pacing_of(charter: Mapping | None) -> Mapping | None:
    found = charter.get("pacing") if isinstance(charter, Mapping) else None
    return found if isinstance(found, Mapping) else None


def zone_of(charter: Mapping | None) -> str:
    for key in ("window", "pacing"):
        found = charter.get(key) if isinstance(charter, Mapping) else None
        if isinstance(found, Mapping) and isinstance(found.get("timezone"), str) and found["timezone"]:
            return found["timezone"]
    return "UTC"


def period_budget(charter: Mapping) -> float:
    pacing = pacing_of(charter)
    found = _number(pacing.get("budget_usd")) if pacing is not None else _number(charter.get("night_budget_usd"))
    return found or 0.0


def period_of(local_now: datetime, period: str) -> date:
    day = local_now.date()
    return day - timedelta(days=day.weekday()) if period == "week" else day


def period_bounds(first: date, period: str) -> tuple[datetime, datetime]:
    start = datetime.combine(first, time())
    return start, start + timedelta(days=7 if period == "week" else 1)


def period_elapsed(local_now: datetime, period: str) -> float:
    start, end = period_bounds(period_of(local_now, period), period)
    return min(max((local_now - start) / (end - start), 0.0), 1.0)


def pace_line(budget: float, elapsed: float, margin: float = PACING_MARGIN) -> float:
    return budget * min(1.0, max(elapsed, 0.0) + margin)


def on_pace(spent: float, budget: float, elapsed: float, margin: float = PACING_MARGIN) -> bool:
    return spent <= pace_line(budget, elapsed, margin)


def quiet(local: time, quiet_hours: Mapping | None) -> bool:
    if not isinstance(quiet_hours, Mapping):
        return False
    return in_window(local, parse_time(quiet_hours["start"]), parse_time(quiet_hours["end"]))


def pacing_state(local_now: datetime, pacing: Mapping) -> tuple[bool, date]:
    return not quiet(local_now.time(), pacing.get("quiet_hours")), period_of(local_now, pacing["period"])


def shift_state(charter: Mapping, local_now: datetime) -> tuple[bool, date]:
    pacing = pacing_of(charter)
    if pacing is not None:
        return pacing_state(local_now, pacing)
    window = charter["window"]
    return window_state(local_now, window["start"], window["end"])


def night_bounds(charter: Mapping, night: date) -> tuple[datetime, datetime]:
    pacing = pacing_of(charter)
    if pacing is not None:
        return period_bounds(night, pacing["period"])
    opens = parse_time(charter["window"]["start"])
    return datetime.combine(night, opens), datetime.combine(night + timedelta(days=1), opens)


def brief_night(charter: Mapping, local_now: datetime) -> tuple[bool, date]:
    pacing = pacing_of(charter)
    if pacing is None:
        return shift_state(charter, local_now)
    inside, _ = pacing_state(local_now, pacing)
    return inside, period_of(local_now - timedelta(days=1), pacing["period"])


def brief_due(local_now: datetime, brief_at: str) -> bool:
    opens = datetime.combine(local_now.date(), parse_time(brief_at))
    return opens <= local_now < opens + BRIEF_GRACE


def brief_late(local_now: datetime, brief_at: str) -> bool:
    return datetime.combine(local_now.date(), parse_time(brief_at)) + BRIEF_GRACE <= local_now


def missed_days(last: date | None, today: date) -> list[date]:
    if last is None:
        return []
    first = max(last + timedelta(days=1), today - timedelta(days=MAX_MISSED_BRIEFS))
    return [first + timedelta(days=offset) for offset in range((today - first).days)]


def review_trigger_of(charter: Mapping | None) -> Mapping | None:
    settings = charter.get("review") if isinstance(charter, Mapping) else None
    found = settings.get("trigger") if isinstance(settings, Mapping) else None
    return found if isinstance(found, Mapping) else None


def is_agents(cause: str | None) -> bool:
    return cause not in ENVIRONMENT_RUN_CAUSES


def review_wait(trigger: Mapping, last: datetime | None, now: datetime) -> str:
    if last is None:
        return "first"
    gone = now - last
    if gone >= timedelta(days=int(trigger["max_gap_days"])):
        return "max_gap"
    if gone < timedelta(hours=int(trigger["min_gap_hours"])):
        return "gap"
    return "count"


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def failed_in_a_row(bad: list[bool]) -> int:
    count = 0
    for failed in reversed(bad):
        if not failed:
            break
        count += 1
    return count


def is_infra(cause: str | None) -> bool:
    return cause in INFRA_CAUSES


def breaks_nothing(cause: str | None) -> bool:
    return cause in INFRA_CAUSES or cause in UNSTARTED_CAUSES


def dependency_of(cause: str | None, runtime: str) -> str | None:
    if not is_infra(cause) or cause in REMOTE_CAUSES:
        return None
    return HUB if cause in HUB_CAUSES else f"runtime:{runtime}"


def infra_settings(charter: Mapping | None) -> tuple[tuple[int, ...], int]:
    breaker = (charter or {}).get("circuit_breaker") if isinstance(charter, Mapping) else None
    infra = breaker.get("infra") if isinstance(breaker, Mapping) else None
    infra = infra if isinstance(infra, Mapping) else {}
    found = infra.get("backoff_minutes")
    steps = (
        tuple(found)
        if isinstance(found, list)
        and found
        and all(isinstance(m, int) and not isinstance(m, bool) and m > 0 for m in found)
        else INFRA_BACKOFF_MINUTES
    )
    most = infra.get("max_probes_per_day")
    most = most if isinstance(most, int) and not isinstance(most, bool) and most >= 1 else INFRA_PROBES_PER_DAY
    return steps, most


def backoff(failures: int, steps: tuple[int, ...], key: str) -> timedelta:
    minutes = steps[min(max(failures, 1), len(steps)) - 1]
    share = int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big") / 2**32
    return timedelta(minutes=minutes * (1 - INFRA_JITTER + 2 * INFRA_JITTER * share))


@dataclass(frozen=True)
class Ended:
    run_id: int
    queued_at: datetime
    finished_at: datetime
    runtime: str
    failed: bool
    cause: str | None


@dataclass(frozen=True)
class Outage:
    dependency: str
    cause: str
    failures: int
    since: datetime
    last_run_id: int
    retry_at: datetime
    probes: int
    exhausted: bool

    def held(self, now: datetime) -> bool:
        return now < self.retry_at


def outages(ended: list[Ended], now: datetime, steps: tuple[int, ...], most: int, key: str = "") -> dict[str, Outage]:
    rows: dict[str, list[Ended]] = {}
    for run in sorted(ended, key=lambda r: (r.finished_at, r.run_id)):
        if run.failed and run.cause in REMOTE_CAUSES:
            continue
        dependency = dependency_of(run.cause, run.runtime) if run.failed else None
        if dependency is None:
            rows.pop(HUB, None)
            rows.pop(f"runtime:{run.runtime}", None)
            continue
        rows.setdefault(dependency, []).append(run)
    found = {}
    for dependency, failed in rows.items():
        last = failed[-1]
        recent = sorted(run.queued_at for run in failed[1:] if run.queued_at > now - PROBE_DAY)
        retry_at = last.finished_at + backoff(len(failed), steps, f"{key}:{dependency}:{last.run_id}")
        exhausted = len(recent) >= most
        if exhausted:
            retry_at = max(retry_at, recent[len(recent) - most] + PROBE_DAY)
        found[dependency] = Outage(
            dependency=dependency,
            cause=last.cause or "",
            failures=len(failed),
            since=failed[0].finished_at,
            last_run_id=last.run_id,
            retry_at=retry_at,
            probes=len(recent),
            exhausted=exhausted,
        )
    return found


def kind_runtimes(charter: Mapping, kind: str) -> tuple[str, ...]:

    def role(name: str) -> str:
        found = charter.get(name) if isinstance(charter.get(name), Mapping) else {}
        return found.get("runtime") or DEFAULT_RUNTIME

    if kind in ("review", "history"):
        return (role("reviewer"),)
    if kind in ("plan", "replay", "evolve"):
        return (role("builder"),)
    if kind == "probe":
        models = (charter.get("probes") or {}).get("models") or []
        named = [item.get("runtime") or DEFAULT_RUNTIME for item in models if isinstance(item, Mapping)]
        return tuple(dict.fromkeys(named)) or (role("builder"),)
    return ()


def run_cost(usage) -> float:
    if not isinstance(usage, Mapping):
        return 0.0
    for key in ("total_cost_usd", "cost"):
        found = _number(usage.get(key))
        if found is not None:
            return max(found, 0.0)
    return 0.0


def budget_of(run: Mapping) -> dict | None:
    found = run.get("budget") if isinstance(run, Mapping) else None
    if not isinstance(found, Mapping):
        return None
    numbers = {key: _number(found.get(key)) for key in (*BUDGET_KEYS, *SPENT_KEYS)}
    if all(numbers[key] is None for key in BUDGET_KEYS):
        return None
    return numbers


def usd_left(budget: Mapping, spent_usd: float) -> float | None:
    cap = budget.get("max_usd")
    if cap is None:
        return None
    return round(max(cap - max(spent_usd, 0.0), MIN_RUN_USD), 4)


def seconds_left(budget: Mapping, spent_seconds: float) -> float | None:
    cap = budget.get("max_seconds")
    if cap is None:
        return None
    return max(cap - max(spent_seconds, 0.0), 0.0)


def money(amount: float) -> str:
    return f"${amount:.2f}" if amount >= 0.01 or amount == 0 else f"${amount:.4f}"
