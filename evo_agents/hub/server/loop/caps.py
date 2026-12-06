"""What a run the Loop hands out may use: turns and minutes for author and plan runs, the daily cap for task runs."""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.loop.admit import TYPE_REFUSED, Handed
from evo_agents.hub.server.loop.model import BRAINSTORM, BUILD, DELIVER, DISCOVER, USE_CASE

CAPS_OF = {BUILD: "author", DELIVER: "plan"}
AGENT_OF = {
    BRAINSTORM: ("canvas", "strategist"),
    USE_CASE: ("srs", "ba"),
    DISCOVER: ("canvas", "strategist"),
}
GRACE_SECONDS = 300


def run_budget(kind: str, policy: Mapping) -> dict:
    caps = policy["caps"][CAPS_OF[kind]]
    return {"max_usd": None, "max_turns": int(caps["turns"]), "max_seconds": int(caps["minutes"]) * 60}


def timeout_s(kind: str, policy: Mapping) -> int:
    return run_budget(kind, policy)["max_seconds"] + GRACE_SECONDS


async def hand_task(
    conn: AsyncConnection, project_id: int, kind: str, task: str, title: str | None = None, for_id: int | None = None
) -> Handed:
    # imported here: task_dispatch's imports cycle when it is the first server module a process loads
    from evo_agents.hub.server.runs.service.task_dispatch import hand_own_task

    plugin, name = AGENT_OF[kind]
    run_id, why = await hand_own_task(conn, plugin, project_id, name, task, title, for_id)
    if run_id is None:
        return Handed(reason=TYPE_REFUSED, why=why)
    return Handed(run_id=run_id)


__all__ = ["AGENT_OF", "CAPS_OF", "GRACE_SECONDS", "hand_task", "run_budget", "timeout_s"]
