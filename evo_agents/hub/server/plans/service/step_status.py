"""The event ``plan.step``: a step's status of a plan set or changed on the hub, whatever wrote it."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import hub_events
from evo_agents.hub.plans.core import step_key
from evo_agents.hub.plugin import events as plugin_events

KIND = hub_events.PLAN_STEP


def _steps(body: dict | None) -> list:
    steps = None if body is None else body.get("steps")
    return steps if isinstance(steps, list) else []


def _status(step):
    return step.get("status") if isinstance(step, dict) else None


def changes(before: dict | None, after: dict) -> list[tuple[str, str | None, str | None]]:
    held = {step_key(step, index): _status(step) for index, step in enumerate(_steps(before))}
    found = []
    for index, step in enumerate(_steps(after)):
        key = step_key(step, index)
        old, new = held.get(key), _status(step)
        if old != new:
            found.append((key, old, new))
    return found


def payload(plan_id: str, revision: int, step: str, old: str | None, new: str | None) -> dict:
    return {
        "v": hub_events.VERSION,
        "plan": plan_id,
        "plan_id": plan_id,
        "step": step,
        "status": new,
        "from": old,
        "to": new,
        "revision": revision,
    }


async def emit(
    conn: AsyncConnection, project_id: int, plan_id: str, revision: int, before: dict | None, after: dict
) -> int:
    found = changes(before, after)
    for step, old, new in found:
        await plugin_events.emit(conn, KIND, project_id, payload(plan_id, revision, step, old, new))
    return len(found)


__all__ = ["KIND", "changes", "emit", "payload"]
