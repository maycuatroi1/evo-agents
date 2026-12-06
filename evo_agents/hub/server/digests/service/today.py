"""The daily summary push of Today to members who are away."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import bus, jobs
from evo_agents.hub.config.core import DEFAULT_WEB_TIME_ZONE
from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.digests.repository import today as repository
from evo_agents.hub.server.push.models import FALLBACK_ZONE
from evo_agents.hub.server.push.service import tiers as push_tiers
from evo_agents.hub.server.runs.models.today import Today
from evo_agents.hub.server.runs.service.today import compute
from evo_agents.hub.server.security import MACHINE, Principal

log = logging.getLogger(__name__)


async def _local_now(conn: AsyncConnection, zone: str | None, now: datetime, config, zones: dict) -> datetime:
    name = zone or getattr(config, "web_time_zone", None) or DEFAULT_WEB_TIME_ZONE
    if name not in zones:
        known = name
        if not await push_tiers.time_zone_known(conn, name):
            log.warning("summary push in a time zone Postgres does not know", extra={"zone": name})
            known = FALLBACK_ZONE
        zones[name] = await repository.local_time(conn, known, now)
    return zones[name]


async def _push(conn: AsyncConnection, user_id: int, found: Today) -> int:
    details = {"items": len(found.items), "needs_you": found.needs_you_count, "caught_up": found.caught_up}
    notification_id = await repository.pushed(conn, user_id, found.summary, details)
    await bus.soon(jobs.DELIVER_NOTIFICATIONS, conn)
    return notification_id


async def _digest(conn: AsyncConnection, row, now: datetime, config, zones: dict) -> str:
    local_now = await _local_now(conn, row.time_zone, now, config, zones)
    if not curator.brief_due(local_now, row.digest_at):
        return "not_due"
    day = local_now.date()
    if row.digest_on == day or not await repository.claim(conn, row.id, day):
        return "sent"
    member = Principal(user_id=row.id, login=row.login, admin=False, token_id=0, kind=MACHINE, token_hash="")
    wait = timedelta(seconds=getattr(config, "decision_wait_seconds", None) or runs.DECISION_WAIT_SECONDS)
    found = await compute(conn, member, wait, now=now)
    if not found.items:
        return "caught_up"
    notification_id = await _push(conn, row.id, found)
    log.info(
        "summary push sent",
        extra={"login": row.login, "day": day.isoformat(), "items": len(found.items), "id": notification_id},
    )
    return "today"


async def send(engine: AsyncEngine, *, config=None, now: datetime | None = None) -> dict:
    async with engine.begin() as conn:
        if now is None:
            now = await repository.now(conn)
        found = await repository.candidates(conn, now)
    outcomes: Counter = Counter()
    zones: dict[str, datetime] = {}
    for row in found:
        try:
            async with engine.begin() as conn:
                outcomes[await _digest(conn, row, now, config, zones)] += 1
        except Exception:
            log.exception("a summary push failed", extra={"login": row.login})
            outcomes["failed"] += 1
    return dict(sorted(outcomes.items()))
