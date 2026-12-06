"""Where a run of an agent goes: a node of the agent's own pool."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

import evo_agents.hub.server.kg.repository.shared_pool as kg_shared_pool  # first: it loads runs before the models
from evo_agents.hub.server.agents.models.placement import EMPTY_NOTICE, Home
from evo_agents.hub.server.agents.repository import placement as repository
from evo_agents.hub.server.profile_store import POOL_PREFIX
from evo_agents.hub.server.runs.models.placement import POOL_KEY, normalized
from evo_agents.hub.server.workers.repository import placement as worker_placement


async def home_of(conn: AsyncConnection, profile_id: int | None) -> Home | None:
    if profile_id is None:
        return None
    return await repository.home_of(conn, profile_id)


def stamped(home: Home, selector=(), tolerations=()) -> dict:
    asked = [label for label in normalized(selector) if not label.startswith(f"{POOL_KEY}=")]
    return {
        "selector": normalized([home.selector, *asked]),
        "tolerations": normalized([*(tolerations or ()), *home.taints]),
    }


async def default_home(conn: AsyncConnection, project_id: int) -> Home | None:
    from evo_agents.hub.server.profile_store import ensure_default

    return await home_of(conn, (await ensure_default(conn, project_id)).id)


async def stamp(conn: AsyncConnection, values: dict) -> dict:
    home = await home_of(conn, values.get("profile_id"))
    if home is None:
        return values
    shared = await kg_shared_pool.placed(conn, values)
    if shared is not None:
        return shared
    await watch(conn, home)
    placed = {**values, **stamped(home, values.get("selector"), values.get("tolerations"))}
    pin = values.get("pinned_worker_id")
    if pin is not None and not await repository.pinned_inside(conn, home, pin):
        placed["pinned_worker_id"] = None
    return placed


async def ready_nodes(conn: AsyncConnection, home: Home) -> list:
    rows = await repository.nodes(conn, home)
    return [row for row in rows if row.online and row.drained_at is None and worker_placement.Placement.of(row).ready]


async def watch(conn: AsyncConnection, home: Home) -> None:
    ready = bool(await ready_nodes(conn, home))
    if ready:
        await repository.recovered(conn, home.pool_id)
        return
    if not await repository.mark_empty(conn, home.pool_id):
        return
    await _notify_admins(conn, home)


async def recovered_by(conn: AsyncConnection, worker_id: int) -> None:
    await repository.recovered_by(conn, worker_id)


async def _notify_admins(conn: AsyncConnection, home: Home) -> None:
    from evo_agents.hub.server.notifications.service.notifier import (
        NOTIFIER,
    )

    admins = await repository.admins(conn, home.project_id)
    body = (
        f"A run of @{home.handle} queued and the pool {home.pool} has no node that is online, not draining and ready "
        "(a fresh doctor report with no high finding its pool does not accept). The run waits in the queue. Join a "
        f"node to the pool with a join token (`evo-agents worker pool token create {home.pool}`) or fix the ones it has "
        "(`evo-agents worker doctor` on the machine)."
    )
    for user_id in sorted(set(admins)):
        await NOTIFIER.notify(
            conn,
            user_id=user_id,
            kind="notice",
            notice_kind=EMPTY_NOTICE,
            project_id=home.project_id,
            title=f"Pool {home.pool} has no node ready, so runs of @{home.handle} wait",
            body=body,
            details={"pool": home.pool, "pool_id": home.pool_id, "agent": home.handle},
        )


def is_agent_pool(name: str | None) -> bool:
    return bool(name) and name.startswith(POOL_PREFIX)
