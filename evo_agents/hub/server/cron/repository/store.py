"""The SQL of a project's cron jobs and their fires; the hub's job worker imports it too."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import aliased

from evo_agents.hub.tables import core as tables

WORK = ("profile_id", "chat_id", "prompt", "plan_id", "command", "repo", "timeout_minutes")
FIRE_KEYS = ("id", "scheduled_for", "manual", "hook", "outcome", "reason", "run_id", "created_at", "handled_at")


@dataclass(frozen=True)
class Job:
    id: int
    project_id: int
    project: str
    name: str
    cron: str
    timezone: str
    kind: str
    profile_id: int | None
    agent: str | None
    chat_id: int | None
    prompt: str | None
    plan_id: str | None
    command: str | None
    repo: str | None
    timeout_minutes: int | None
    owner_id: int
    owner: str
    revision: int
    updated_by: str | None
    created_at: datetime
    updated_at: datetime
    paused_at: datetime | None
    paused_by: str | None
    paused_reason: str | None
    resumed_at: datetime | None
    hook: bool = False
    archived: bool = False
    last_automatic: datetime | None = None

    def work(self) -> dict:
        return {key: getattr(self, key) for key in WORK}


def _select(*, read: bool = False) -> Select:
    j, p, ap, h = tables.cron_jobs, tables.projects, tables.agent_profiles, tables.cron_hooks
    owner, changer, pauser = aliased(tables.users), aliased(tables.users), aliased(tables.users)
    shown = []
    if read:
        f = tables.cron_fires
        automatic = select(func.max(f.c.scheduled_for)).where(f.c.job_id == j.c.id, f.c.manual.is_(False))
        shown = [p.c.archived_at.is_not(None).label("archived"), automatic.scalar_subquery().label("last_automatic")]
    return (
        select(
            j.c.id,
            j.c.project_id,
            p.c.name.label("project"),
            j.c.name,
            j.c.cron,
            j.c.timezone,
            j.c.kind,
            j.c.profile_id,
            ap.c.handle.label("agent"),
            j.c.chat_id,
            j.c.prompt,
            j.c.plan_id,
            j.c.command,
            j.c.repo,
            j.c.timeout_minutes,
            j.c.owner_id,
            owner.c.login.label("owner"),
            j.c.revision,
            changer.c.login.label("updated_by"),
            j.c.created_at,
            j.c.updated_at,
            j.c.paused_at,
            pauser.c.login.label("paused_by"),
            j.c.paused_reason,
            j.c.resumed_at,
            h.c.job_id.is_not(None).label("hook"),
            *shown,
        )
        .join_from(j, p, p.c.id == j.c.project_id)
        .join(owner, owner.c.id == j.c.owner_id)
        .outerjoin(ap, ap.c.id == j.c.profile_id)
        .outerjoin(changer, changer.c.id == j.c.updated_by)
        .outerjoin(pauser, pauser.c.id == j.c.paused_by)
        .outerjoin(h, h.c.job_id == j.c.id)
    )


def _job(row) -> Job:
    return Job(**row._mapping)


async def one(conn: AsyncConnection, project_id: int, name: str, *, lock: bool = False) -> Job | None:
    j = tables.cron_jobs
    query = _select(read=True).where(j.c.project_id == project_id, j.c.name == name)
    if lock:
        query = query.with_for_update(of=j)
    row = (await conn.execute(query)).one_or_none()
    return None if row is None else _job(row)


async def by_id(conn: AsyncConnection, job_id: int, *, lock: bool = False) -> Job | None:
    j = tables.cron_jobs
    query = _select().where(j.c.id == job_id)
    if lock:
        query = query.with_for_update(of=j)
    row = (await conn.execute(query)).one_or_none()
    return None if row is None else _job(row)


async def listed(conn: AsyncConnection, project_id: int) -> list[Job]:
    j = tables.cron_jobs
    rows = await conn.execute(_select(read=True).where(j.c.project_id == project_id).order_by(j.c.name))
    return [_job(row) for row in rows]


async def write(
    conn: AsyncConnection,
    project_id: int,
    name: str,
    fields: dict,
    user_id: int,
    held: Job | None,
) -> int:
    j = tables.cron_jobs
    if held is None:
        values = {**fields, "project_id": project_id, "name": name, "owner_id": user_id, "updated_by": user_id}
        await conn.execute(insert(j).values(**values))
        return 1
    revision = held.revision + 1
    await conn.execute(
        update(j)
        .where(j.c.id == held.id)
        .values(**fields, revision=revision, updated_by=user_id, updated_at=func.now())
    )
    return revision


async def pause(conn: AsyncConnection, job_id: int, by: int | None, reason: str | None) -> None:
    j = tables.cron_jobs
    await conn.execute(
        update(j).where(j.c.id == job_id).values(paused_at=func.now(), paused_by=by, paused_reason=reason)
    )


async def resume(conn: AsyncConnection, job_id: int) -> None:
    j = tables.cron_jobs
    values = {"paused_at": None, "paused_by": None, "paused_reason": None, "resumed_at": func.now()}
    await conn.execute(update(j).where(j.c.id == job_id).values(**values))


async def remove(conn: AsyncConnection, job_id: int) -> None:
    await conn.execute(delete(tables.cron_jobs).where(tables.cron_jobs.c.id == job_id))


def _fire_select() -> Select:
    f, actor = tables.cron_fires, aliased(tables.users)
    return select(f.c.job_id, *(f.c[key] for key in FIRE_KEYS), actor.c.login.label("actor")).outerjoin(
        actor, actor.c.id == f.c.actor_id
    )


async def add_fire(
    conn: AsyncConnection,
    job_id: int,
    scheduled_for: datetime,
    *,
    manual: bool = False,
    actor_id: int | None = None,
    hook: bool = False,
) -> dict | None:
    f = tables.cron_fires
    query = (
        pg_insert(f)
        .values(job_id=job_id, scheduled_for=scheduled_for, manual=manual, actor_id=actor_id, hook=hook)
        .on_conflict_do_nothing(constraint="cron_fires_job_id_scheduled_for_key")
        .returning(f.c.id)
    )
    fire_id = (await conn.execute(query)).scalar_one_or_none()
    if fire_id is None:
        return None
    return dict((await conn.execute(_fire_select().where(f.c.id == fire_id))).one()._mapping)


async def fires(conn: AsyncConnection, job_id: int, limit: int) -> list[dict]:
    f = tables.cron_fires
    query = _fire_select().where(f.c.job_id == job_id).order_by(f.c.scheduled_for.desc(), f.c.id.desc()).limit(limit)
    return [dict(row._mapping) for row in await conn.execute(query)]


async def last_fires(conn: AsyncConnection, job_ids: list[int]) -> dict[int, dict]:
    if not job_ids:
        return {}
    f = tables.cron_fires
    query = (
        _fire_select()
        .where(f.c.job_id.in_(job_ids))
        .ext(distinct_on(f.c.job_id))
        .order_by(f.c.job_id, f.c.scheduled_for.desc(), f.c.id.desc())
    )
    return {row.job_id: dict(row._mapping) for row in await conn.execute(query)}


async def live_ids(conn: AsyncConnection) -> list[int]:
    j, p = tables.cron_jobs, tables.projects
    query = (
        select(j.c.id)
        .join(p, p.c.id == j.c.project_id)
        .where(j.c.paused_at.is_(None), p.c.archived_at.is_(None))
        .order_by(j.c.id)
    )
    return list((await conn.execute(query)).scalars())


async def held(conn: AsyncConnection, job_id: int) -> Job | None:
    j = tables.cron_jobs
    query = _select().where(j.c.id == job_id).with_for_update(of=j, skip_locked=True)
    row = (await conn.execute(query)).one_or_none()
    return None if row is None else _job(row)


async def last_scheduled(conn: AsyncConnection, job_id: int) -> datetime | None:
    f = tables.cron_fires
    query = select(func.max(f.c.scheduled_for)).where(f.c.job_id == job_id, f.c.manual.is_(False))
    return (await conn.execute(query)).scalar_one()


async def pending_fires(conn: AsyncConnection, job_id: int) -> list[dict]:
    f = tables.cron_fires
    query = _fire_select().where(f.c.job_id == job_id, f.c.outcome.is_(None)).order_by(f.c.scheduled_for, f.c.id)
    return [dict(row._mapping) for row in await conn.execute(query)]


async def settle_fire(
    conn: AsyncConnection, fire_id: int, outcome: str, reason: str | None = None, run_id: int | None = None
) -> None:
    f = tables.cron_fires
    values = {"outcome": outcome, "reason": reason, "run_id": run_id, "handled_at": func.now()}
    await conn.execute(update(f).where(f.c.id == fire_id).values(**values))
