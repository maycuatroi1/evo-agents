"""Notification tiers, quiet hours and the digest time that decide when a push is delivered."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.config.core import DEFAULT_WEB_TIME_ZONE
from evo_agents.hub.curator import core as curator
from evo_agents.hub.plugin.calls import core_registry
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.push import repository
from evo_agents.hub.server.push.models import (
    DEFAULT_INTERRUPTS,
    FALLBACK_ZONE,
    KINDS,
    RELEASED,
    Facts,
)
from evo_agents.hub.tables.areas.push import BRIEF, INTERRUPT, PUSH, TIERS

log = logging.getLogger(__name__)


def all_kinds() -> tuple[str, ...]:
    contributed = [item["name"] for _, item in core_registry().contributions("notice_kinds")]
    return tuple(dict.fromkeys([*KINDS, *contributed]))


def kind_of(kind: str, notice_kind: str | None) -> str:
    return notice_kind if kind == "notice" and notice_kind else kind


def kind_default(kind: str) -> str:
    return INTERRUPT if kind in DEFAULT_INTERRUPTS else BRIEF


def default_tier(facts: Facts) -> str:
    if facts.kind == "decision":
        return INTERRUPT if facts.asked_of_member else BRIEF
    if facts.kind == "run_failed":
        mine = facts.dispatched_by_member and facts.run_kind not in runs.CURATOR_KINDS
        return INTERRUPT if mine else BRIEF
    if facts.kind == "release":
        return BRIEF if facts.event == RELEASED else INTERRUPT
    if facts.kind in ("merge_paused", runs.MACHINE_STOPPED_NOTICE):
        return INTERRUPT
    return BRIEF


async def preferences(conn: AsyncConnection, user_id: int):
    return await repository.preferences(conn, user_id)


def chosen_tiers(row) -> dict[str, str]:
    found = row.tiers if row is not None and isinstance(row.tiers, dict) else {}
    kinds = set(all_kinds())
    return {kind: tier for kind, tier in found.items() if kind in kinds and tier in TIERS}


async def _facts(conn: AsyncConnection, kind: str, user_id: int, run_id, decision_id, details) -> Facts:
    if kind == "decision" and decision_id is not None:
        return Facts(kind, asked_of_member=await repository.asked_of(conn, decision_id) == user_id)
    if kind == "run_failed" and run_id is not None:
        row = await repository.run_dispatch(conn, run_id)
        if row is not None:
            return Facts(kind, dispatched_by_member=row.dispatched_by == user_id, run_kind=row.kind)
    event = details.get("event") if isinstance(details, dict) else None
    return Facts(kind, event=event if isinstance(event, str) else None)


async def interrupts(
    conn: AsyncConnection,
    *,
    user_id: int,
    kind: str,
    notice_kind: str | None = None,
    run_id: int | None = None,
    decision_id: int | None = None,
    details: dict | None = None,
) -> bool:
    key = kind_of(kind, notice_kind)
    chosen = chosen_tiers(await preferences(conn, user_id)).get(key)
    if chosen is not None:
        return chosen == INTERRUPT
    if key not in DEFAULT_INTERRUPTS:
        return False
    return default_tier(await _facts(conn, key, user_id, run_id, decision_id, details)) == INTERRUPT


async def time_zone_known(conn: AsyncConnection, name: str) -> bool:
    return await repository.time_zone_known(conn, name)


def quiet_channels(row) -> list[str] | None:
    found = row.quiet_channels if row is not None else None
    return [channel for channel in found if isinstance(channel, str)] if isinstance(found, list) else None


def quiet_on(row, channel: str) -> bool:
    chosen = quiet_channels(row)
    return chosen is None or channel in chosen


async def held_until(conn: AsyncConnection, *, user_id: int, config=None, channel: str = PUSH) -> datetime | None:
    row = await preferences(conn, user_id)
    if row is None or row.quiet_start is None or row.quiet_end is None or not quiet_on(row, channel):
        return None
    zone = row.time_zone or getattr(config, "web_time_zone", None) or DEFAULT_WEB_TIME_ZONE
    if not await time_zone_known(conn, zone):
        log.warning("quiet hours in a time zone Postgres does not know", extra={"user_id": user_id, "zone": zone})
        zone = FALLBACK_ZONE
    local_now = await repository.local_now(conn, zone)
    start, end = curator.parse_time(row.quiet_start), curator.parse_time(row.quiet_end)
    if not curator.in_window(local_now.time(), start, end):
        return None
    local_end = datetime.combine(local_now.date(), end)
    if local_end <= local_now:
        local_end += timedelta(days=1)
    return await repository.from_local(conn, zone, local_end)


async def closed(conn: AsyncConnection, decision_id: int | None) -> bool:
    if decision_id is None:
        return False
    state = await repository.decision_state(conn, decision_id)
    return state is not None and state != "open"


async def set_preferences(conn: AsyncConnection, user_id: int, values: dict) -> None:
    values = dict(values)
    if "tiers" in values:
        tiers = chosen_tiers(await preferences(conn, user_id))
        for kind, tier in values["tiers"].items():
            if tier is None:
                tiers.pop(kind, None)
            else:
                tiers[kind] = tier
        values["tiers"] = tiers
    if not values:
        return
    await repository.upsert_preferences(conn, user_id, values)
