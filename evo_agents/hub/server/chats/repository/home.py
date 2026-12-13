"""The queries of the chat home (``chats.service.home``)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.profile_store import Profile, profile_of, profile_select
from evo_agents.hub.tables import core as tables


async def candidates(conn: AsyncConnection, user_id: int, *, sandboxed: bool = True) -> list[Profile]:
    ap, g, p = tables.agent_profiles, tables.grants, tables.projects
    projects = select(g.c.project_id).where(g.c.user_id == user_id)
    query = profile_select().where(ap.c.project_id.in_(projects), ap.c.deleted_at.is_(None))
    if not sandboxed:
        query = query.where(ap.c.sandboxed_at.is_(None), p.c.sandboxed_at.is_(None))
    return [profile_of(row) for row in await conn.execute(query)]


async def direct_chats(conn: AsyncConnection, user_id: int) -> dict[int, tuple[int, datetime | None]]:
    c, m = tables.chats, tables.chat_messages
    last = (
        select(func.max(m.c.created_at)).where(m.c.chat_id == c.c.id, m.c.author_user_id == user_id).scalar_subquery()
    )
    query = select(c.c.direct_profile_id, c.c.id, last.label("last")).where(c.c.direct_user_id == user_id)
    return {row.direct_profile_id: (row.id, row.last) for row in await conn.execute(query)}
