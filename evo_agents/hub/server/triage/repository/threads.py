"""Every query of the threads of a failed or stale run (``triage.service.threads`` is the design): the thread a run
has, the triage chats of a project and the people in them, the facts of a run its first message names, and the
runs that stopped moving."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import case, exists, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import triage_rules
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.triage.models.threads import KINDS, STALE_MINUTES, STALE_STATES
from evo_agents.hub.tables import core as tables


async def triage_row(conn: AsyncConnection, run_id: int):
    t = tables.run_triage
    return (await conn.execute(select(t.c.chat_id, t.c.root_message_id).where(t.c.run_id == run_id))).one_or_none()


async def agent_run_of(conn: AsyncConnection, run_id: int) -> int | None:
    t = tables.run_triage
    return (await conn.execute(select(t.c.agent_run_id).where(t.c.run_id == run_id))).scalar_one_or_none()


async def insert_run_triage(conn: AsyncConnection, **values) -> None:
    await conn.execute(insert(tables.run_triage).values(**values))


async def triage_enabled(conn: AsyncConnection, project_id: int) -> bool:
    p = tables.projects
    return bool((await conn.execute(select(p.c.triage_enabled).where(p.c.id == project_id))).scalar_one())


async def lock(conn: AsyncConnection, project_id: int) -> None:
    await conn.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"triage:{project_id}", 0))))


async def login_of(conn: AsyncConnection, user_id: int) -> str:
    u = tables.users
    return (await conn.execute(select(u.c.login).where(u.c.id == user_id))).scalar_one()


async def plan_label(conn: AsyncConnection, project_id: int, plan_id: str | None):
    pl = tables.plans
    query = select(pl.c.label).where(pl.c.project_id == project_id, pl.c.plan_id == plan_id)
    return (await conn.execute(query)).scalar_one_or_none()


async def insert_chat(conn: AsyncConnection, title: str, owner_id: int) -> int:
    c = tables.chats
    return (await conn.execute(insert(c).values(title=title, created_by=owner_id).returning(c.c.id))).scalar_one()


async def insert_triage_chat(conn: AsyncConnection, project_id: int, plan_id: str | None, chat_id: int) -> None:
    await conn.execute(insert(tables.triage_chats).values(project_id=project_id, plan_id=plan_id, chat_id=chat_id))


async def triage_chat_id(conn: AsyncConnection, project_id: int, plan_id: str | None) -> int | None:
    tc = tables.triage_chats
    query = select(tc.c.chat_id).where(tc.c.project_id == project_id, tc.c.plan_id.is_not_distinct_from(plan_id))
    return (await conn.execute(query)).scalar_one_or_none()


async def member_ids(conn: AsyncConnection, chat_id: int) -> list[int]:
    c, m = tables.chats, tables.chat_members
    query = (
        select(m.c.user_id)
        .join_from(m, c, c.c.id == m.c.chat_id)
        .where(m.c.chat_id == chat_id, m.c.user_id.is_not(None), m.c.removed_at.is_(None))
        .order_by(case((m.c.user_id == c.c.created_by, 0), else_=1), m.c.added_at, m.c.id)
    )
    return list((await conn.execute(query)).scalars().all())


async def cause_inferred(conn: AsyncConnection, run_id: int) -> bool:
    e = tables.run_events
    guessed = e.c.body["failure_cause_inferred"].astext == "true"
    return bool(
        (await conn.execute(select(exists().where(e.c.run_id == run_id, e.c.kind == "system", guessed)))).scalar()
    )


async def stopped_env_vars(conn: AsyncConnection, run_id: int) -> list[str]:
    e = tables.run_events
    stopped = e.c.body["account_event"].astext == "stop"
    names = select(e.c.body["env_var"].astext).where(e.c.run_id == run_id, e.c.kind == "system", stopped)
    return sorted({name for name in (await conn.execute(names)).scalars() if name})


async def account_rows(conn: AsyncConnection, owner_id: int, project_id: int, env_var: str) -> list:
    s, a, b = tables.secrets, tables.accounts, tables.secret_bindings
    bound = exists().where(b.c.secret_id == s.c.id, b.c.project_id == project_id)
    query = (
        select(s.c.name, s.c.expires_at, a.c.oauth_sealed, a.c.paused_at, a.c.cooldown_until)
        .outerjoin_from(s, a, a.c.secret_id == s.c.id)
        .where(
            s.c.owner_id == owner_id,
            s.c.kind == "env",
            s.c.env_var == env_var,
            s.c.deleted_at.is_(None),
            bound,
        )
    )
    return list((await conn.execute(query)).all())


async def waiting_for_account(conn: AsyncConnection, owner_id: int) -> list:
    d, f, rt, ot = tables.decisions, tables.runs, tables.run_triage, tables.orchestrator_threads
    triaged = select(rt.c.agent_run_id.label("asker"), rt.c.run_id.label("failed")).where(
        rt.c.agent_run_id.is_not(None)
    )
    led = select(ot.c.orchestrator_run_id.label("asker"), ot.c.subject_run_id.label("failed")).where(
        ot.c.rule == triage_rules.FAILED, ot.c.orchestrator_run_id.is_not(None), ot.c.subject_run_id.is_not(None)
    )
    link = triaged.union(led).subquery("link")
    query = (
        select(d.c.id, d.c.project_id, d.c.plan_id, f.c.id.label("failed_id"), f.c.project_id.label("failed_project"))
        .select_from(d.join(link, link.c.asker == d.c.run_id).join(f, f.c.id == link.c.failed))
        .where(
            d.c.state == "open",
            d.c.credential_request.is_(None),
            d.c.approval.is_(None),
            d.c.category.not_in(runs.HUB_DECISION_CATEGORIES),
            or_(d.c.owner_only.is_(None), d.c.owner_only == "reach"),
            or_(d.c.asked_of.is_(None), d.c.asked_of == owner_id),
            f.c.dispatched_by == owner_id,
            f.c.state == "failed",
            f.c.failure_cause.in_(triage_rules.NEW_ACCOUNT),
        )
        .order_by(d.c.id)
    )
    return list((await conn.execute(query)).all())


async def role_of(conn: AsyncConnection, user_id: int, project_id: int) -> str | None:
    g = tables.grants
    return (
        await conn.execute(select(g.c.role).where(g.c.user_id == user_id, g.c.project_id == project_id))
    ).scalar_one_or_none()


async def lease_row(conn: AsyncConnection, run_id: int):
    r, w = tables.runs, tables.workers
    return (
        await conn.execute(
            select(r.c.state, r.c.lease_expires_at, r.c.finished_at, w.c.last_heartbeat_at, func.now().label("now"))
            .select_from(r.outerjoin(w, w.c.id == r.c.worker_id))
            .where(r.c.id == run_id)
        )
    ).one()


async def last_event(conn: AsyncConnection, run_id: int, *, ended: bool):
    e = tables.run_events
    events = select(e.c.seq, e.c.at, e.c.kind, e.c.body).where(e.c.run_id == run_id)
    if ended:
        end = select(func.max(e.c.seq)).where(e.c.run_id == run_id, e.c.kind == "state").scalar_subquery()
        events = events.where(e.c.seq < end)
    tail = (await conn.execute(events.order_by(e.c.seq.desc()).limit(1))).all()
    return tail[0] if tail else None


async def parent_of(conn: AsyncConnection, run_id: int) -> int | None:
    r = tables.runs
    return (await conn.execute(select(r.c.parent_run_id).where(r.c.id == run_id))).scalar_one_or_none()


async def reruns_of(conn: AsyncConnection, run_id: int):
    t = tables.run_triage
    return (await conn.execute(select(t.c.cause, t.c.auto_reruns).where(t.c.run_id == run_id))).one_or_none()


async def dispatched_via(conn: AsyncConnection, run_id: int, machine: str) -> str:
    r = tables.runs
    query = select(func.coalesce(r.c.dispatched_via, machine)).where(r.c.id == run_id)
    return (await conn.execute(query)).scalar_one()


async def workers_of(conn: AsyncConnection, worker_ids) -> list:
    w = tables.workers
    return list((await conn.execute(select(w.c.id, w.c.name, w.c.owner_id).where(w.c.id.in_(worker_ids)))).all())


def stale_runs():
    r, w, p, t = tables.runs, tables.workers, tables.projects, tables.run_triage
    quiet = func.coalesce(r.c.last_event_at, r.c.started_at, r.c.leased_at)
    return (
        select(r.c.id)
        .join_from(r, w, w.c.id == r.c.worker_id)
        .join(p, p.c.id == r.c.project_id)
        .where(
            r.c.state.in_(STALE_STATES),
            r.c.kind.in_(KINDS),
            p.c.triage_enabled,
            w.c.revoked_at.is_(None),
            w.c.last_heartbeat_at > func.now() - timedelta(seconds=runs.OFFLINE_AFTER_SECONDS),
            quiet < func.now() - timedelta(minutes=STALE_MINUTES),
            ~exists().where(t.c.run_id == r.c.id),
        )
    )


async def stale_ids(conn: AsyncConnection, batch: int) -> list[int]:
    r = tables.runs
    return list((await conn.execute(stale_runs().order_by(r.c.id).limit(batch))).scalars().all())


async def lock_stale(conn: AsyncConnection, run_id: int) -> bool:
    r = tables.runs
    query = stale_runs().where(r.c.id == run_id).with_for_update(of=r, skip_locked=True)
    return (await conn.execute(query)).one_or_none() is not None
