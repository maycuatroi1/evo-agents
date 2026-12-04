"""The queries of the secrets a chat message keeps (``chats.service.secrets``): the message's stored text, the live
secrets of its sender that a text refers to, and the projects of the runs it handed work to."""

from __future__ import annotations

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def set_body(conn: AsyncConnection, message_id: int, body: str) -> None:
    cm = tables.chat_messages
    await conn.execute(update(cm).where(cm.c.id == message_id).values(body=body))


async def live_ids(conn: AsyncConnection, owner_id: int, names: list[str]) -> list[int]:
    """The ids of the live secrets of kind env of ``owner_id`` named ``names`` (not deleted, not expired)."""
    if not names:
        return []
    s = tables.secrets
    statement = select(s.c.id).where(
        s.c.owner_id == owner_id,
        s.c.name.in_(names),
        s.c.kind == "env",
        s.c.deleted_at.is_(None),
        or_(s.c.expires_at.is_(None), s.c.expires_at > func.now()),
    )
    return list((await conn.execute(statement)).scalars())


async def run_projects(conn: AsyncConnection, run_ids: list[int], owner_id: int) -> list[int]:
    """The projects of runs ``run_ids`` that ``owner_id`` dispatched, once each."""
    if not run_ids:
        return []
    r = tables.runs
    statement = select(r.c.project_id).where(r.c.id.in_(run_ids), r.c.dispatched_by == owner_id).distinct()
    return sorted((await conn.execute(statement)).scalars())
