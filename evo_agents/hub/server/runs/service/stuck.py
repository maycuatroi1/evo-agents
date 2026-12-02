"""Runs that are stuck and plans nothing ever ran (plan plan-runs-reach-done, criteria a6 and a7): the part of the
reaper's pass (``run_reaper.recover_runs``) that tells a person of them, and cancels a run no worker took for a week.

A run of any kind but ``runs.QUIET_KINDS`` (a person's own session or a review of the hub's), and not one the hub
itself runs (``runs.HUB_RUNTIME``), is stuck when it is

- ``no_worker``: queued for QUEUED_MINUTES while no worker can take it (``queue_fit``: the pool of its agent has no
  node ready, the worker it is pinned to is offline or revoked, no worker of its owner serves its project). A run some
  worker can take once a slot frees is not stuck: it waits its turn.
- ``no_decision``: waiting or parked for WAITED_HOURS with no decision of it open, so no answer will resume it.

Each stuck run sends the member who dispatched it one action notice ``run_stuck`` (once a run, whatever comes later),
which ``hub inbox`` and the web's Inbox list since it asks for an act, and writes the operations event ``run.stuck`` in
a project whose default system turns ops on. A run queued CANCEL_DAYS that still no worker can take is cancelled by the
reaper with the reason ``no_worker``.

An active plan with a ready step that no plan run, step run or trace ever took, and with no revision in the
``ops.plan_idle_hours`` of the project's default system (``ops_stalls.idle_candidates``), sends the writer of its
revision one action notice ``plan_idle`` a revision, in a project whose ops are off; with ops on, the pass of the ops
queue writes ``plan.stalled`` for it instead (``ops_stalls``). The hub dispatches nothing for it.

One pass tells of at most MAX_TOLD runs and MAX_TOLD plans, so the first pass after a deploy does not send a thousand
notices; the rest wait for the next passes. A notice's title and body are the English the hub's channels show; its
details carry the ids and codes the web reads.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.ops.repository import batches as ops_queue
from evo_agents.hub.server.ops.repository import events as ops_events
from evo_agents.hub.server.ops.service import stalls as ops_stalls
from evo_agents.hub.server.runs.service.queue_fit import queue_fit
from evo_agents.hub.server.runs.service.state import move_run
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

QUEUED_MINUTES = 120  # a run queued this long that no worker can take is stuck: no_worker
WAITED_HOURS = 24  # a run waiting or parked this long with no open decision is stuck: no_decision
CANCEL_DAYS = 7  # a run queued this long that still no worker can take is cancelled: no_worker
MAX_TOLD = 100  # the runs, and the plans, one pass tells of
MAX_READ = 500  # the queued runs one pass reads the fit of
NO_WORKER, NO_DECISION = ops_events.STUCK_REASONS
IDLE_LOCK = "evo-plan-idle:{project_id}"  # the text whose hash names the lock of a project's plan_idle pass


def _told(r):
    """Whether run ``r`` already sent its ``run_stuck`` notice."""
    n = tables.notifications
    return exists().where(n.c.notice_kind == runs.RUN_STUCK_NOTICE, n.c.run_id == r.c.id)


def _kinds(r):
    return (r.c.kind.not_in(runs.QUIET_KINDS), r.c.requested_runtime != runs.HUB_RUNTIME)


async def sweep(engine: AsyncEngine) -> dict[str, int]:
    """One pass: tell of the stuck runs, cancel those queued CANCEL_DAYS that no worker can take, and tell of the idle
    plans of the projects with ops off; how many of each."""
    found: Counter[str] = Counter()
    await _no_worker(engine, found)
    await _no_decision(engine, found)
    await _idle_plans(engine, found)
    report = {key: found.get(key, 0) for key in (NO_WORKER, NO_DECISION, "cancelled", "plan_idle")}
    if any(report.values()):
        log.info("stuck runs and idle plans", extra=report)
    return report


async def _no_worker(engine: AsyncEngine, found: Counter) -> None:
    r = tables.runs
    queued = (r.c.state == "queued", *_kinds(r), r.c.queued_at < func.now() - timedelta(minutes=QUEUED_MINUTES))
    week = r.c.queued_at < func.now() - timedelta(days=CANCEL_DAYS)
    async with engine.begin() as conn:
        query = select(r.c.id).where(*queued, or_(~_told(r), week)).order_by(r.c.id).limit(MAX_READ)
        candidates = (await conn.execute(query)).scalars().all()
    for run_id in candidates:
        if found[NO_WORKER] >= MAX_TOLD:
            break
        async with engine.begin() as conn:
            lock = (
                select(r.c.id, week.label("week"), _told(r).label("told"))
                .where(r.c.id == run_id, *queued)
                .with_for_update(of=r, skip_locked=True)
            )
            row = (await conn.execute(lock)).one_or_none()
            if row is None:  # a worker took it, or it ended, or another pass holds it
                continue
            fit = await queue_fit(conn, run_id)
            if fit.diagnosis is None:  # a worker can take it once a slot frees: it waits its turn
                continue
            if row.week:
                reason = f"no worker could take it in {CANCEL_DAYS} days: {fit.diagnosis}"
                columns = {"cancel_reason": NO_WORKER}
                await move_run(conn, run_id, "queued", "cancelled", "reaper", reason=reason, columns=columns)
                found["cancelled"] += 1
                continue
            if row.told:
                continue
            title = f"Run #{run_id} is stuck: no worker can take it"
            body = f"Run #{run_id} has been queued for over {QUEUED_MINUTES // 60} hours, and {fit.diagnosis}."
            await _tell(conn, fit.run.pinned_worker_id, run_id, NO_WORKER, title, body)
            found[NO_WORKER] += 1


async def _no_decision(engine: AsyncEngine, found: Counter) -> None:
    r, d = tables.runs, tables.decisions
    since = func.now() - timedelta(hours=WAITED_HOURS)
    waited = or_(
        (r.c.state == "waiting") & (r.c.waiting_since < since),
        (r.c.state == "parked") & (r.c.parked_at < since),
    )
    stuck = (waited, *_kinds(r), ~exists().where(d.c.run_id == r.c.id, d.c.state == "open"), ~_told(r))
    async with engine.begin() as conn:
        query = select(r.c.id).where(*stuck).order_by(r.c.id).limit(MAX_TOLD)
        candidates = (await conn.execute(query)).scalars().all()
    for run_id in candidates:
        async with engine.begin() as conn:
            lock = select(r.c.state).where(r.c.id == run_id, *stuck).with_for_update(skip_locked=True)
            state = await conn.scalar(lock)
            if state is None:  # answered, ended, told, or held by another pass meanwhile
                continue
            title = f"Run #{run_id} is stuck: it waits with no open decision"
            body = (
                f"Run #{run_id} has been {state} for over {WAITED_HOURS} hours, and no decision of it is open, so no "
                "answer will resume it. Send it a message, or cancel it."
            )
            await _tell(conn, None, run_id, NO_DECISION, title, body)
            found[NO_DECISION] += 1


async def _tell(conn: AsyncConnection, pinned: int | None, run_id: int, reason: str, title: str, body: str) -> None:
    """Send run ``run_id``'s dispatcher the notice ``run_stuck`` for ``reason``, and write ``run.stuck`` in its
    project when that turns ops on."""
    r = tables.runs
    query = select(r.c.project_id, r.c.dispatched_by, r.c.kind, r.c.state, r.c.worker_id).where(r.c.id == run_id)
    run = (await conn.execute(query)).one()
    await NOTIFIER.notify(
        conn,
        user_id=run.dispatched_by,
        kind="notice",
        notice_kind=runs.RUN_STUCK_NOTICE,
        title=title,
        body=body,
        project_id=run.project_id,
        run_id=run_id,
        details={"reason": reason, "state": run.state, "run_kind": run.kind},
    )
    if run.project_id is not None and (await ops_queue.ops_config(conn, run.project_id)).enabled:
        await ops_events.run_stuck(
            conn,
            project_id=run.project_id,
            run_id=run_id,
            kind=run.kind,
            state=run.state,
            reason=reason,
            worker_id=run.worker_id if run.worker_id is not None else pinned,
        )


async def _idle_plans(engine: AsyncEngine, found: Counter) -> None:
    p = tables.plans
    async with engine.begin() as conn:
        query = select(p.c.project_id).where(p.c.area == "active").distinct().order_by(p.c.project_id)
        projects = (await conn.execute(query)).scalars().all()
    for project_id in projects:
        if found["plan_idle"] >= MAX_TOLD:
            return
        async with engine.begin() as conn:
            config = await ops_queue.ops_config(conn, project_id)
            if config.enabled:  # the ops queue writes plan.stalled for its idle plans (``ops_stalls``)
                continue
            key = func.hashtextextended(IDLE_LOCK.format(project_id=project_id), 0)
            if not await conn.scalar(select(func.pg_try_advisory_xact_lock(key))):
                continue
            found["plan_idle"] += await _tell_idle(conn, project_id, config, MAX_TOLD - found["plan_idle"])


async def _tell_idle(conn: AsyncConnection, project_id: int, config: ops_queue.OpsConfig, room: int) -> int:
    """Send the writer of each idle plan of the project with a ready step the notice ``plan_idle``, once a revision,
    at most ``room`` of them; how many."""
    p, n, pr = tables.plans, tables.notifications, tables.projects
    cutoff = func.now() - timedelta(hours=int(config.plan_idle_hours))
    project = await conn.scalar(select(pr.c.name).where(pr.c.id == project_id))
    sent = 0
    for row in (await conn.execute(ops_stalls.idle_candidates(project_id, cutoff).order_by(p.c.plan_id))).all():
        if sent >= room:
            break
        steps = ops_stalls.ready_steps(row.body)
        if not steps:
            continue
        same = {"plan_id": row.plan_id, "revision": row.revision}
        told = select(n.c.id).where(
            n.c.notice_kind == runs.PLAN_IDLE_NOTICE, n.c.project_id == project_id, n.c.details.contains(same)
        )
        if await conn.scalar(told.limit(1)) is not None:
            continue
        hours = int(config.plan_idle_hours)
        await NOTIFIER.notify(
            conn,
            user_id=row.updated_by,
            kind="notice",
            notice_kind=runs.PLAN_IDLE_NOTICE,
            title=f"Plan {row.plan_id} has a ready step and has never run",
            body=(
                f"Plan {row.plan_id} (revision {row.revision}) has had no run and no new revision for {hours} hours, "
                f"and step {', '.join(steps)} is ready. Dispatch it, or close the plan."
            ),
            project_id=project_id,
            details={**same, "steps": steps},
            link=f"/p/{project}/plans/{row.plan_id}",
        )
        sent += 1
    return sent


__all__ = ["CANCEL_DAYS", "MAX_TOLD", "QUEUED_MINUTES", "WAITED_HOURS", "sweep"]
