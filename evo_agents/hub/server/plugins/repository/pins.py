"""The queries of the plugin pages pinned to a project's menu (table project_plugin_pins)."""

from __future__ import annotations

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def pins_of(conn: AsyncConnection, project_id: int) -> list[tuple[str, str]]:
    pin, p = tables.project_plugin_pins, tables.plugins
    query = (
        select(p.c.name, pin.c.page)
        .join_from(pin, p, p.c.id == pin.c.plugin_id)
        .where(pin.c.project_id == project_id)
        .order_by(pin.c.position)
    )
    return [(row.name, row.page) for row in await conn.execute(query)]


async def set_pins(conn: AsyncConnection, project_id: int, pins: list[tuple[int, str]], user_id: int | None) -> None:
    pin, projects = tables.project_plugin_pins, tables.projects
    await conn.execute(select(projects.c.id).where(projects.c.id == project_id).with_for_update())
    await conn.execute(delete(pin).where(pin.c.project_id == project_id))
    if pins:
        rows = [
            {"project_id": project_id, "plugin_id": plugin_id, "page": page, "position": at, "pinned_by": user_id}
            for at, (plugin_id, page) in enumerate(pins)
        ]
        await conn.execute(insert(pin), rows)


async def unpin_plugin(conn: AsyncConnection, project_id: int, plugin_id: int) -> None:
    pin = tables.project_plugin_pins
    await conn.execute(delete(pin).where((pin.c.project_id == project_id) & (pin.c.plugin_id == plugin_id)))
