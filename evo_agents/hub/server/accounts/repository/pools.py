"""The SQL of account pools (``evo_agents.hub.server.accounts.service.pools`` says what a pool is): the pools of a
project, their accounts and the agents that use them, and the writes of a pool and its list of accounts."""

from __future__ import annotations

from sqlalchemy import delete, exists, func, literal, not_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.accounts import DEFAULT_POLICY
from evo_agents.hub.server.accounts.models.pools import DEFAULT_PREFIX, MEMBER_KINDS
from evo_agents.hub.server.accounts.repository.choice import policy_columns
from evo_agents.hub.tables import core as tables


async def pools(conn: AsyncConnection, project_id: int) -> list:
    p = tables.account_pools
    query = select(p).where(p.c.project_id == project_id, not_(p.c.is_default)).order_by(func.lower(p.c.name))
    return list((await conn.execute(query)).all())


async def pool_row(conn: AsyncConnection, project_id: int, name: str, *, lock: bool = False):
    p = tables.account_pools
    query = select(p).where(p.c.project_id == project_id, func.lower(p.c.name) == name.lower(), not_(p.c.is_default))
    return (await conn.execute(query.with_for_update(of=p) if lock else query)).one_or_none()


async def default_row(conn: AsyncConnection, project_id: int, owner_id: int, *, lock: bool = False):
    p = tables.account_pools
    query = select(p).where(p.c.project_id == project_id, p.c.owner_id == owner_id, p.c.is_default)
    return (await conn.execute(query.with_for_update(of=p) if lock else query)).one_or_none()


def _account_rows(source, *keys):
    s, a, owner, ap, pa = (
        tables.secrets,
        tables.accounts,
        tables.users.alias("owner"),
        tables.agent_profiles,
        tables.provider_accounts,
    )
    return (
        select(
            *keys,
            s.c.id,
            s.c.name,
            s.c.kind,
            s.c.env_var,
            s.c.expires_at,
            owner.c.login.label("owner"),
            ap.c.handle.label("agent"),
            pa.c.provider.label("catalog"),
            func.coalesce(a.c.weight, 1).label("weight"),
            func.coalesce(a.c.priority, 0).label("priority"),
            a.c.paused_at,
            (a.c.cooldown_until > func.now()).label("cooling"),
            a.c.cooldown_until,
            a.c.last_usage,
        )
        .select_from(
            source.outerjoin(owner, owner.c.id == s.c.owner_id)
            .outerjoin(ap, ap.c.id == s.c.profile_id)
            .outerjoin(pa, pa.c.secret_id == s.c.id)
            .outerjoin(a, a.c.secret_id == s.c.id)
        )
        .where(s.c.deleted_at.is_(None))
        .order_by(s.c.name, s.c.id)
    )


async def member_rows(conn: AsyncConnection, pool_ids: list[int]) -> list:
    m, s, u = tables.account_pool_members, tables.secrets, tables.users.alias("adder")
    source = m.join(s, s.c.id == m.c.secret_id).join(u, u.c.id == m.c.added_by)
    query = _account_rows(source, m.c.pool_id, m.c.added_at, u.c.login.label("added_by"))
    return list((await conn.execute(query.where(m.c.pool_id.in_(pool_ids)))).all())


def _bound(project_id: int):
    s, b = tables.secrets, tables.secret_bindings
    return select(b.c.secret_id).where(b.c.secret_id == s.c.id, b.c.project_id == project_id).exists()


async def own_rows(conn: AsyncConnection, pool_id: int, project_id: int, owner_id: int) -> list:
    s, u = tables.secrets, tables.users.alias("adder")
    source = s.join(u, u.c.id == s.c.owner_id)
    keys = (literal(pool_id).label("pool_id"), s.c.created_at.label("added_at"), u.c.login.label("added_by"))
    query = _account_rows(source, *keys).where(
        s.c.owner_id == owner_id, s.c.profile_id.is_(None), s.c.kind.in_(MEMBER_KINDS), _bound(project_id)
    )
    return list((await conn.execute(query)).all())


async def agents_with_accounts(conn: AsyncConnection, project_id: int) -> list:
    s, ap = tables.secrets, tables.agent_profiles
    held = select(s.c.id).where(s.c.profile_id == ap.c.id, s.c.kind.in_(MEMBER_KINDS), s.c.deleted_at.is_(None))
    query = select(ap.c.id, ap.c.handle, ap.c.created_by, ap.c.created_at).where(
        ap.c.project_id == project_id, ap.c.deleted_at.is_(None), held.exists()
    )
    return list((await conn.execute(query.order_by(ap.c.handle))).all())


async def agent_rows(conn: AsyncConnection, profile_ids: list[int]) -> list:
    s, held, adder = tables.secrets, tables.agent_profiles.alias("held_by"), tables.users.alias("adder")
    source = s.join(held, held.c.id == s.c.profile_id).join(adder, adder.c.id == held.c.created_by)
    keys = ((-held.c.id).label("pool_id"), s.c.created_at.label("added_at"), adder.c.login.label("added_by"))
    query = _account_rows(source, *keys).where(held.c.id.in_(profile_ids), s.c.kind.in_(MEMBER_KINDS))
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
    changed = p.update().where(p.c.id == pool_id).values(**values, updated_at=func.now())
    return (await conn.execute(changed.returning(*policy_columns(p)))).one()


async def put_default(conn: AsyncConnection, project_id: int, owner_id: int, login: str, values: dict) -> None:
    p = tables.account_pools
    set_ = {**values, "updated_at": func.now()}
    made = insert(p).values(
        project_id=project_id,
        owner_id=owner_id,
        created_by=owner_id,
        is_default=True,
        name=DEFAULT_PREFIX + login,
        **set_,
    )
    upsert = made.on_conflict_do_update(
        index_elements=[p.c.project_id, p.c.owner_id],
        index_where=p.c.is_default,
        set_={**set_, "name": made.excluded.name},
    )
    await conn.execute(upsert)


async def reset_default(conn: AsyncConnection, project_id: int, owner_id: int) -> bool:
    p = tables.account_pools
    reset = (
        p.update()
        .where(p.c.project_id == project_id, p.c.owner_id == owner_id, p.c.is_default, p.c.updated_at.is_not(None))
        .values(**DEFAULT_POLICY, updated_at=None)
        .returning(p.c.id)
    )
    return (await conn.execute(reset)).first() is not None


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
