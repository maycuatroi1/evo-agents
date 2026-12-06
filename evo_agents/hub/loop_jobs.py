"""When the Loop of a project ticks (plan loop-engine, criterion a4): every 5 minutes, and on each of its events.

A tick is the job ``hub.loop_tick`` of one project, deferred with lock and queueing lock ``loop:<project id>``
(``jobs.loop_lock``): one tick of a project runs at a time, and at most one waits, which every event that comes
meanwhile joins. ``hub.loop_ticks`` queues one for each project whose Loop is on (loop_states.enabled), every 5
minutes; ``hub_events.record`` queues one in the transaction of each event of such a project (``on_event``), so the
tick exists exactly when the event does. A project whose Loop is off gets no tick at all, nor does an archived one
(``server.project_registry.routes.project_archive``), whose Loop counts as off.

The tick's code is the server's (``evo_agents.hub.server.loop.tick``); this module imports no server module, so
``hub_events`` and the worker's job list may import it (docs/structure.md, section Package boundaries).
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import jobs
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)


def _on():
    s, p = tables.loop_states, tables.projects
    return (
        select(s.c.project_id).join_from(s, p, p.c.id == s.c.project_id).where(s.c.enabled, p.c.archived_at.is_(None))
    )


async def is_on(conn: AsyncConnection, project_id: int) -> bool:
    return await conn.scalar(_on().where(tables.loop_states.c.project_id == project_id)) is not None


async def defer_tick(conn: AsyncConnection, project_id: int) -> int | None:
    key = jobs.loop_lock(project_id)
    return await jobs.JobQueue.in_transaction().defer(
        jobs.LOOP_TICK, lock=key, queueing_lock=key, connection=conn, project_id=project_id
    )


async def on_event(conn: AsyncConnection, project_id: int) -> int | None:
    if not await is_on(conn, project_id):
        return None
    return await defer_tick(conn, project_id)


async def queue_ticks(engine: AsyncEngine, manager) -> dict:
    async with engine.begin() as conn:
        projects = list(await conn.scalars(_on().order_by(tables.loop_states.c.project_id)))
    queue, queued = jobs.JobQueue(manager), 0
    for project_id in projects:
        key = jobs.loop_lock(project_id)
        if await queue.defer(jobs.LOOP_TICK, lock=key, queueing_lock=key, project_id=project_id) is not None:
            queued += 1
    log.info("loop ticks queued", extra={"projects": len(projects), "queued": queued})
    return {"projects": len(projects), "queued": queued}


__all__ = ["defer_tick", "is_on", "on_event", "queue_ticks"]
