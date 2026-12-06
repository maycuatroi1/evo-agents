"""The audience a reader of a project's graph holds, computed from the database at each read."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.chats.service.access import cleared_chats
from evo_agents.hub.server.chats.service.prompts import run_clearers
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables

CHAT_RUN = "chat"


async def person_audience(conn: AsyncConnection, user_id: int) -> frozenset[str]:
    g, p = tables.grants, tables.projects
    query = select(p.c.name, p.c.levels, g.c.max_level).join_from(g, p, p.c.id == g.c.project_id)
    found = set()
    for name, levels, max_level in await conn.execute(query.where(g.c.user_id == user_id)):
        levels = list(levels)
        if max_level in levels:
            found.update(f"grant:{name}:{level}" for level in levels[: levels.index(max_level) + 1])
    found.update(f"chat:{chat_id}" for chat_id in await cleared_chats(conn, user_id))
    return frozenset(found)


async def reader_audience(conn: AsyncConnection, user: Principal) -> frozenset[str]:
    scope = user.scope
    return await agent_audience(conn, user.user_id, scope.run_id if scope else None, scope.kind if scope else None)


async def agent_audience(conn: AsyncConnection, owner_id: int, run_id: int | None, kind: str | None) -> frozenset[str]:
    people = [owner_id]
    if run_id is not None and kind == CHAT_RUN:
        people = await run_clearers(conn, run_id) or people
    audiences = [await person_audience(conn, person) for person in people]
    return frozenset.intersection(*audiences)
