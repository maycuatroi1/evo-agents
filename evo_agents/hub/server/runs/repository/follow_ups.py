"""The SQL of a follow-up of a finished run (``evo_agents.hub.server.runs.service.follow_ups``): the old run as a
follow-up weighs it, the run that goes on from it, and a reopened follow-up whose worker went away."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, insert, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables

STEADY_GAP = timedelta(seconds=runs.STEADY_GAP_SECONDS)  # a worker beats when its last heartbeat came this recently


async def finished_run(conn: AsyncConnection, run_id: int):
    """What a follow-up of run ``run_id`` weighs: its project, plan, step, failure cause, worker and whether that
    worker beats and is not revoked, session, and whether it finished within ``runs.FOLLOW_UP_KEEP``."""
    r, w = tables.runs, tables.workers
    recent = r.c.finished_at >= func.now() - runs.FOLLOW_UP_KEEP
    query = (
        select(
            r.c.project_id,
            r.c.plan_id,
            r.c.step_key,
            r.c.failure_cause,
            r.c.worker_id,
            w.c.name.label("worker"),
            (w.c.revoked_at.is_(None) & (w.c.last_heartbeat_at >= func.now() - STEADY_GAP)).label("worker_up"),
            r.c.session_id,
            r.c.session_per_step,
            func.coalesce(recent, False).label("recent"),
        )
        .select_from(r.outerjoin(w, w.c.id == r.c.worker_id))
        .where(r.c.id == run_id)
    )
    return (await conn.execute(query)).one()


async def gone_on_from(conn: AsyncConnection, run_id: int) -> int | None:
    """The latest run that goes on from run ``run_id``: a follow-up or a resume of it, or a rerun or a next attempt;
    None for none."""
    r = tables.runs
    later = (r.c.resume_of_run_id == run_id) | (r.c.parent_run_id == run_id)
    return (await conn.execute(select(func.max(r.c.id)).where(later))).scalar_one()


async def insert_follow_up(conn: AsyncConnection, old_id: int, follow_up: str) -> int:
    """Write the follow-up of finished run ``old_id``, of its kind, plan, step, repos and settings, at the plan's
    current revision; reopened, pinned to its worker in its session, else fresh, on any fitting worker in a new
    session. It starts a new count of agent time and attempts, and runs in one session, as the owner's message is one
    request, even for a plan run that ran a session for each step; its id."""
    r, pl = tables.runs, tables.plans
    reopened = follow_up == "reopened"
    source = select(
        r.c.kind,
        r.c.project_id,
        r.c.plan_id,
        r.c.step_key,
        r.c.title,
        func.coalesce(pl.c.revision, r.c.plan_revision).label("plan_revision"),
        r.c.dispatched_by,
        r.c.dispatched_via,
        (r.c.worker_id if reopened else literal(None)).label("pinned_worker_id"),
        (r.c.runtime if reopened else r.c.requested_runtime).label("requested_runtime"),
        (r.c.runtime if reopened else r.c.requested_runtime).label("runtime"),
        r.c.model,
        r.c.mode,
        r.c.approval,
        r.c.timeout_s,
        r.c.max_attempts,
        r.c.repo,
        r.c.branch,
        r.c.repos,
        r.c.id.label("resume_of_run_id"),
        literal(follow_up).label("follow_up"),
        (r.c.session_id if reopened else literal(None)).label("session_id"),
        r.c.budget,
        r.c.request,
        r.c.browser,
        r.c.browser_identities,
        r.c.profile_id,
        r.c.profile_version,
        r.c.principal_id,
        r.c.autonomy,
        r.c.as_owner,
        r.c.as_owner_since,
        r.c.selector,
        r.c.tolerations,
        r.c.environment,
    )
    source = source.select_from(
        r.outerjoin(pl, (pl.c.project_id == r.c.project_id) & (pl.c.plan_id == r.c.plan_id))
    ).where(r.c.id == old_id)
    names = [column.name for column in source.selected_columns]
    return (await conn.execute(insert(r).from_select(names, source).returning(r.c.id))).scalar_one()


async def stranded_follow_ups(conn: AsyncConnection, batch: int) -> list[int]:
    """At most ``batch`` queued reopened follow-ups whose pinned worker was revoked, or sent no heartbeat for
    ``runs.FOLLOW_UP_OFFLINE`` while they waited that long, their rows locked; the reaper sends them fresh."""
    r, w = tables.runs, tables.workers
    since = func.now() - runs.FOLLOW_UP_OFFLINE
    silent = func.coalesce(w.c.last_heartbeat_at < since, True) & (r.c.queued_at <= since)
    query = (
        select(r.c.id)
        .join_from(r, w, w.c.id == r.c.pinned_worker_id)
        .where(r.c.state == "queued", r.c.follow_up == "reopened", or_(w.c.revoked_at.is_not(None), silent))
        .order_by(r.c.id)
        .limit(batch)
        .with_for_update(of=r, skip_locked=True)
    )
    return list((await conn.execute(query)).scalars())


async def send_fresh(conn: AsyncConnection, run_id: int) -> None:
    """Make queued follow-up ``run_id`` fresh: on any fitting worker, in a new session."""
    r = tables.runs
    await conn.execute(
        update(r)
        .where(r.c.id == run_id)
        .values(
            follow_up="fresh",
            pinned_worker_id=None,
            session_id=None,
            runtime=r.c.requested_runtime,
        )
    )
