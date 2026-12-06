"""The event chat.bridge: what a group chat's bridges carry out to the core plugin of each bridge."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin import events as plugin_events
from evo_agents.hub.tables import core as tables

EVENT = "chat.bridge"


async def _projects(conn: AsyncConnection, chat_id: int) -> list[int]:
    m, ap = tables.chat_members, tables.agent_profiles
    query = (
        select(ap.c.project_id)
        .join_from(m, ap, ap.c.id == m.c.profile_id)
        .where(m.c.chat_id == chat_id, m.c.removed_at.is_(None))
        .distinct()
        .order_by(ap.c.project_id)
    )
    return list((await conn.execute(query)).scalars())


async def _bridges(conn: AsyncConnection, chat_id: int, *, carried: int | None = None) -> list:
    b, p = tables.chat_bridges, tables.plugins
    query = (
        select(b.c.id, b.c.kind, p.c.id.label("plugin_row"))
        .join_from(b, p, p.c.name == b.c.plugin)
        .where(b.c.chat_id == chat_id, b.c.unlinked_at.is_(None))
        .order_by(b.c.id)
    )
    if carried is not None:
        bm = tables.chat_bridge_messages
        query = query.where(select(bm.c.bridge_id).where(bm.c.bridge_id == b.c.id, bm.c.message_id == carried).exists())
    return list((await conn.execute(query)).all())


async def _emit(conn: AsyncConnection, chat_id: int, bridges: list, payload: dict, projects=None) -> int:
    if not bridges:
        return 0
    found = list(projects) if projects is not None else await _projects(conn, chat_id)
    stored = 0
    for bridge in bridges:
        said = {"bridge_id": bridge.id, "chat_id": chat_id, **payload}
        for project_id in found:
            if await plugin_events.emit(conn, EVENT, project_id, said, plugin_id=bridge.plugin_row):
                stored += 1
                break
    if stored:
        await plugin_events.deliver_soon(conn)
    return stored


async def message(
    conn: AsyncConnection, chat_id: int, said: dict, *, projects=None, via_bridge: int | None = None
) -> int:
    bridges = [bridge for bridge in await _bridges(conn, chat_id) if bridge.id != via_bridge]
    return await _emit(conn, chat_id, bridges, {"what": "message", **said}, projects)


async def reaction(
    conn: AsyncConnection,
    chat_id: int,
    message_id: int,
    emoji: str,
    *,
    added: bool,
    count: int,
    by_kind: str = "hub",
    by: str | None = None,
) -> int:
    bridges = await _bridges(conn, chat_id, carried=message_id)
    payload = {"what": "reaction", "message_id": message_id, "emoji": emoji, "added": added, "count": count}
    payload |= {"by_kind": by_kind, "by": by}
    return await _emit(conn, chat_id, bridges, payload)


async def progress(conn: AsyncConnection, chat_id: int, message_id: int, run_id: int, state: str) -> int:
    bridges = await _bridges(conn, chat_id, carried=message_id)
    payload = {"what": "progress", "message_id": message_id, "run_id": run_id, "state": state}
    return await _emit(conn, chat_id, bridges, payload)
