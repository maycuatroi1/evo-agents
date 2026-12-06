"""What the hub's ``plan.step`` event does to the tasks linked to the step."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.tasks.models.rows import DONE
from evo_agents.hub.server.tasks.models.values import Settings, TasksError
from evo_agents.hub.server.tasks.repository import history
from evo_agents.hub.server.tasks.repository import links as link_rows
from evo_agents.hub.server.tasks.repository import tasks as task_rows
from evo_agents.hub.server.tasks.service.links import step_states
from evo_agents.hub.server.tasks.service.project import settings
from evo_agents.hub.tasks import status as task_status

STEP = "plan_step"


async def _all_done(conn: AsyncConnection, project_id: int, task_id: int) -> bool:
    pairs = {(row.plan_id, row.step_id) for row in await link_rows.step_links(conn, [task_id])}
    states = await step_states(conn, project_id, pairs, None, None)
    return bool(pairs) and all(state.status == DONE for state in states.values())


async def _move(
    conn: AsyncConnection, project_id: int, row, config: Settings, step: dict, cause: str, delivery: int | None
) -> None:
    target = config.on_steps_done
    if target is None or row.status == target or config.finished(row.status):
        return
    if await history.record_delivered(conn, row.id, "status", row.status, target, cause, delivery):
        await task_rows.update_task(conn, row.id, {"status": target})
        groups = config.group(row.status), config.group(target)
        moved = task_status.StatusChange(
            row.id, row.status, target, *groups, task_status.STEPS_DONE, config.prefix, source=step
        )
        await task_status.emit(conn, project_id, moved)


async def steps_done(conn: AsyncConnection, project_id: int, project: str, payload: dict, delivery: int | None) -> int:
    plan_id, step = payload.get("plan_id"), payload.get("step")
    if payload.get("to") != DONE or not plan_id or step is None:
        return 0
    try:
        config: Settings | None = await settings(conn, project_id, project)
    except TasksError:
        config = None
    cause = f"plan {plan_id} step {step} is done"
    written = 0
    for row in await task_rows.linked_to_step(conn, project_id, plan_id, str(step)):
        if not await history.record_delivered(conn, row.id, STEP, payload.get("from"), DONE, cause, delivery):
            continue
        written += 1
        if config is not None and config.on_steps_done and await _all_done(conn, project_id, row.id):
            last = f"every plan step it links is done, plan {plan_id} step {step} last"
            await _move(conn, project_id, row, config, {"plan_id": plan_id, "step": str(step)}, last, delivery)
    return written


__all__ = ["STEP", "steps_done"]
