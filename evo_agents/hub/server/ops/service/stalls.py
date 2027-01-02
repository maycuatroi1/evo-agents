"""Finding stalled plans and chat runs queued too long, written as operations events."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import hub_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.repository import pool_runs
from evo_agents.hub.server.ops.repository import batches as ops_queue
from evo_agents.hub.server.ops.repository import events as ops_events
from evo_agents.hub.system import context as system_context
from evo_agents.hub.tables import core as tables

LOCK = "evo-ops-stalls:{project_id}"
OWN_KINDS = ("plan", "step")
MAX_QUEUED = 100
MAX_PLANS = 100


async def check(conn: AsyncConnection, project_id: int) -> dict[str, int]:
    found = {"stalled": 0, "queued_long": 0}
    config = await ops_queue.ops_config(conn, project_id)
    if not config.enabled:
        return found
    key = func.hashtextextended(LOCK.format(project_id=project_id), 0)
    if not await conn.scalar(select(func.pg_try_advisory_xact_lock(key))):
        return found
    cutoff = func.now() - timedelta(minutes=int(config.plan_stall_minutes))
    found["stalled"] = await _stalled(conn, project_id, _candidates(project_id, cutoff))
    idle_cutoff = func.now() - timedelta(hours=int(config.plan_idle_hours))
    found["stalled"] += await _stalled(conn, project_id, idle_candidates(project_id, idle_cutoff))
    found["queued_long"] = await _queued_long(conn, project_id, cutoff, config.quiet_workers)
    return found


def _trace_runs(project_id: int, plan_id: str):
    t, s = tables.system_traces, tables.system_spans
    return (
        select(s.c.run_id)
        .join_from(s, t, t.c.id == s.c.trace_id)
        .where(t.c.project_id == project_id, t.c.plan_id == plan_id, s.c.name == system_context.INVOKE)
    )


def _candidates(project_id: int, cutoff):
    p, t, s, r, c = tables.plans, tables.system_traces, tables.system_spans, tables.runs, tables.curator_changes
    traced = and_(t.c.project_id == project_id, t.c.plan_id == p.c.plan_id)
    active = r.c.state.in_(runs.ACTIVE_STATES)
    own_active = exists().where(
        r.c.project_id == project_id, r.c.plan_id == p.c.plan_id, r.c.kind.in_(OWN_KINDS), active
    )
    trace_active = exists().where(
        traced, s.c.trace_id == t.c.id, s.c.name == system_context.INVOKE, r.c.id == s.c.run_id, active
    )
    return select(p.c.plan_id, p.c.revision, p.c.body).where(
        p.c.project_id == project_id,
        p.c.area == "active",
        p.c.updated_at < cutoff,
        exists().where(traced),
        ~exists().where(traced, t.c.last_at >= cutoff),
        ~exists().where(c.c.project_id == project_id, c.c.plan_id == p.c.plan_id),
        ~own_active,
        ~trace_active,
    )


def idle_candidates(project_id: int, cutoff):
    p, t, r, c = tables.plans, tables.system_traces, tables.runs, tables.curator_changes
    return select(p.c.plan_id, p.c.revision, p.c.body, p.c.updated_by).where(
        p.c.project_id == project_id,
        p.c.area == "active",
        p.c.updated_at < cutoff,
        ~exists().where(t.c.project_id == project_id, t.c.plan_id == p.c.plan_id),
        ~exists().where(r.c.project_id == project_id, r.c.plan_id == p.c.plan_id, r.c.kind.in_(OWN_KINDS)),
        ~exists().where(c.c.project_id == project_id, c.c.plan_id == p.c.plan_id),
    )


def ready_steps(body) -> list[str]:
    return runs.steps_to_go(body if isinstance(body, dict) else {})


async def _newest_run(conn: AsyncConnection, project_id: int, plan_id: str) -> int | None:
    r = tables.runs
    own = and_(r.c.project_id == project_id, r.c.plan_id == plan_id, r.c.kind.in_(OWN_KINDS))
    query = select(func.max(r.c.id)).where(or_(own, r.c.id.in_(_trace_runs(project_id, plan_id))))
    return await conn.scalar(query)


async def _stalled(conn: AsyncConnection, project_id: int, candidates) -> int:
    e = tables.hub_events
    written = 0
    for row in (await conn.execute(candidates.order_by(tables.plans.c.plan_id))).all():
        if written >= MAX_PLANS:
            break
        steps = ready_steps(row.body)
        if not steps:
            continue
        run_id = await _newest_run(conn, project_id, row.plan_id)
        same = {"plan_id": row.plan_id, "revision": row.revision, "run_id": run_id}
        seen = select(e.c.id).where(
            e.c.project_id == project_id, e.c.kind == hub_events.PLAN_STALLED, e.c.payload.contains(same)
        )
        if await conn.scalar(seen.limit(1)) is not None:
            continue
        await ops_events.plan_stalled(
            conn, project_id=project_id, plan_id=row.plan_id, revision=row.revision, run_id=run_id, steps=steps
        )
        written += 1
    return written


async def _queued_long(conn: AsyncConnection, project_id: int, cutoff, quiet_workers: tuple[int, ...] = ()) -> int:
    r, e = tables.runs, tables.hub_events
    offline_cutoff = func.now() - timedelta(seconds=runs.OFFLINE_AFTER_SECONDS)
    told = exists().where(
        e.c.project_id == project_id,
        e.c.kind == hub_events.RUN_QUEUED_LONG,
        e.c.payload["run_id"].as_integer() == r.c.id,
    )
    w = tables.workers
    account_wait = (~pool_runs.claim_gate()).label("account_wait")
    node_offline = (
        exists()
        .where(w.c.id == r.c.pinned_worker_id)
        .where(or_(w.c.last_heartbeat_at.is_(None), w.c.last_heartbeat_at < offline_cutoff))
        .label("node_offline")
    )
    query = select(r.c.id, r.c.pinned_worker_id, r.c.priority, account_wait, node_offline).where(
        r.c.project_id == project_id, r.c.kind == "chat", r.c.state == "queued", r.c.queued_at < cutoff, ~told
    )
    if quiet_workers:
        query = query.where(or_(r.c.pinned_worker_id.is_(None), r.c.pinned_worker_id.not_in(quiet_workers)))
    query = query.order_by(r.c.id).limit(MAX_QUEUED)
    rows = (await conn.execute(query)).all()
    for row in rows:
        waits = ops_events.WAITS_ACCOUNT if row.account_wait else ops_events.WAITS_SLOT
        if row.node_offline:
            waits = ops_events.WAITS_NODE_OFFLINE
        await ops_events.run_queued_long(
            conn,
            project_id=project_id,
            run_id=row.id,
            worker_id=row.pinned_worker_id,
            priority=row.priority,
            waits=waits,
        )
    return len(rows)


__all__ = ["LOCK", "MAX_PLANS", "MAX_QUEUED", "OWN_KINDS", "check", "idle_candidates", "ready_steps"]
