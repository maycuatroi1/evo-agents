"""The reads of an access check (``service.access_check``): the worker a member names and the dispatcher's GitHub id;
it writes nothing."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.runs.service.worker_fit import shared_in
from evo_agents.hub.tables import core as tables


async def worker_named(conn: AsyncConnection, user_id: int, project_id: int, name: str) -> int | None:
    w = tables.workers
    query = (
        select(w.c.id)
        .where(w.c.name == name, (w.c.owner_id == user_id) | shared_in(project_id, user_id))
        .order_by((w.c.owner_id == user_id).desc(), w.c.revoked_at.is_not(None), w.c.id)
        .limit(1)
    )
    return (await conn.execute(query)).scalar_one_or_none()


async def github_id(conn: AsyncConnection, user_id: int) -> int | None:
    u = tables.users
    return (await conn.execute(select(u.c.github_id).where(u.c.id == user_id))).scalar_one_or_none()
