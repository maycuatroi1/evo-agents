"""The queries of the cron jobs of a project beyond ``evo_agents.hub.server.cron.repository.store``: what the runs of their fires
cost, what a job's work names, the runs a fire started, and the jobs agents of chat threads made or offered
(``cron_offers``) with the fires their runs left quiet."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, case, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import aliased

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.curator.repository.night_cost import usage_cost
from evo_agents.hub.tables import core as tables

CONTINUED_ROOTS = 20


async def costs(conn: AsyncConnection, job_ids: list[int], since: datetime) -> dict[int, float]:
    r, s = tables.runs, tables.run_spend
    of_jobs = and_(r.c.cron_job_id.in_(job_ids), r.c.queued_at >= since)
    spent = (
        select(
            s.c.run_id,
            func.sum(func.coalesce(s.c.reported_usd, 0) + func.coalesce(s.c.estimated_usd, 0)).label("spent"),
            func.count().filter(or_(s.c.reported_usd.is_not(None), s.c.estimated_usd.is_not(None))).label("priced"),
        )
        .where(s.c.run_id.in_(select(r.c.id).where(of_jobs)))
        .group_by(s.c.run_id)
        .subquery()
    )
    per_run = case((spent.c.priced > 0, spent.c.spent), else_=usage_cost(r.c.usage))
    query = (
        select(r.c.cron_job_id, func.coalesce(func.sum(per_run), 0).label("cost"))
        .select_from(r.outerjoin(spent, spent.c.run_id == r.c.id))
        .where(of_jobs)
        .group_by(r.c.cron_job_id)
    )
    return {row.cron_job_id: float(row.cost or 0) for row in await conn.execute(query)}


async def agent_id(conn: AsyncConnection, project_id: int, handle: str) -> int | None:
    ap = tables.agent_profiles
    query = select(ap.c.id).where(ap.c.project_id == project_id, ap.c.handle == handle, ap.c.deleted_at.is_(None))
    return (await conn.execute(query)).scalar_one_or_none()


async def in_chat(conn: AsyncConnection, chat_id: int, user_id: int) -> bool:
    m = tables.chat_members
    query = select(m.c.chat_id).where(m.c.chat_id == chat_id, m.c.user_id == user_id, m.c.removed_at.is_(None))
    return (await conn.execute(query)).first() is not None


async def has_plan(conn: AsyncConnection, project_id: int, plan_id: str) -> bool:
    p = tables.plans
    query = select(p.c.plan_id).where(p.c.project_id == project_id, p.c.plan_id == plan_id)
    return (await conn.execute(query)).first() is not None


async def has_repo(conn: AsyncConnection, project_id: int, name: str) -> bool:
    pr = tables.project_repos
    query = select(pr.c.name).where(pr.c.project_id == project_id, pr.c.name == name)
    return (await conn.execute(query)).first() is not None


async def active_run(conn: AsyncConnection, job_id: int):
    r = tables.runs
    query = (
        select(r.c.id, r.c.state)
        .where(r.c.cron_job_id == job_id, r.c.state.in_(runs.ACTIVE_STATES))
        .order_by(r.c.id)
        .limit(1)
    )
    return (await conn.execute(query)).one_or_none() or await _active_continuation(conn, job_id)


async def _active_continuation(conn: AsyncConnection, job_id: int):
    r = tables.runs
    started = (
        select(r.c.id, r.c.chat_id, r.c.chat_message_id, r.c.queued_at)
        .where(r.c.cron_job_id == job_id, r.c.chat_message_id.is_not(None))
        .order_by(r.c.id.desc())
        .limit(CONTINUED_ROOTS)
    )
    roots = (await conn.execute(started)).all()
    if not roots:
        return None
    message_of = {row.id: row.chat_message_id for row in roots}
    query = (
        select(r.c.id, r.c.state, r.c.resume_of_run_id, r.c.chat_message_id, r.c.cron_job_id)
        .where(
            r.c.chat_id.in_({row.chat_id for row in roots}),
            r.c.queued_at >= min(row.queued_at for row in roots),
            r.c.chat_message_id.in_(set(message_of.values())),
            r.c.resume_of_run_id.is_not(None),
        )
        .order_by(r.c.id)
    )
    for row in await conn.execute(query):
        if row.cron_job_id not in (None, job_id) or message_of.get(row.resume_of_run_id) != row.chat_message_id:
            continue
        if row.state in runs.ACTIVE_STATES:
            return row
        message_of[row.id] = row.chat_message_id
    return None


async def mark_run(conn: AsyncConnection, run_id: int, job_id: int) -> None:
    r = tables.runs
    await conn.execute(r.update().where(r.c.id == run_id).values(cron_job_id=job_id))


async def ended_runs(conn: AsyncConnection, job_id: int, since: datetime) -> list:
    r = tables.runs
    query = (
        select(r.c.id, r.c.state, r.c.failure_cause)
        .where(r.c.cron_job_id == job_id, r.c.state.in_(("done", "failed")), r.c.queued_at >= since)
        .order_by(r.c.finished_at.desc().nulls_last(), r.c.id.desc())
        .limit(50)
    )
    return list(await conn.execute(query))


async def project_name(conn: AsyncConnection, project_id: int) -> str:
    p = tables.projects
    return (await conn.execute(select(p.c.name).where(p.c.id == project_id))).scalar_one()


async def run_reach(conn: AsyncConnection, user_id: int) -> list[str]:
    u = tables.users
    return list((await conn.execute(select(u.c.run_reach).where(u.c.id == user_id))).scalar_one() or [])


async def profile_handle(conn: AsyncConnection, profile_id: int | None) -> str | None:
    if profile_id is None:
        return None
    ap = tables.agent_profiles
    query = select(ap.c.handle).where(ap.c.id == profile_id, ap.c.deleted_at.is_(None))
    return (await conn.execute(query)).scalar_one_or_none()


async def expire_offers(conn: AsyncConnection, chat_id: int, root_id: int, now: datetime) -> list[int]:
    o = tables.cron_offers
    query = (
        update(o)
        .where(o.c.chat_id == chat_id, o.c.root_id == root_id, o.c.state == "open", o.c.expires_at <= now)
        .values(state="expired")
        .returning(o.c.message_id)
    )
    return [row.message_id for row in await conn.execute(query) if row.message_id is not None]


async def open_offer(conn: AsyncConnection, chat_id: int, root_id: int) -> int | None:
    o = tables.cron_offers
    query = select(o.c.id).where(o.c.chat_id == chat_id, o.c.root_id == root_id, o.c.state == "open")
    return (await conn.execute(query)).scalar_one_or_none()


async def add_offer(conn: AsyncConnection, values: dict) -> int:
    o = tables.cron_offers
    return (await conn.execute(insert(o).values(**values).returning(o.c.id))).scalar_one()


async def set_offer(conn: AsyncConnection, offer_id: int, values: dict) -> None:
    o = tables.cron_offers
    await conn.execute(update(o).where(o.c.id == offer_id).values(**values))


async def offer(conn: AsyncConnection, offer_id: int, *, lock: bool = False):
    o = tables.cron_offers
    query = select(o).where(o.c.id == offer_id)
    return (await conn.execute(query.with_for_update() if lock else query)).first()


async def offer_cards(conn: AsyncConnection, message_ids: list[int]) -> list:
    if not message_ids:
        return []
    o, j, p, ap = tables.cron_offers, tables.cron_jobs, tables.projects, tables.agent_profiles
    owner, decider = aliased(tables.users), aliased(tables.users)
    query = (
        select(
            o,
            p.c.name.label("project"),
            ap.c.handle.label("agent"),
            decider.c.login.label("decider"),
            j.c.owner_id,
            owner.c.login.label("owner"),
            j.c.paused_at,
            j.c.revision,
            j.c.cron.label("job_cron"),
            j.c.timezone.label("job_timezone"),
        )
        .join(p, p.c.id == o.c.project_id)
        .outerjoin(ap, ap.c.id == o.c.profile_id)
        .outerjoin(decider, decider.c.id == o.c.decided_by)
        .outerjoin(j, j.c.id == o.c.job_id)
        .outerjoin(owner, owner.c.id == j.c.owner_id)
        .where(o.c.message_id.in_(message_ids))
    )
    return list(await conn.execute(query))


async def quiet_fire(conn: AsyncConnection, run_id: int) -> bool:
    f = tables.cron_fires
    query = update(f).where(f.c.run_id == run_id, f.c.outcome == "started").values(outcome="quiet").returning(f.c.id)
    return (await conn.execute(query)).first() is not None


async def cron_run(conn: AsyncConnection, run_id: int) -> bool:
    r = tables.runs
    return (await conn.execute(select(r.c.cron_job_id).where(r.c.id == run_id))).scalar_one_or_none() is not None
