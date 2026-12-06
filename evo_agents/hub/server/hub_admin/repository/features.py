"""The SQL of which features of the hub are on (``evo_agents.hub.server.hub_admin.routes.features``): the layers of the projects a
caller may see."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection


async def project_layers(conn: AsyncConnection, query):
    return (await conn.execute(query)).all()
