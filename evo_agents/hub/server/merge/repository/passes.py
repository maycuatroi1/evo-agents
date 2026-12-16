"""The queries of an admin's pass of a hold of the hub's merge queue in the ledger of its merge request, and of the
notice of a hold that waits for one (``service.passes``)."""

from __future__ import annotations

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.merge.models.passes import NOTICE, PERSON, Pass
from evo_agents.hub.tables import core as tables


async def standing(conn: AsyncConnection, row_id: int, gate: int) -> Pass | None:
    e = tables.merge_events
    query = (
        select(e.c.id, e.c.sha, e.c.reason, e.c.detail)
        .where(
            e.c.queue_id == row_id,
            e.c.kind == "gate",
            e.c.gate == gate,
            e.c.passed.is_(True),
            e.c.detail.has_key(PERSON),
        )
        .order_by(e.c.id.desc())
        .limit(1)
    )
    found = (await conn.execute(query)).first()
    if found is None:
        return None
    later = exists().where(e.c.queue_id == row_id, e.c.kind == "head", e.c.id > found.id)
    if (await conn.execute(select(later))).scalar_one():
        return None
    return Pass(found.id, found.sha, str(found.detail.get(PERSON)), found.reason or "")


async def told(conn: AsyncConnection, project_id: int, held: dict) -> bool:
    n = tables.notifications
    query = select(n.c.id).where(n.c.project_id == project_id, n.c.notice_kind == NOTICE, n.c.details.contains(held))
    return (await conn.execute(query.limit(1))).first() is not None


async def read_held(conn: AsyncConnection, project_id: int, queue_id: int) -> None:
    n = tables.notifications
    told_of = (
        (n.c.project_id == project_id) & (n.c.notice_kind == NOTICE) & n.c.details.contains({"queue_id": queue_id})
    )
    await conn.execute(update(n).values(read_at=func.now()).where(told_of, n.c.read_at.is_(None)))
