"""The claim of a worker (POST /v1/worker/claim): the claims waiting in this api process, the run a worker may take now,
its lease, and the RunSpec it is handed."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.kg.serve import snapshots as kg_snapshots
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.agents.service import placement as agent_placement
from evo_agents.hub.server.autonomy.service import runs as run_autonomy
from evo_agents.hub.server.listen import Listener
from evo_agents.hub.server.plugins.service.configs import record_run_plugins
from evo_agents.hub.server.runs.models import Claim, RunSpec
from evo_agents.hub.server.runs.service import overlap
from evo_agents.hub.server.runs.service.claim_rules import claim_query, read_claimer
from evo_agents.hub.server.runs.service.profiles import pick_runtime
from evo_agents.hub.server.runs.service.run_specs import (
    author_skill,
    dressed,
    placed_or_failed,
    run_spec,
    settled_or_failed,
    skill_refusal,
)
from evo_agents.hub.server.runs.service.state import RUNS_CHANNEL, move_run
from evo_agents.hub.server.security import Principal
from evo_agents.hub.server.workers.repository import placement as worker_placement
from evo_agents.hub.tables import core as tables

log = logging.getLogger("evo_agents.hub.server.runs")

CLAIM_POLL_SECONDS = 5.0


class RunWakeups:
    def __init__(self, listener: Listener):
        self._listener = listener
        listener.on(RUNS_CHANNEL, lambda payload: self.wake())
        self._event = asyncio.Event()
        self.draining = False
        self.generation = 0
        self._tickets: dict[int, int] = {}
        self._ends: dict[int, asyncio.Event] = {}

    def start(self) -> None:
        self._listener.start()

    def drain(self) -> None:
        self.draining = True
        for ended in self._ends.values():
            ended.set()
        self.wake()

    def wake(self) -> None:
        self.generation += 1
        self._event.set()
        self._event = asyncio.Event()

    async def wait(self, seen: int, timeout: float, worker_id: int, number: int) -> None:
        if self.generation != seen or not self.current(worker_id, number):
            return
        woken = asyncio.ensure_future(self._event.wait())
        ended = asyncio.ensure_future(self._ends[worker_id].wait())
        try:
            await asyncio.wait((woken, ended), timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            woken.cancel()
            ended.cancel()

    async def ticket(self, worker_id: int) -> int:
        number = self._tickets.get(worker_id, 0) + 1
        self._tickets[worker_id] = number
        older = self._ends.get(worker_id)
        if older is not None:
            older.set()
        self._ends[worker_id] = asyncio.Event()
        return number

    def current(self, worker_id: int, number: int) -> bool:
        return self._tickets.get(worker_id) == number

    def done(self, worker_id: int, number: int) -> None:
        if self._tickets.get(worker_id) == number:
            del self._tickets[worker_id]
            del self._ends[worker_id]


def worker_columns(w=None) -> list:
    w = tables.workers if w is None else w
    return [
        w.c.id,
        w.c.owner_id,
        w.c.name,
        w.c.slots,
        w.c.runtimes,
        w.c.checkouts,
        w.c.drained_at,
        w.c.revoked_at,
        w.c.agent_version,
        w.c.dispatch_from,
        w.c.run_kinds,
        w.c.features,
        w.c.labels,
        w.c.plugins,
        w.c.shared,
        w.c.health,
    ]


async def worker_of(conn: AsyncConnection, user: Principal):
    w = tables.workers
    query = select(*worker_columns(w)).where(w.c.token_id == user.token_id).with_for_update(key_share=True)
    row = (await conn.execute(query)).one_or_none()
    if row is None or row.revoked_at is not None:
        raise HTTPException(403, "this worker token belongs to no live worker: join the machine again")
    return row


class ClaimAbandoned(Exception):
    def __init__(self, run_id: int):
        super().__init__(f"the worker hung up before run {run_id} was handed to it")
        self.run_id = run_id


AGAIN = object()
TRIES = 3


async def _autonomy_at_claim(conn: AsyncConnection, run_id: int, name: str, worker: tuple, asked: str, rule):
    found = await run_autonomy.recheck(conn, run_id)
    if found is None:
        return None
    environments, features, runtimes = worker
    runtime_ok = run_autonomy.runtime_fits(asked, runtimes, rule)
    why = run_autonomy.claim_fits(found, name, environments, features, runtime_ok)
    if why is None:
        return found
    log.info("claim passed over a run its autonomy keeps from the worker", extra={"run_id": run_id, "why": why})
    return AGAIN


async def _try_claim(
    engine,
    user: Principal,
    lease: timedelta,
    gone: Callable[[], Awaitable[bool]] | None = None,
    blobs=None,
) -> RunSpec | None:
    for _ in range(TRIES):
        spec = await _claim_once(engine, user, lease, gone, blobs)
        if spec is not AGAIN:
            return spec
    return None


async def _claim_once(
    engine,
    user: Principal,
    lease: timedelta,
    gone: Callable[[], Awaitable[bool]] | None = None,
    blobs=None,
):
    async with engine.begin() as conn:
        found = await worker_of(conn, user)
        worker_id, name, features = found.id, found.name, found.features
        node = await worker_placement.placement(conn, worker_id)
        if not node.ready:
            return None
        if agent_placement.is_agent_pool(node.pool) and found.drained_at is None:
            await agent_placement.recovered_by(conn, worker_id)
        claimer = await read_claimer(conn, found, node)
        if claimer.stops():
            return None
        runtimes, offered, environments, served = (
            claimer.runtimes,
            claimer.offered,
            claimer.environments,
            claimer.served,
        )
        query = claim_query(claimer.shape())
        waiting = await overlap.blocked(conn, list(served))
        if waiting:
            query = query.where(tables.runs.c.id.not_in(waiting))
        row = (await conn.execute(query)).one_or_none()
        if row is None:
            return None
        run_id, asked, kind, rule, project_id, environment_rule, packs = row
        found = await _autonomy_at_claim(conn, run_id, name, (environments, features, runtimes), asked, rule)
        if found is AGAIN:
            return AGAIN
        environment_rule = run_autonomy.environment_rule(environment_rule, found)
        project = served[project_id]
        placed = await placed_or_failed(conn, run_id, asked if asked in offered else None, project_id, project)
        if placed is not None:
            placed = await settled_or_failed(
                conn, run_id, placed, (environment_rule, environments), project_id, (packs, blobs)
            )
        if placed is None:
            return None
        skill = None
        if kind == "author":
            skill = await author_skill(conn)
            refused = skill_refusal(skill, blobs)
            if refused is not None:
                await move_run(conn, run_id, "queued", "failed", "reaper", reason=refused, error=refused)
                log.warning("author run failed at its claim", extra={"run_id": run_id, "worker_id": worker_id})
                return None
        if kind == "command":
            runtime = next(iter(runtimes or ()), runs.RUNTIMES[0])
        else:
            runtime = run_autonomy.claim_runtime(found) or pick_runtime(asked, runtimes, rule)
        await move_run(
            conn,
            run_id,
            "queued",
            "leased",
            "worker",
            reason=f"worker {name} claimed it",
            columns={"worker_id": worker_id, "runtime": runtime, "environment": placed.environment},
            token_id=user.token_id,
            lease=lease,
        )
        await record_run_plugins(conn, run_id)
        spec = await dressed(await run_spec(conn, run_id, tuple(features or ())), placed, skill, blobs)
        if gone is not None and await gone():
            raise ClaimAbandoned(run_id)
    log.info("run claimed", extra={"run_id": run_id, "worker_id": worker_id, "runtime": runtime})
    coordinator = kg_snapshots.SnapshotCoordinator.api
    if coordinator is not None:
        coordinator.claimed(project_id)
    return spec


async def wait_for_run(
    engine,
    wakeups: RunWakeups,
    user: Principal,
    lease: timedelta,
    wait: float,
    is_disconnected: Callable[[], Awaitable[bool]],
    blobs,
) -> Claim:
    if wakeups.draining:
        return Claim(run=None)
    wakeups.start()
    async with engine.begin() as conn:
        worker_id = (await worker_of(conn, user))[0]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    number = await wakeups.ticket(worker_id)
    try:
        while True:
            # Hung up already: a run leased now would wait out its lease with nobody to run it.
            if await is_disconnected():
                return Claim(run=None)
            if wakeups.draining or not wakeups.current(worker_id, number):
                return Claim(run=None)
            seen = wakeups.generation
            try:
                spec = await _try_claim(engine, user, lease, is_disconnected, blobs)
            except ClaimAbandoned as exc:
                log.info("claim abandoned; the run stays queued", extra={"run_id": exc.run_id, "worker_id": worker_id})
                wakeups.wake()
                return Claim(run=None)
            if spec is not None:
                return Claim(run=spec)
            remaining = deadline - loop.time()
            if remaining <= 0 or wakeups.draining or not wakeups.current(worker_id, number):
                return Claim(run=None)
            await wakeups.wait(seen, min(remaining, CLAIM_POLL_SECONDS), worker_id, number)
    finally:
        wakeups.done(worker_id, number)
