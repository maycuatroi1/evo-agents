"""The hub's rows srs reads about people and runs: members by login, the grants of a project, the notices a member
was sent, and the kind and state of a run."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def user_id(conn: AsyncConnection, login: str) -> int | None:
    u = tables.users
    return (await conn.execute(select(u.c.id).where(u.c.login == login))).scalar_one_or_none()


async def named(conn: AsyncConnection, logins: Iterable[str]) -> set[int]:
    u = tables.users
    rows = await conn.execute(select(u.c.id).where(func.lower(u.c.login).in_([login.lower() for login in logins])))
    return set(rows.scalars())


async def members(conn: AsyncConnection, project_id: int, logins: set[str]) -> set[int]:
    u, g = tables.users, tables.grants
    query = (
        select(u.c.id)
        .join_from(u, g, g.c.user_id == u.c.id)
        .where(g.c.project_id == project_id, func.lower(u.c.login).in_(sorted(logins)))
    )
    return set((await conn.execute(query)).scalars())


async def grants(conn: AsyncConnection, project_id: int) -> list:
    g = tables.grants
    query = select(g.c.user_id, g.c.role, g.c.max_level).where(g.c.project_id == project_id).order_by(g.c.user_id)
    return list(await conn.execute(query))


async def roles(conn: AsyncConnection, project_id: int, ids: set[int]) -> dict[int, str]:
    g = tables.grants
    query = select(g.c.user_id, g.c.role).where(g.c.project_id == project_id, g.c.user_id.in_(ids or [0]))
    return {row.user_id: row.role for row in await conn.execute(query)}


async def logins_and_roles(conn: AsyncConnection, project_id: int, ids: set[int]) -> list:
    u, g = tables.users, tables.grants
    query = (
        select(u.c.id, u.c.login, g.c.role)
        .join_from(u, g, (g.c.user_id == u.c.id) & (g.c.project_id == project_id), isouter=True)
        .where(u.c.id.in_(ids or [0]))
    )
    return list(await conn.execute(query))


async def noticed(conn: AsyncConnection, user_id: int, kind: str, details: dict[str, str]) -> bool:
    n = tables.notifications
    held = [n.c.details[name].astext == value for name, value in details.items()]
    query = select(n.c.id).where(n.c.user_id == user_id, n.c.notice_kind == kind, *held).limit(1)
    return (await conn.execute(query)).first() is not None


async def replace_waiting(conn: AsyncConnection, user_id: int, kind: str, details: dict[str, str], reason: str) -> int:
    n, d = tables.notifications, tables.notification_deliveries
    held = [n.c.details[name].astext == value for name, value in details.items()]
    found = (
        select(d.c.id)
        .join(n, n.c.id == d.c.notification_id)
        .where(
            n.c.user_id == user_id,
            n.c.notice_kind == kind,
            ~n.c.details.has_key("case_key"),
            d.c.state.in_(("pending", "digest")),
            d.c.edit_of.is_(None),
            or_(d.c.channel_id.is_not(None), d.c.device_id.is_not(None)),  # the web's delivery is no message
            *held,
        )
        .with_for_update(of=d, skip_locked=True)
    )
    ids = list((await conn.execute(found)).scalars())
    if ids:
        failed = update(d).values(state="failed", last_error=reason).where(d.c.id.in_(ids))
        await conn.execute(failed)
    return len(ids)


async def run(conn: AsyncConnection, run_id: int):
    r = tables.runs
    return (await conn.execute(select(r.c.kind, r.c.profile_id, r.c.dispatched_by).where(r.c.id == run_id))).one()


async def run_state(conn: AsyncConnection, run_id: int) -> str | None:
    r = tables.runs
    return await conn.scalar(select(r.c.state).where(r.c.id == run_id))


__all__ = [
    "grants",
    "logins_and_roles",
    "members",
    "named",
    "noticed",
    "roles",
    "replace_waiting",
    "run",
    "run_state",
    "user_id",
]
