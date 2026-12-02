"""The machines of the workers a member lists (GET /v1/machines): the workers they see, as GET /v1/workers shows them
(``service.workers.listed``) and not revoked, grouped by their machine's key (``evo_agents.hub.machines.key``), with
the newest figures their heartbeats gave and the states ``machines.states`` gives; and one machine with its samples
over a range (GET /v1/machines/{key})."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import machines, ops_events
from evo_agents.hub.server.base.errors import NotFound
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.workers.models.machines import (
    Machine,
    MachineCpu,
    MachineDaemon,
    MachineDetail,
    MachineDisk,
    MachineHeartbeat,
    MachineLoginCount,
    MachineMemory,
    MachineNeed,
    MachineNeedsYou,
    Machines,
    MachineSample,
    MachineSlots,
    MachineWorkerCounts,
    MachineWorkerNeed,
)
from evo_agents.hub.server.workers.models.workers import Worker
from evo_agents.hub.server.workers.repository import machines as samples
from evo_agents.hub.server.workers.repository import workers as store
from evo_agents.hub.server.workers.service.views import seen_by, unique, workers

NEVER = datetime.min.replace(tzinfo=UTC)
RANGES = {"1h": (timedelta(hours=1), 1), "24h": (timedelta(hours=24), 5), "7d": (timedelta(days=7), 30)}


async def _listed(conn: AsyncConnection, user: Principal) -> list[Worker]:
    where = store.live(False) if user.admin else store.visible_to(user.user_id, revoked=False)
    return await seen_by(conn, user, await workers(conn, *where))


def _grouped(found: list[Worker]) -> dict[str, list[Worker]]:
    groups: dict[str, list[Worker]] = {}
    for worker in found:
        groups.setdefault(worker.machine, []).append(worker)
    return groups


def worker_facts(worker: Worker) -> machines.WorkerFacts:
    return machines.WorkerFacts(
        id=worker.id,
        status=worker.status,
        last_heartbeat_at=worker.last_heartbeat_at,
        drained=worker.drained_at is not None,
        ready=worker.ready,
        held_runs=worker.held_runs,
        health=worker.health,
        self_update=None if worker.self_update is None else worker.self_update.model_dump(),
        quarantined_until=worker.quarantined_until,
    )


def _beat(worker: Worker) -> datetime:
    return worker.last_heartbeat_at or NEVER


def _newest(group: list[Worker], part: str) -> dict | None:
    """The ``part`` of health the worker that sent a heartbeat last gave, of those that gave one."""
    beating = sorted((w for w in group if (w.health or {}).get(part)), key=_beat)
    return dict(beating[-1].health[part]) if beating else None


def _figures(group: list[Worker]) -> dict:
    cpu, memory, disk = _newest(group, "cpu"), _newest(group, "memory"), _newest(group, "disk")
    return {
        "cpu": None if cpu is None else MachineCpu(**cpu, pct=machines.cpu_pct(cpu)),
        "memory": None if memory is None else MachineMemory(**memory, used_pct=machines.memory_used_pct(memory)),
        "disk": None if disk is None else MachineDisk(**{**disk, "band": ops_events.disk_band({"disk": disk})}),
    }


def _machine(key: str, group: list[Worker], verdict: machines.Verdict) -> dict:
    newest = max(group, key=lambda w: (_beat(w), w.id))
    beats = [w.last_heartbeat_at for w in group if w.last_heartbeat_at is not None]
    status = Counter(w.status for w in group)
    return {
        "key": key,
        "hostname": newest.hostname,
        "os": newest.os,
        "arch": newest.arch,
        "owners": sorted({w.owner for w in group}),
        "worker_counts": MachineWorkerCounts(
            online=status["online"], draining=status["draining"], offline=status["offline"], total=len(group)
        ),
        "slots": MachineSlots(held=sum(w.held_runs for w in group), total=sum(w.slots for w in group)),
        **_figures(group),
        "last_heartbeat_at": max(beats) if beats else None,
        "versions": sorted(unique([w.agent_version for w in group])),
        "states": verdict.states,
        "needs_you": bool(verdict.needs_you),
    }


def _order(machine: Machine) -> tuple:
    first = min((machines.STATES.index(s) for s in machine.states), default=len(machines.STATES))
    return (not machine.needs_you, first if machine.needs_you else 0, machine.key)


async def _verdicts(conn: AsyncConnection, groups: dict[str, list[Worker]], now: datetime) -> dict:
    owners = {key: {w.owner for w in group} for key, group in groups.items()}
    pressures = await samples.pressures(conn, owners, now)
    return {key: machines.states(map(worker_facts, group), pressures[key], now) for key, group in groups.items()}


async def listed(engine: AsyncEngine, user: Principal) -> Machines:
    """The machines of the workers ``user`` lists, those that need a person first, and what needs one."""
    async with UnitOfWork(engine) as conn:
        groups = _grouped(await _listed(conn, user))
        now = await samples.now(conn)
        verdicts = await _verdicts(conn, groups, now)
    found = sorted((Machine(**_machine(key, groups[key], verdicts[key])) for key in groups), key=_order)
    stuck = [
        MachineWorkerNeed(id=w.id, name=w.name, machine=w.machine, reason=reason)
        for machine in found
        for w in groups[machine.key]
        if (reason := machines.stuck(worker_facts(w)))
    ]
    needs = [MachineNeed(key=m.key, states=[s for s in m.states if s in machines.NEEDS_YOU]) for m in found]
    return Machines(machines=found, needs_you=MachineNeedsYou(machines=[n for n in needs if n.states], workers=stuck))


def _logins(group: list[Worker]) -> list[MachineLoginCount]:
    counted = Counter(
        (runtime, str(state)) for w in group for runtime, state in ((w.health or {}).get("logins") or {}).items()
    )
    return [MachineLoginCount(runtime=r, state=s, workers=n) for (r, s), n in sorted(counted.items())]


def _daemons(group: list[Worker]) -> list[MachineDaemon]:
    counted = Counter((w.agent_version, w.agent_commit) for w in group)
    return [
        MachineDaemon(agent_version=version, agent_commit=commit, workers=n)
        for (version, commit), n in sorted(counted.items(), key=lambda item: (item[0][0], item[0][1] or ""))
    ]


async def shown(engine: AsyncEngine, user: Principal, key: str, span: str, worker: int | None = None) -> MachineDetail:
    """Machine ``key`` as ``user`` sees it, with its samples over ``span`` (RANGES) and its heartbeat over the last 24
    hours, that of its worker ``worker`` alone when given; 404 when none of the workers ``user`` lists runs on it, or
    ``worker`` is not one of them."""
    length, minutes = RANGES[span]
    async with UnitOfWork(engine) as conn:
        group = _grouped(await _listed(conn, user)).get(key)
        if not group:
            raise NotFound(f"no worker you list runs on machine {key}: see evo-agents worker machines")
        if worker is not None and all(w.id != worker for w in group):
            raise NotFound(f"worker {worker} is not one of machine {key}'s that you list")
        now = await samples.now(conn)
        verdict = (await _verdicts(conn, {key: group}, now))[key]
        owners = {w.owner for w in group}
        buckets = await samples.buckets(conn, key, owners, now - length, minutes)
        since = now - timedelta(minutes=machines.HEARTBEAT_MINUTES + 1)
        beats, first = await samples.heartbeat_minutes(conn, key, owners, since, worker)
    beat = machines.heartbeat(beats, first, now)
    return MachineDetail(
        **_machine(key, group, verdict),
        range=span,
        bucket_minutes=minutes,
        samples=[MachineSample(**bucket) for bucket in buckets],
        workers=group,
        logins=_logins(group),
        daemons=_daemons(group),
        heartbeat=MachineHeartbeat(**vars(beat)),
    )
