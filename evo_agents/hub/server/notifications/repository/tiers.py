"""The SQL of the tiers of chat channels (``service.channel_tiers``): a member's channels, the defaults a project's
admins chose (project_notification_defaults, schema 0300), how many notifications a member got of each kind lately,
and the projects a member holds a grant on. What a member chose is a row of notification_preferences, which
``evo_agents.hub.server.push.repository`` reads and writes."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def channels_of(conn: AsyncConnection, user_id: int, *, enabled_only: bool = False) -> list:
    c = tables.notification_channels
    query = select(c.c.id, c.c.kind, c.c.enabled).where(c.c.user_id == user_id)
    if enabled_only:
        query = query.where(c.c.enabled)
    return list((await conn.execute(query.order_by(c.c.kind))).all())


async def project_defaults(conn: AsyncConnection, project_id: int):
    d, u = tables.project_notification_defaults, tables.users
    query = (
        select(d.c.channel_tiers, u.c.login.label("updated_by"), d.c.updated_at)
        .select_from(d.outerjoin(u, u.c.id == d.c.updated_by))
        .where(d.c.project_id == project_id)
    )
    return (await conn.execute(query)).one_or_none()


async def set_project_defaults(conn: AsyncConnection, project_id: int, channel_tiers: dict, user_id: int) -> None:
    d = tables.project_notification_defaults
    values = {"channel_tiers": channel_tiers, "updated_by": user_id}
    written = pg_insert(d).values(project_id=project_id, **values)
    written = written.on_conflict_do_update(
        constraint="project_notification_defaults_pkey", set_={**values, "updated_at": func.now()}
    )
    await conn.execute(written)


async def recent_counts(conn: AsyncConnection, user_id: int, days: int) -> list:
    n = tables.notifications
    kind = func.coalesce(n.c.notice_kind, n.c.kind)
    count = func.count()
    query = (
        select(kind.label("kind"), count.label("count"))
        .where(n.c.user_id == user_id, n.c.created_at > func.now() - timedelta(days=days))
        .group_by(kind)
        .order_by(count.desc(), kind)
    )
    return list((await conn.execute(query)).all())


async def granted_projects(conn: AsyncConnection, user_id: int) -> list:
    g, p = tables.grants, tables.projects
    query = select(p.c.id, p.c.name).join_from(g, p, p.c.id == g.c.project_id).where(g.c.user_id == user_id)
    return list((await conn.execute(query.order_by(p.c.name))).all())
