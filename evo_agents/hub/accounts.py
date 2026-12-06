"""Accounts and how a run picks one: the rules both ends of ``evo-agents hub account`` share, and the pick itself.

Standard library only, so the command line reads the bounds without the server (docs/credentials.md, Accounts)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args

from evo_agents.infra.times import instant

QUOTA_PACING = "quota-pacing"
STRATEGIES = ("round-robin", "weighted-round-robin", "fill-first", QUOTA_PACING)
Strategy = Literal["round-robin", "weighted-round-robin", "fill-first", "quota-pacing"]
assert get_args(Strategy) == STRATEGIES
DEFAULT_STRATEGY = "round-robin"
MIN_COOLDOWN_SECONDS = 60
MAX_COOLDOWN_SECONDS = 7 * 24 * 3600
DEFAULT_COOLDOWN_SECONDS = 3600
MAX_FAILOVERS = 20
DEFAULT_MAX_FAILOVERS = 3
MAX_WEIGHT = 1000
MAX_PRIORITY = 1000
DEFAULT_WEIGHT = 1
DEFAULT_PRIORITY = 0
STRIDE = 1_000_000.0
RENEW_WITHIN_DAYS = 30
DEFAULT_HARD_RESERVE_PCT = 10
DEFAULT_FIVE_HOUR_CEILING_PCT = 90
MAX_PCT = 100
FIVE_HOUR, SEVEN_DAY = "five_hour", "seven_day"
WEEK_HOURS = 7 * 24.0

DEFAULT_POLICY = {
    "strategy": DEFAULT_STRATEGY,
    "cooldown_seconds": DEFAULT_COOLDOWN_SECONDS,
    "failover": True,
    "max_failovers": DEFAULT_MAX_FAILOVERS,
    "hard_reserve_pct": DEFAULT_HARD_RESERVE_PCT,
    "five_hour_ceiling_pct": DEFAULT_FIVE_HOUR_CEILING_PCT,
}

CHOICES = ("manual", "worker", "charter", "pool", "cooling", "shared")
ACCOUNT_STATES = ("ready", "cooling", "paused", "expired", "needs-relogin")


@dataclass(frozen=True)
class Window:
    used: float
    resets_at: datetime | None = None


@dataclass(frozen=True)
class Pacing:
    hard_reserve_pct: int = DEFAULT_HARD_RESERVE_PCT
    five_hour_ceiling_pct: int = DEFAULT_FIVE_HOUR_CEILING_PCT


@dataclass(frozen=True)
class Candidate:
    id: int
    name: str
    weight: int = DEFAULT_WEIGHT
    priority: int = DEFAULT_PRIORITY
    rotation: float = 0.0
    five_hour: Window | None = None
    seven_day: Window | None = None


def _moment(value) -> datetime | None:
    return instant(value, UTC)


def window_of(usage, name: str) -> Window | None:
    if not isinstance(usage, dict):
        return None
    windows = usage.get("windows")
    windows = windows if isinstance(windows, dict) else {}
    found = windows.get(name)
    limited = usage.get("status") == "rejected" and usage.get("rate_limit_type") == name
    if not isinstance(found, dict) and not limited:
        return None
    found = found if isinstance(found, dict) else {}
    share = found.get("utilization")
    used = float(share) if isinstance(share, int | float) and not isinstance(share, bool) else 0.0
    if limited:
        used = 1.0
    resets_at = _moment(found.get("resets_at") or (usage.get("resets_at") if limited else None))
    return Window(min(max(used, 0.0), 1.0), resets_at)


def used_now(window: Window | None, now: datetime) -> float:
    if window is None or (window.resets_at is not None and window.resets_at <= now):
        return 0.0
    return window.used


def weekly_pace(candidate: Candidate, now: datetime) -> float:
    window = candidate.seven_day
    left = 1.0 - used_now(window, now)
    if window is None or window.resets_at is None or window.resets_at <= now:
        return left / WEEK_HOURS
    hours = max((window.resets_at - now) / timedelta(hours=1), 1 / 60)
    return left / hours


def paced(candidates: list[Candidate], pacing: Pacing, now: datetime) -> list[Candidate]:
    ceiling = pacing.five_hour_ceiling_pct / MAX_PCT
    cool = [c for c in candidates if used_now(c.five_hour, now) < ceiling] or list(candidates)
    reserve = pacing.hard_reserve_pct / MAX_PCT
    spare = [c for c in cool if 1.0 - used_now(c.seven_day, now) > reserve] or cool
    return sorted(spare, key=lambda c: (-weekly_pace(c, now), used_now(c.five_hour, now)))


def _stride(candidate: Candidate, strategy: str) -> float:
    return STRIDE / candidate.weight if strategy == "weighted-round-robin" else STRIDE


def usable(candidates: list[Candidate], strategy: str) -> list[Candidate]:
    if strategy == "weighted-round-robin":
        return [candidate for candidate in candidates if candidate.weight > 0]
    return list(candidates)


def pick(
    candidates: list[Candidate], strategy: str, pacing: Pacing | None = None, now: datetime | None = None
) -> tuple[Candidate, float] | None:
    pool = usable(candidates, strategy)
    if not pool:
        return None
    if strategy == QUOTA_PACING:
        now = now or datetime.now(UTC)
        ranked = paced(pool, pacing or Pacing(), now)
        best = weekly_pace(ranked[0], now)
        pool = [c for c in ranked if abs(weekly_pace(c, now) - best) < 1e-12]
    if strategy == "fill-first":
        chosen = min(pool, key=lambda candidate: (candidate.priority, candidate.name))
        return chosen, chosen.rotation
    floor = max(candidate.rotation for candidate in pool) - max(_stride(candidate, strategy) for candidate in pool)

    def turn(candidate: Candidate) -> float:
        return max(candidate.rotation, floor)

    chosen = min(pool, key=lambda candidate: (turn(candidate), candidate.priority, candidate.name))
    return chosen, turn(chosen) + _stride(chosen, strategy)


def account_state(paused_at: datetime | None, cooldown_until: datetime | None, expires_at, now: datetime) -> str:
    if expires_at is not None and expires_at <= now:
        return "expired"
    if paused_at is not None:
        return "paused"
    if cooldown_until is not None and cooldown_until > now:
        return "cooling"
    return "ready"
