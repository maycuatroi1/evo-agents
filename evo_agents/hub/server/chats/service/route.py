"""Where the chat runs of an agent go when its agent type says so (docs/plugins.md, Agent types)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.chats.models.route import RUN_AS, Route, chat_runs_of
from evo_agents.hub.server.chats.repository import route as store


async def route_of(conn: AsyncConnection, profile_id: int) -> Route | None:
    for row in await store.agent_types_of(conn, profile_id):
        if chat_runs_of(row.manifest, row.agent_type) == RUN_AS:
            return Route(row.agent_type, row.run_as, row.run_as_login)
    return None


async def origin(conn: AsyncConnection, run_id: int) -> int | None:
    current, seen = run_id, set()
    while current not in seen:
        seen.add(current)
        row = await store.run_origin(conn, current)
        if row is None:
            return None
        if row.kind != "chat":
            return row.dispatched_by
        if row.author_user_id is not None:
            return row.author_user_id
        if row.run_id is None:
            return None
        current = row.run_id
    return None
