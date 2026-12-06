"""The projects a worker serves: who may name them and how its owner changes them."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.base.errors import Conflict, Forbidden
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.server.workers.repository import projects as store


async def writable(conn, user: Principal, names: list[str]) -> list[int]:
    ids = []
    for name in names:
        access = await project_access(conn, user, name)
        if not holds(access.role, "writer"):
            role = access.role or "no role"
            raise Forbidden(f"a worker of project {name} needs the writer role on it; you hold {role}")
        ids.append(access.project_id)
    return ids


async def still_needed(conn: AsyncConnection, worker_id: int, name: str, dropped: dict[str, int]) -> None:
    if not dropped:
        return
    by_id = {project_id: project for project, project_id in dropped.items()}
    held: dict[str, list[str]] = {}
    for project_id, run_id in await store.active_runs(conn, worker_id, list(by_id)):
        held.setdefault(by_id[project_id], []).append(str(run_id))
    on_duty = {by_id[project_id] for project_id in await store.night_shifts(conn, worker_id, list(by_id))}
    why = [
        f"{project} has active runs held by it or pinned to it ({', '.join(held[project])}): let them end or cancel "
        "them"
        for project in sorted(held)
    ]
    why += [
        f"the night shift of {project} is kept by it, as the node of its default agent's pool of the lowest id: "
        f"add another node to that pool first"
        for project in sorted(on_duty)
    ]
    if why:
        raise Conflict(
            f"worker {name} cannot stop serving {', '.join(sorted({*held, *on_duty}))}: "
            f"{'; '.join(why)}; nothing was changed"
        )


async def serve(
    conn: AsyncConnection, user: Principal, worker_id: int, name: str, served: dict[str, int], projects: list[str]
) -> None:
    added = [project for project in projects if project not in served]
    dropped = {project: project_id for project, project_id in served.items() if project not in projects}
    added_ids = await writable(conn, user, added)
    await still_needed(conn, worker_id, name, dropped)
    if dropped:
        await store.drop(conn, worker_id, list(dropped.values()))
    if added_ids:
        await store.add(conn, worker_id, added_ids)
