"""The SQL of the choice of an account for a run (``evo_agents.hub.server.accounts.service.choice`` says how it
chooses): the policies of the pools it chooses by, the accounts rows it locks and weighs, what a run took, a choice
recorded, and the cooldowns of an account."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, case, func, not_, null, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.accounts import DEFAULT_POLICY
from evo_agents.hub.server.accounts.models.choice import DISABLED_REASON, RELOGIN_REASON, Choice
from evo_agents.hub.tables import core as tables


def policy_columns(pools) -> tuple:
    return tuple(pools.c[name] for name in DEFAULT_POLICY)


async def _policy(conn: AsyncConnection, *where) -> dict:
    row = (await conn.execute(select(*policy_columns(tables.account_pools)).where(*where))).one_or_none()
    return dict(row._mapping) if row is not None else dict(DEFAULT_POLICY)


async def account_policy(conn: AsyncConnection, owner_id: int, project_id: int) -> dict:
    ap = tables.account_pools
    return await _policy(conn, ap.c.is_default, ap.c.owner_id == owner_id, ap.c.project_id == project_id)


async def pool_policy(conn: AsyncConnection, pool_id: int | None) -> dict:
    if pool_id is None:
        return dict(DEFAULT_POLICY)
    return await _policy(conn, tables.account_pools.c.id == pool_id)


def _accounts_of(ordered: list[int]):
    a = tables.accounts
    return (
        select(
            a.c.secret_id,
            a.c.weight,
            a.c.priority,
            a.c.paused_at,
            a.c.rotation,
            (a.c.cooldown_until > func.now()).label("cooling"),
            a.c.cooldown_until,
            a.c.cooldown_reason,
            a.c.last_usage,
        )
        .where(a.c.secret_id.in_(ordered))
        .order_by(a.c.secret_id)
    )


async def lock_accounts(conn: AsyncConnection, ordered: list[int]) -> list:
    a = tables.accounts
    await conn.execute(insert(a).values([{"secret_id": i} for i in ordered]).on_conflict_do_nothing())
    return list((await conn.execute(_accounts_of(ordered).with_for_update())).all())


async def read_accounts(conn: AsyncConnection, ordered: list[int]) -> list:
    return list((await conn.execute(_accounts_of(ordered))).all())


async def kept(conn: AsyncConnection, run_id: int) -> dict[str, int]:
    ra, r = tables.run_accounts, tables.runs
    resumed = select(r.c.resume_of_run_id).where(r.c.id == run_id).scalar_subquery()
    rows = await conn.execute(
        select(ra.c.env_var, ra.c.secret_id)
        .where(ra.c.run_id.in_([run_id, resumed]))
        .order_by((ra.c.run_id == run_id).desc())
    )
    found: dict[str, int] = {}
    for row in rows:
        found.setdefault(row.env_var, row.secret_id)
    return found


async def left_cooling(conn: AsyncConnection, run_id: int) -> set[str]:
    ra, r, a = tables.run_accounts, tables.runs, tables.accounts
    resumed = select(r.c.resume_of_run_id).where(r.c.id == run_id).scalar_subquery()
    own = select(ra.c.env_var).where(ra.c.run_id == run_id)
    rows = await conn.execute(
        select(ra.c.env_var)
        .join(a, a.c.secret_id == ra.c.secret_id)
        .where(
            ra.c.run_id == resumed,
            ra.c.env_var.not_in(own),
            ra.c.how.is_distinct_from("manual"),
            a.c.cooldown_until > func.now(),
        )
    )
    return set(rows.scalars())


async def record(
    conn: AsyncConnection, run_id: int, env_var: str, choice: Choice, failovers: int | None = None
) -> None:
    a, ra = tables.accounts, tables.run_accounts
    assert choice.secret is not None
    values: dict = {"last_leased_at": func.now()}
    if choice.rotation is not None:
        values["rotation"] = choice.rotation
    await conn.execute(update(a).where(a.c.secret_id == choice.secret.id).values(**values))
    took = {"secret_id": choice.secret.id, "how": choice.how, "chosen_at": func.now()}
    if failovers is not None:
        took["failovers"] = failovers
    statement = insert(ra).values(run_id=run_id, env_var=env_var, **took)
    await conn.execute(statement.on_conflict_do_update(index_elements=[ra.c.run_id, ra.c.env_var], set_=took))


async def taken(conn: AsyncConnection, run_id: int, env_var: str) -> tuple[int | None, str | None, int]:
    ra, r = tables.run_accounts, tables.runs
    resumed = select(r.c.resume_of_run_id).where(r.c.id == run_id).scalar_subquery()
    row = (
        await conn.execute(
            select(ra.c.run_id, ra.c.secret_id, ra.c.how, ra.c.failovers)
            .where(ra.c.run_id.in_([run_id, resumed]), ra.c.env_var == env_var)
            .order_by((ra.c.run_id == run_id).desc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None, None, 0
    return row.secret_id, row.how, row.failovers if row.run_id == run_id else 0


async def cool(conn: AsyncConnection, secret_id: int, until: datetime, reason: str) -> datetime:
    a = tables.accounts
    statement = (
        update(a)
        .where(a.c.secret_id == secret_id)
        .values(
            cooldown_until=func.greatest(func.coalesce(a.c.cooldown_until, until), until),
            cooldown_reason=case(
                (
                    and_(
                        a.c.cooldown_until > func.now(),
                        a.c.cooldown_reason.startswith(DISABLED_REASON, autoescape=True),
                    ),
                    a.c.cooldown_reason,
                ),
                else_=reason,
            ),
            updated_at=func.now(),
        )
        .returning(a.c.cooldown_until)
    )
    return (await conn.execute(statement)).scalar_one()


async def clear_relogin(conn: AsyncConnection, secret_id: int) -> None:
    a = tables.accounts
    await conn.execute(
        update(a)
        .where(a.c.secret_id == secret_id, a.c.cooldown_reason == RELOGIN_REASON)
        .values(cooldown_until=None, cooldown_reason=None, updated_at=func.now())
    )


async def end_cooldown(conn: AsyncConnection, secret_id: int) -> bool:
    a = tables.accounts
    ended = await conn.execute(
        update(a)
        .where(
            a.c.secret_id == secret_id,
            or_(
                a.c.cooldown_until > func.now(),
                a.c.cooldown_reason.startswith(DISABLED_REASON, autoescape=True),
            ),
            or_(a.c.cooldown_reason.is_(None), not_(a.c.cooldown_reason.startswith(RELOGIN_REASON, autoescape=True))),
        )
        .values(cooldown_until=None, cooldown_reason=None, last_usage=null(), last_usage_at=None, updated_at=func.now())
    )
    return ended.rowcount > 0


async def revoke_secret_lease(conn: AsyncConnection, run_id: int, secret_id: int) -> None:
    cl = tables.credential_leases
    await conn.execute(
        update(cl)
        .where(
            cl.c.run_id == run_id,
            cl.c.secret_id == secret_id,
            cl.c.provider == "secret",
            cl.c.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
