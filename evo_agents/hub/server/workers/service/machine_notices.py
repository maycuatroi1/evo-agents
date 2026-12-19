"""The notice machine_stopped: once when a machine stops taking runs, once when it takes them again."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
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

STABLE_FOR = timedelta(minutes=60)

WHY = {
    "no_runs_disk": "free disk is under the reserve, or under the resume threshold (reserve plus headroom) after a stop",
    "offline": "none of its workers has sent a heartbeat for 15 minutes",
    "held_memory": "its daemon has held runs back for want of memory for 10 minutes",
    "quarantined": "a worker of it lost runs, and claims no new run until its quarantine ends",
}


def link(key: str) -> str:
    return f"/workers/machines/{quote(key, safe='')}"


def _least(group: list[Worker], part: str, figure: str) -> float | None:
    found = [v for w in group if isinstance(v := ((w.health or {}).get(part) or {}).get(figure), int | float)]
    return min(found) if found else None


def _blocked(group: list[Worker]) -> list[tuple[float, int, float, float, float]]:
    found = []
    for w in group:
        if w.status == "offline" or machines.disk_band(w.health) != "low":
            continue
        free, reserve = float(w.health["disk"]["free_gb"]), machines.disk_reserve(w.health)
        found.append((free - reserve, w.id, free, reserve, reserve + machines.disk_headroom(w.health)))
    return sorted(found)


def details(key: str, group: list[Worker], state: str) -> dict:
    beats = [w.last_heartbeat_at for w in group if w.last_heartbeat_at is not None]
    found = {
        "machine": key,
        "hostname": max(group, key=lambda w: (w.last_heartbeat_at or NEVER, w.id)).hostname,
        "state": state,
        "worker_ids": sorted(w.id for w in group),
        "last_heartbeat_at": max(beats).isoformat() if beats else None,
    }
    if state == "no_runs_disk":
        blocked = _blocked(group)
        if blocked:
            _, worker_id, free, reserve, resume = blocked[0]
            found |= {
                "free_gb": free,
                "reserve_gb": reserve,
                "resume_gb": resume,
                "blocked_by": "reserve" if free < reserve else "resume",
                "blocked_worker_id": worker_id,
                "blocked_workers": len(blocked),
                "live_workers": sum(w.status != "offline" for w in group),
            }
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


def words(found: dict) -> tuple[str, str]:
    host, why = found["hostname"], WHY[found["state"]]
    blocked, live = found.get("blocked_workers"), found.get("live_workers")
    if found["state"] == "no_runs_disk" and isinstance(blocked, int) and isinstance(live, int) and 0 < blocked < live:
        return (
            f"{blocked} of {live} live workers on machine {host} stopped taking runs",
            f"{blocked} of the {live} live workers on machine {host} take no run: {why}. "
            "The others may take runs. Its page says what to do.",
        )
    return f"Machine {host} stopped taking runs", f"Machine {host} takes no run: {why}. Its page says what to do."


async def _notify(conn, owner_id: int, found: dict) -> None:
    title, body = words(found)
    await NOTIFIER.notify(
        conn,
        user_id=owner_id,
        kind="notice",
        notice_kind=runs.MACHINE_STOPPED_NOTICE,
        title=title,
        body=body,
        details=found,
        link=link(found["machine"]),
    )


async def _notify_recovered(conn, owner_id: int, key: str, group: list[Worker]) -> None:
    host = max(group, key=lambda w: (w.last_heartbeat_at or NEVER, w.id)).hostname
    await NOTIFIER.notify(
        conn,
        user_id=owner_id,
        kind="notice",
        notice_kind=runs.MACHINE_STOPPED_NOTICE,
        title=f"Machine {host} stop closed",
        body=(
            f"The hub closed the stop of machine {host} after {STABLE_FOR // timedelta(minutes=1)} minutes "
            "with no state that blocks runs."
        ),
        details={"machine": key, "hostname": host, "state": "recovered", "worker_ids": sorted(w.id for w in group)},
        link=link(key),
    )


async def sweep(engine: AsyncEngine, now: datetime | None = None) -> dict:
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
        stopping = {pair for pair, (_, v) in verdicts.items() if machines.stopping(v)}
        ended = await store.settle_stops(conn, set(verdicts), stopping, now, STABLE_FOR)
        opening = [
            {"machine": key, "owner_id": owner_id, "state": state}
            for (key, owner_id), (_, verdict) in verdicts.items()
            if (state := machines.stop(verdict))
        ]
        opened = await store.open_stops(conn, opening, now)
        muted = await store.muted(conn, {owner_id for _, owner_id in opened}, runs.MACHINE_STOPPED_NOTICE)
        muted_ended = await store.muted(conn, {owner_id for _, owner_id, _ in ended}, runs.MACHINE_STOPPED_NOTICE)
        sent = 0
        for row in opening:
            pair = (row["machine"], row["owner_id"])
            if pair in opened and row["owner_id"] not in muted:
                await _notify(conn, row["owner_id"], details(row["machine"], verdicts[pair][0], row["state"]))
                sent += 1
        for key, owner_id, _ in ended:
            if owner_id not in muted_ended:
                await _notify_recovered(conn, owner_id, key, verdicts[(key, owner_id)][0])
                sent += 1
    if opened or ended:
        log.info("machine stops", extra={"opened": len(opened), "sent": sent, "ended": len(ended)})
    return {"opened": len(opened), "sent": sent, "ended": len(ended)}
