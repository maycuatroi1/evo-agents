"""The priority of a run: the order a worker claims queued runs in, by priority then id, and a writer's change of the
priority of a queued run."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.models import Run
from evo_agents.hub.server.runs.service.audits import audit_run
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.runs.service.views import run_view
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables import core as tables

log = logging.getLogger("evo_agents.hub.server.runs")

RANKS = {level: rank for rank, level in enumerate(runs.PRIORITIES)}


def rank(column):
    return case(RANKS, value=column, else_=RANKS[runs.DEFAULT_PRIORITY])


def claim_order(r=None) -> tuple:
    r = tables.runs if r is None else r
    return rank(r.c.priority), r.c.id


def before(r, priority: str, run_id: int):
    mine = RANKS.get(priority, RANKS[runs.DEFAULT_PRIORITY])
    return or_(rank(r.c.priority) < mine, and_(rank(r.c.priority) == mine, r.c.id < run_id))


async def ahead(conn: AsyncConnection, run_id: int, worker_id: int) -> int:
    r = tables.runs
    priority = (await conn.execute(select(r.c.priority).where(r.c.id == run_id))).scalar_one()
    query = select(func.count()).where(
        r.c.state == "queued", r.c.pinned_worker_id == worker_id, r.c.id != run_id, before(r, priority, run_id)
    )
    return (await conn.execute(query)).scalar_one()


async def set_priority(conn: AsyncConnection, run_id: int, level: str, by: str) -> str:
    if level not in RANKS:
        raise HTTPException(422, f"a priority is one of {', '.join(runs.PRIORITIES)}, not {level}")
    r = tables.runs
    lock = select(r.c.state, r.c.priority).where(r.c.id == run_id).with_for_update(of=r)
    row = (await conn.execute(lock)).one_or_none()
    if row is None:
        raise HTTPException(404, f"no run {run_id}")
    if row.state != "queued":
        raise HTTPException(409, f"run {run_id} is {row.state}: only a queued run's priority changes")
    if row.priority != level:
        await conn.execute(update(r).values(priority=level).where(r.c.id == run_id))
        await write_event(conn, run_id, {"text": f"{by} set the priority of the run to {level}, from {row.priority}"})
    return row.priority


async def change_priority(engine, user: Principal, project: str, run_id: int, level: str) -> Run:
    async with engine.begin() as conn:
        access = await project_access(conn, user, project)
        r = tables.runs
        found = select(r.c.id).where(r.c.id == run_id, r.c.project_id == access.project_id)
        if (await conn.execute(found)).one_or_none() is None:
            raise HTTPException(404, f"project {access.name} has no run {run_id}")
        if not holds(access.role, "writer"):
            raise HTTPException(403, f"changing the priority of a run of project {access.name} needs the writer role")
        was = await set_priority(conn, run_id, level, user.login)
        if was != level:
            await audit_run(
                conn, user, access, audit.RUN_PRIORITY, f"{access.name} run:{run_id} priority={was}->{level}"
            )
        view = await run_view(conn, run_id)
    log.info("run priority set", extra={"run_id": run_id, "priority": level, "was": was, "login": user.login})
    return view
