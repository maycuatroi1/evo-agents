"""The plugin's events contribution ``steps``: the hub's ``plan.step`` event."""

from __future__ import annotations

from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.tasks.service.steps import steps_done


async def on_plan_step(params: dict, context: CoreContext) -> dict:
    if params.get("kind", "plan.step") != "plan.step" or context.engine is None or context.project_id is None:
        return {}
    async with UnitOfWork(context.engine) as conn:
        await steps_done(conn, context.project_id, context.project or "", params["payload"], params.get("delivery"))
    return {}


__all__ = ["on_plan_step"]
