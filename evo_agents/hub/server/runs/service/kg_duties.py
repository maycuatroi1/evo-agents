"""The projects whose knowledge graph a worker keeps fresh, and the refusal of a worker that is not on duty for one."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.hub_admin.service import settings as hub_settings
from evo_agents.hub.server.runs.models import KgDuty
from evo_agents.hub.tables import core as tables

NIGHT_SHIFT = "night_shift"


def keeper(s):
    w, wp, pl, a = tables.workers, tables.worker_projects, tables.worker_pools, tables.agent_profiles
    # correlated by hand: SQLAlchemy would add ``s`` to these subqueries' FROM lists, a row per schedule
    home = (
        select(pl.c.id)
        .join(a, a.c.id == pl.c.agent_id)
        .where(a.c.project_id == s.c.project_id, a.c.is_default, a.c.deleted_at.is_(None))
        .correlate(s)
        .scalar_subquery()
    )
    fresh = w.c.last_heartbeat_at > func.now() - timedelta(seconds=runs.OFFLINE_AFTER_SECONDS)
    node = select(func.min(w.c.id)).where(
        w.c.pool_id == home,
        w.c.revoked_at.is_(None),
        exists().where(wp.c.worker_id == w.c.id, wp.c.project_id == s.c.project_id).correlate(s, w),
        fresh,
    )
    return node.correlate(s).scalar_subquery()


def kept_by(s, worker_id):
    return keeper(s) == worker_id


async def keeper_of(conn: AsyncConnection, schedule_id: int) -> int | None:
    s = tables.schedules
    return (await conn.execute(select(keeper(s)).where(s.c.id == schedule_id))).scalar_one_or_none()


def _duties(worker_id: int):
    s, wp, p, i = tables.schedules, tables.worker_projects, tables.projects, tables.kg_ingests
    received = select(func.max(i.c.received_at)).where(i.c.project_id == s.c.project_id).scalar_subquery()
    serves = exists().where(wp.c.worker_id == worker_id, wp.c.project_id == s.c.project_id)
    return (
        select(p.c.name.label("project"), received.label("received_at"))
        .join_from(s, p, p.c.id == s.c.project_id)
        .where(
            kept_by(s, worker_id),
            s.c.kind == NIGHT_SHIFT,
            serves,
            hub_settings.feature_on("kg", s.c.project_id),
        )
        .order_by(p.c.name)
    )


async def kg_duties(conn: AsyncConnection, worker_id: int) -> list[KgDuty]:
    return [KgDuty(**row._mapping) for row in await conn.execute(_duties(worker_id))]


async def duty_refusal(conn: AsyncConnection, worker_id: int, worker: str, project: str) -> str | None:
    p, wp, s = tables.projects, tables.worker_projects, tables.schedules
    row = (
        await conn.execute(
            select(
                exists().where(wp.c.worker_id == worker_id, wp.c.project_id == p.c.id).label("serves"),
                exists()
                .where(s.c.project_id == p.c.id, s.c.kind == NIGHT_SHIFT, kept_by(s, worker_id))
                .label("on_duty"),
            ).where(p.c.name == project)
        )
    ).one_or_none()
    if row is None or not row.serves:
        return f"worker {worker} does not serve project {project}: it may not touch its knowledge graph"
    if not row.on_duty:
        return (
            f"worker {worker} is not on duty for the night shift of project {project}: only one node of "
            "the pool of its default agent keeps its knowledge graph fresh"
        )
    return None
