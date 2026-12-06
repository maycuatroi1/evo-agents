"""The plugin a call names, as one project enabled it (``plugin_calls.enabled_query``)."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.hub.tables import core as tables


async def enabled_in(conn: AsyncConnection, plugin_id: int, project: str):
    query = plugin_calls.enabled_query().where(tables.plugins.c.id == plugin_id, tables.projects.c.name == project)
    return (await conn.execute(query)).first()


async def enabled_named(conn: AsyncConnection, plugin: str, project: str):
    query = plugin_calls.enabled_query().where(tables.plugins.c.name == plugin, tables.projects.c.name == project)
    return (await conn.execute(query)).first()
