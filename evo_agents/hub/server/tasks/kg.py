"""The plugin's knowledge graph source ``backlog``: every task of the project."""

from __future__ import annotations

from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.tasks.service.backlog import read


async def kg_source(params: dict, context: CoreContext) -> dict:
    if context.engine is None or context.project_id is None:
        return {"items": [], "identifiers": []}
    async with UnitOfWork(context.engine) as conn:
        return await read(conn, params["source"], context.project_id, context.project or params["project"])


__all__ = ["kg_source"]
