"""What a Worker shows of a row of ``repository.workers.listed``: its placement, its status, what its daemon said of
its install and the networks it did not reach, and, for a worker another member shares, only the projects (and their
networks) the caller holds a grant on."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import update_now
from evo_agents.hub.server.browser.service import install as browser_install
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.workers.models.workers import Worker, WorkerCredential
from evo_agents.hub.server.workers.repository import quarantine
from evo_agents.hub.server.workers.repository import workers as store
from evo_agents.hub.server.workers.repository.placement import Placement


def unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def red_networks(networks) -> list[dict]:
    """The networks of ``workers.networks`` (``repository.networks.judged``) its latest probe found red."""
    return [
        {key: network.get(key) for key in ("project", "name", "error", "probed_at")}
        for network in networks or ()
        if isinstance(network, dict) and network.get("green") is False and network.get("probed_at")
    ]


def worker(row) -> Worker:
    placed = Placement.of(row)
    fields = {key: value for key, value in row._mapping.items() if not key.startswith("place_")}
    fields |= {"taints": list(placed.taints), "auto_labels": list(placed.auto)}
    fields["red_networks"] = red_networks(row._mapping.get("place_networks"))
    fields |= {"ready": placed.ready, "ready_reason": placed.unready}
    now = fields.pop("now")
    fields["features"] = list(fields["features"] or ())  # NULL: its daemon said none
    fields["labels"] = list(dict.fromkeys(fields["labels"]))  # its own, then its pool's
    report, since = fields.pop("self_update"), fields.pop("self_update_since")
    fields["self_update"] = None if report is None else {**report, "since": since}
    update_now.shown(fields)
    browser_install.shown(fields)
    status = runs.worker_status(
        last_heartbeat_at=fields["last_heartbeat_at"],
        drained_at=fields["drained_at"],
        revoked_at=fields["revoked_at"],
        now=now,
    )
    return Worker(**fields, status=status)


async def with_quarantines(conn: AsyncConnection, found: list[Worker]) -> list[Worker]:
    """``found``, each live worker with its quarantine (``repository.quarantine``)."""
    held = await quarantine.quarantines(conn, [w.id for w in found if w.revoked_at is None])
    return [
        w
        if w.id not in held
        else w.model_copy(update={"quarantined_until": held[w.id].until, "lost_runs": held[w.id].lost})
        for w in found
    ]


async def workers(conn: AsyncConnection, *where) -> list[Worker]:
    """The workers of ``where``, each with its quarantine."""
    return await with_quarantines(conn, [worker(row) for row in await store.rows(conn, *where)])


async def one_worker(conn: AsyncConnection, worker_id: int) -> Worker:
    (found,) = await workers(conn, store.by_id(worker_id))
    return found


async def seen_by(conn: AsyncConnection, user: Principal, found: list[Worker]) -> list[Worker]:
    """``found`` as ``user`` sees them: a worker another member shares shows only the projects of it on which ``user``
    holds a grant, and none of what its daemon did for the night shifts of projects (``kg_sync``); a hub admin and the
    owner see a worker whole."""
    if user.admin or all(worker.owner == user.login for worker in found):
        return found
    mine = await store.granted_names(conn, user.user_id)
    return [
        worker
        if worker.owner == user.login
        else worker.model_copy(
            update={
                "projects": [name for name in worker.projects if name in mine],
                "kg_sync": None,
                "red_networks": [network for network in worker.red_networks if network.project in mine],
            }
        )
        for worker in found
    ]


async def credential_of(conn: AsyncConnection, issued, worker_id: int) -> WorkerCredential:
    found = await one_worker(conn, worker_id)
    return WorkerCredential(token=issued.token, token_id=issued.token_id, expires_at=issued.expires_at, worker=found)
