"""The schedule of a cron job (docs/hub.md, Cron jobs): its five cron fields, its IANA time zone and its next fire.

The one helper of the hub for them, read by the routes of cron jobs and by the job that fires them."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AGENT_MINUTES = 15
COMMAND_MINUTES = 5
MIN_MINUTES = {"agent": AGENT_MINUTES, "plan": AGENT_MINUTES, "command": COMMAND_MINUTES}
FIELDS = 5
SAMPLE = 2000
RANDOM_FIELD = re.compile(r"^r(\(\d+-\d+\))?(/\d+)?$", re.IGNORECASE)
START = datetime(2024, 1, 1) - timedelta(minutes=1)  # a Monday of a leap year, so 00:00 of it is the first fire read


class CronRefused(ValueError):
    pass


def _cron(expr: str, start: datetime):
    from croniter import croniter

    return croniter(expr, start)


def check_cron(expr: str) -> str:
    from croniter import CroniterBadCronError, CroniterBadDateError, CroniterError

    fields = expr.split() if isinstance(expr, str) else []
    if len(fields) != FIELDS:
        raise CronRefused(
            f"cron {expr!r} is not five fields: write minute, hour, day of month, month and day of week, as "
            "'0 9 * * 1-5'"
        )
    if any(field.upper().startswith("H") or "@" in field for field in fields):
        raise CronRefused(f"cron {expr!r}: hashed fields (H) and aliases (@daily) are not taken; write the five fields")
    text = " ".join(fields)
    try:
        _cron(text, START).get_next(datetime)
    except CroniterBadDateError:
        raise CronRefused(f"cron {text!r} never fires: no date matches its day of month and month") from None
    except (CroniterBadCronError, CroniterError, ValueError, KeyError) as exc:
        raise CronRefused(f"cron {text!r} does not read: {exc}") from None
    return text


def is_random(expr: str) -> bool:
    return any(RANDOM_FIELD.match(field) for field in expr.split())


def zone(name: str) -> ZoneInfo:
    if not isinstance(name, str) or not name or name.startswith("/") or ".." in name:
        raise CronRefused(f"time zone {name!r} is not an IANA name such as Europe/Paris or UTC")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise CronRefused(f"time zone {name!r} is unknown: give an IANA name such as Europe/Paris or UTC") from None


def closest_minutes(expr: str) -> int:
    found = _cron(expr, START)
    last = found.get_next(datetime)
    closest: int | None = None
    for _ in range(SAMPLE - 1):
        try:
            at = found.get_next(datetime)
        except Exception:  # a cron of rare dates that runs out within croniter's search
            break
        gap = int((at - last).total_seconds() // 60)
        closest = gap if closest is None else min(closest, gap)
        if closest <= 1:
            break
        last = at
    return closest if closest is not None else 24 * 60 * 366


def check(expr: str, tz: str, kind: str) -> str:
    text = check_cron(expr)
    zone(tz)
    least = MIN_MINUTES[kind]
    closest = closest_minutes(text)
    if closest < least:
        what = (
            "runs a shell command"
            if kind == "command"
            else "sends an agent a message"
            if kind == "agent"
            else "runs a plan"
        )
        raise CronRefused(
            f"cron {text!r} fires {closest} minute{'s' if closest != 1 else ''} apart at its closest; a job that {what} "
            f"fires at most every {least} minutes"
        )
    return text


def next_fire(expr: str, tz: str, after: datetime | None = None) -> datetime:
    where = zone(tz)
    found = _cron(expr, (after or datetime.now(UTC)).astimezone(where))
    while True:
        at = found.get_next(datetime).astimezone(UTC)
        if at.astimezone(where).fold == 0:
            return at


def fires_between(expr: str, tz: str, after: datetime, until: datetime) -> list[datetime]:
    where = zone(tz)
    found = _cron(expr, after.astimezone(where))
    minutes: list[datetime] = []
    while True:
        at = found.get_next(datetime)
        if at.astimezone(UTC) > until:
            return minutes
        local = at.astimezone(UTC).astimezone(where)
        if local.fold == 0:
            minutes.append(at.astimezone(UTC).replace(second=0, microsecond=0))
