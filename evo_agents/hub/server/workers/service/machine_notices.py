"""The notice machine_stopped (plan worker-machine-health, criterion a5): the job hub.machine_notices, every minute,
tells the owner of the workers of a machine once when the machine stops taking runs.

Each pass groups the live workers by their machine's key and their owner, and reads each group's states as GET
/v1/machines does (``evo_agents.hub.machines.states``), without the samples: cpu_saturated tells no one. A stop opens
when ``machines.stop`` names a state (no_runs_disk, offline past 15 minutes, held_memory for 10, quarantined: a
worker of it lost runs, docs/workers.md, Quarantine): the pass opens a row
of machine_stops and sends the owner one notice, however many of their workers the machine runs, unless they turned
the kind off (the row still opens, so turning it on again mid-stop sends nothing). The stop goes on while
``machines.stopping`` holds, and ends with no notice once it does not: the row is deleted, and the next stop is told
again. disk_low_soon, cpu_saturated and every other state send nothing. Offline has no heartbeat to catch it, so the
pass, not the heartbeat, opens every stop.

The notice carries ids and figures in its details, from which the web writes its words; its title and body are the
English the hub's channels and push devices show. It links to the machine's page."""

from __future__ import annotations

import logging
from datetime import datetime
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub import machines
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.workers.models.workers import Worker
from evo_agents.hub.server.workers.repository import machines as store
from evo_agents.hub.server.workers.repository import workers as worker_store
from evo_agents.hub.server.workers.service.machines import NEVER, worker_facts
from evo_agents.hub.server.workers.service.views import workers

log = logging.getLogger(__name__)

WHY = {
    "no_runs_disk": "its free disk is under the reserve",
    "offline": "none of its workers has sent a heartbeat for 15 minutes",
    "held_memory": "its daemon has held runs back for want of memory for 10 minutes",
    "quarantined": "a worker of it lost runs, and claims no new run until its quarantine ends",
}


def link(key: str) -> str:
    """The web page of machine ``key``."""
    return f"/workers/machines/{quote(key, safe='')}"


def _least(group: list[Worker], part: str, figure: str) -> float | None:
    found = [v for w in group if isinstance(v := ((w.health or {}).get(part) or {}).get(figure), int | float)]
    return min(found) if found else None


def details(key: str, group: list[Worker], state: str) -> dict:
    """What a notice of a stop of machine ``key`` (its workers ``group``) in ``state`` carries: ids and figures."""
    beats = [w.last_heartbeat_at for w in group if w.last_heartbeat_at is not None]
    found = {
        "machine": key,
        "hostname": max(group, key=lambda w: (w.last_heartbeat_at or NEVER, w.id)).hostname,
        "state": state,
        "worker_ids": sorted(w.id for w in group),
        "last_heartbeat_at": max(beats).isoformat() if beats else None,
    }
    if state == "no_runs_disk":
        found |= {"free_gb": _least(group, "disk", "free_gb"), "reserve_gb": _least(group, "disk", "reserve_gb")}
    if state == "held_memory":
        found |= {"room_mb": _least(group, "memory", "room_mb")}
    if state == "quarantined":
        held = [w for w in group if w.quarantined_until is not None]
        until = [w.quarantined_until for w in held if w.quarantined_until is not None]
        found |= {
            "quarantined_until": max(until).isoformat() if until else None,
            "lost_runs": sum(w.lost_runs for w in held),
        }
    return found


async def _notify(conn, owner_id: int, found: dict) -> None:
    host = found["hostname"]
    await NOTIFIER.notify(
        conn,
        user_id=owner_id,
        kind="notice",
        notice_kind=runs.MACHINE_STOPPED_NOTICE,
        title=f"Machine {host} stopped taking runs",
        body=f"Machine {host} takes no run: {WHY[found['state']]}. Its page says what to do.",
        details=found,
        link=link(found["machine"]),
    )


async def sweep(engine: AsyncEngine, now: datetime | None = None) -> dict:
    """One pass of hub.machine_notices at ``now`` (the database's clock by default): end the stops that ended, open
    those that began and tell their owners; how many of each."""
    async with UnitOfWork(engine) as conn:
        groups: dict[tuple[str, str], list[Worker]] = {}
        for worker in await workers(conn, *worker_store.live(False)):
            groups.setdefault((worker.machine, worker.owner), []).append(worker)
        now = now or await store.now(conn)
        ids = await store.owner_ids(conn, {owner for _, owner in groups})
        verdicts = {
            (key, ids[owner]): (group, machines.states(map(worker_facts, group), [], now))
            for (key, owner), group in groups.items()
            if owner in ids
        }
        ended = await store.end_stops(conn, {pair for pair, (_, v) in verdicts.items() if machines.stopping(v)})
        opening = [
            {"machine": key, "owner_id": owner_id, "state": state}
            for (key, owner_id), (_, verdict) in verdicts.items()
            if (state := machines.stop(verdict))
        ]
        opened = await store.open_stops(conn, opening, now)
        muted = await store.muted(conn, {owner_id for _, owner_id in opened}, runs.MACHINE_STOPPED_NOTICE)
        sent = 0
        for row in opening:
            pair = (row["machine"], row["owner_id"])
            if pair in opened and row["owner_id"] not in muted:
                await _notify(conn, row["owner_id"], details(row["machine"], verdicts[pair][0], row["state"]))
                sent += 1
    if opened or ended:
        log.info("machine stops", extra={"opened": len(opened), "sent": sent, "ended": ended})
    return {"opened": len(opened), "sent": sent, "ended": ended}
