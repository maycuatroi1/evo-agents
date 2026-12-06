"""Turns a project's Loop on and off in the transaction of the policy revision that sets ``loop.enabled``."""

from __future__ import annotations

import logging

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import loop_jobs
from evo_agents.hub.server.loop import srs_ledger
from evo_agents.hub.server.loop.model import CANCELLED, CANCELLED_EVENT, FINISHED
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)


async def enabled(conn: AsyncConnection, project_id: int, *, lock: bool = False) -> bool:
    s = tables.loop_states
    query = select(s.c.enabled).where(s.c.project_id == project_id)
    return bool(await conn.scalar(query.with_for_update() if lock else query))


async def cancel(
    conn: AsyncConnection, project_id: int, reason: str, item_ids: list[int] | None = None, **detail
) -> list[int]:
    i, e = tables.loop_items, tables.loop_item_events
    values = {"state": CANCELLED, "reason": reason, "updated_at": func.now(), "finished_at": func.now()}
    query = update(i).where(i.c.project_id == project_id, i.c.state.not_in(FINISHED)).values(values)
    if item_ids is not None:
        query = query.where(i.c.id.in_(item_ids))
    ids = list(await conn.scalars(query.returning(i.c.id)))
    if ids:
        rows = [{"item_id": item_id, "kind": CANCELLED_EVENT, "state": CANCELLED, "reason": reason} for item_id in ids]
        await conn.execute(insert(e).values([{**row, "detail": dict(detail)} for row in rows]))
    return ids


async def cancel_open(conn: AsyncConnection, project_id: int, reason: str, **detail) -> int:
    return len(await cancel(conn, project_id, reason, **detail))


async def policy_written(conn: AsyncConnection, project_id: int, on: bool) -> None:
    if await enabled(conn, project_id, lock=True) == on:
        return
    s, h = tables.loop_states, tables.hub_events
    if on:
        newest = select(func.coalesce(func.max(h.c.id), 0)).where(h.c.project_id == project_id).scalar_subquery()
        values = {"enabled": True, "enabled_at": func.now(), "cursor": newest, "updated_at": func.now()}
        upsert = pg_insert(s).values(project_id=project_id, **values)
        await conn.execute(upsert.on_conflict_do_update(index_elements=[s.c.project_id], set_=values))
        await loop_jobs.defer_tick(conn, project_id)
        log.info("loop on", extra={"project_id": project_id})
        return
    await conn.execute(update(s).where(s.c.project_id == project_id).values(enabled=False, updated_at=func.now()))
    cancelled = await cancel_open(conn, project_id, "loop_off")
    await srs_ledger.sync(conn, project_id)
    log.info("loop off", extra={"project_id": project_id, "cancelled": cancelled})


__all__ = ["cancel", "cancel_open", "enabled", "policy_written"]
