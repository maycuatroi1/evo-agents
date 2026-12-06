"""The SQL of account pools (``evo_agents.hub.server.accounts.service.pools`` says what a pool is): the pools of a
project, their accounts and the agents that use them, and the writes of a pool and its list of accounts."""

from __future__ import annotations

from sqlalchemy import delete, exists, func, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.accounts.models.pools import MEMBER_KINDS
from evo_agents.hub.tables import core as tables


async def pools(conn: AsyncConnection, project_id: int) -> list:
    p = tables.account_pools
    return list(
        (await conn.execute(select(p).where(p.c.project_id == project_id).order_by(func.lower(p.c.name)))).all()
    )


async def pool_row(conn: AsyncConnection, project_id: int, name: str, *, lock: bool = False):
    p = tables.account_pools
    query = select(p).where(p.c.project_id == project_id, func.lower(p.c.name) == name.lower())
    return (await conn.execute(query.with_for_update(of=p) if lock else query)).one_or_none()


async def member_rows(conn: AsyncConnection, pool_ids: list[int]) -> list:
    m, s, a, u, owner, ap, pa = (
        tables.account_pool_members,
        tables.secrets,
        tables.accounts,
        tables.users.alias("adder"),
        tables.users.alias("owner"),
        tables.agent_profiles,
        tables.provider_accounts,
    )
    query = (
        select(
            m.c.pool_id,
            m.c.added_at,
            u.c.login.label("added_by"),
            s.c.id,
            s.c.name,
            s.c.kind,
            s.c.env_var,
            s.c.expires_at,
            owner.c.login.label("owner"),
            ap.c.handle.label("agent"),
            pa.c.provider.label("catalog"),
            a.c.paused_at,
            (a.c.cooldown_until > func.now()).label("cooling"),
            a.c.cooldown_until,
            a.c.last_usage,
        )
        .select_from(
            m.join(s, s.c.id == m.c.secret_id)
            .join(u, u.c.id == m.c.added_by)
            .outerjoin(owner, owner.c.id == s.c.owner_id)
            .outerjoin(ap, ap.c.id == s.c.profile_id)
            .outerjoin(pa, pa.c.secret_id == s.c.id)
            .outerjoin(a, a.c.secret_id == s.c.id)
        )
        .where(m.c.pool_id.in_(pool_ids), s.c.deleted_at.is_(None))
        .order_by(s.c.name, s.c.id)
    )
    return list((await conn.execute(query)).all())


async def users_of(conn: AsyncConnection, pool_ids: list[int]) -> list:
    ap = tables.agent_profiles
    query = select(ap.c.account_pool_id, ap.c.handle).where(ap.c.account_pool_id.in_(pool_ids)).order_by(ap.c.handle)
    return list(await conn.execute(query))


async def logins(conn: AsyncConnection, user_ids: set[int]) -> dict[int, str]:
    u = tables.users
    return dict((await conn.execute(select(u.c.id, u.c.login).where(u.c.id.in_(user_ids)))).all())


async def name_taken(conn: AsyncConnection, project_id: int, name: str) -> bool:
    p = tables.account_pools
    return bool(
        await conn.scalar(select(exists().where(p.c.project_id == project_id, func.lower(p.c.name) == name.lower())))
    )


async def create(conn: AsyncConnection, project_id: int, created_by: int, values: dict) -> int:
    p = tables.account_pools
    return (
        await conn.execute(insert(p).values(project_id=project_id, created_by=created_by, **values).returning(p.c.id))
    ).scalar_one()


async def set_policy(conn: AsyncConnection, pool_id: int, values: dict):
    p = tables.account_pools
    return (
        await conn.execute(
            p.update()
            .where(p.c.id == pool_id)
            .values(**values)
            .returning(p.c.strategy, p.c.hard_reserve_pct, p.c.five_hour_ceiling_pct)
        )
    ).one()


async def agents_using(conn: AsyncConnection, pool_id: int) -> list[str]:
    ap = tables.agent_profiles
    return list((await conn.execute(select(ap.c.handle).where(ap.c.account_pool_id == pool_id))).scalars().all())


async def delete_pool(conn: AsyncConnection, pool_id: int) -> None:
    m = tables.account_pool_members
    await conn.execute(delete(m).where(m.c.pool_id == pool_id))
    await conn.execute(delete(tables.account_pools).where(tables.account_pools.c.id == pool_id))


def _addable(name: str):
    s = tables.secrets
    return select(s.c.id, s.c.name, s.c.kind).where(
        s.c.name == name, s.c.kind.in_(MEMBER_KINDS), s.c.deleted_at.is_(None)
    )


async def own_secret(conn: AsyncConnection, owner_id: int, name: str):
    s = tables.secrets
    return (await conn.execute(_addable(name).where(s.c.owner_id == owner_id))).one_or_none()


async def agent_secret(conn: AsyncConnection, project_id: int, handle: str, name: str):
    s, ap = tables.secrets, tables.agent_profiles
    owner = select(ap.c.id).where(ap.c.project_id == project_id, ap.c.handle == handle).scalar_subquery()
    return (await conn.execute(_addable(name).where(s.c.profile_id == owner))).one_or_none()


async def same_named(conn: AsyncConnection, pool_id: int, name: str) -> list[int]:
    m, s = tables.account_pool_members, tables.secrets
    same = select(m.c.secret_id).join_from(m, s, s.c.id == m.c.secret_id)
    same = same.where(m.c.pool_id == pool_id, s.c.name == name, s.c.deleted_at.is_(None))
    return list((await conn.execute(same)).scalars().all())


async def add_member(conn: AsyncConnection, pool_id: int, secret_id: int, added_by: int) -> None:
    m = tables.account_pool_members
    await conn.execute(insert(m).values(pool_id=pool_id, secret_id=secret_id, added_by=added_by))


async def remove_member(conn: AsyncConnection, pool_id: int, secret_id: int) -> bool:
    m = tables.account_pool_members
    gone = await conn.execute(
        delete(m).where(m.c.pool_id == pool_id, m.c.secret_id == secret_id).returning(m.c.secret_id)
    )
    return gone.scalar_one_or_none() is not None


async def attach(conn: AsyncConnection, profile_id: int, pool_id: int | None) -> None:
    ap = tables.agent_profiles
    await conn.execute(ap.update().values(account_pool_id=pool_id).where(ap.c.id == profile_id))
