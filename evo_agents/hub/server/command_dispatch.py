"""Queueing a command run: a cron job's shell command line, run by a worker with no agent."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import command_runs
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.runs.service import dispatch, worker_fit


async def queue_command_run(
    conn: AsyncConnection,
    *,
    project_id: int,
    owner_id: int,
    command: str,
    repo: str | None = None,
    timeout_min: int = command_runs.DEFAULT_TIMEOUT_MINUTES,
    via: str = "machine",
    title: str | None = None,
    **columns,
) -> int:
    problem = command_runs.command_problem(command) or command_runs.timeout_problem(timeout_min)
    if problem is not None:
        raise ValueError(problem)
    values = {
        "kind": command_runs.KIND,
        "project_id": project_id,
        "title": title or command_runs.title_of("command", command),
        "dispatched_by": owner_id,
        "dispatched_via": via,
        "requested_runtime": "any",
        "runtime": "any",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": timeout_min * 60,
        "max_attempts": command_runs.MAX_ATTEMPTS,
        "request": command,
        **columns,
    }
    if repo:  # none leaves the column NULL: a Python None would be JSON null, which runs_repos_check refuses
        values["repos"] = [{"repo": repo}]
    return await dispatch.insert_run(conn, values)


async def command_workers(conn: AsyncConnection, project_id: int, owner_id: int, via: str = "machine") -> list[str]:
    home = await agent_placement.default_home(conn, project_id)
    if home is None:
        return []
    found = await conn.execute(worker_fit.workers_of(owner_id, project_id, pool_id=home.pool_id))
    return [
        row.name
        for row in found
        if worker_fit.takes_kind(row, command_runs.KIND) and (row.dispatch_from != "web" or via == "web")
    ]
