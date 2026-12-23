"""The env accounts of an agent's account pool, as a run of the agent in pool mode is leased them
(``credentials.survey_run``; ``evo_agents.hub.server.accounts.service.pools``)."""

from __future__ import annotations

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.account_providers import MODEL_ENV_VARS
from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables


def allowed_for(principal):
    s = tables.secrets
    return or_(~s.c.owner_only, s.c.owner_id == principal)


def for_run_principal():
    r = tables.runs
    return allowed_for(func.coalesce(r.c.principal_id, r.c.dispatched_by))


def picked_for_run():
    ra, s = tables.run_accounts, tables.secrets
    return exists().where(s.c.id == ra.c.secret_id, for_run_principal()).correlate(ra, tables.runs)


def pool_env_accounts(pool_id: int, principal_id: int, *, lock: bool):
    s, m = tables.secrets, tables.account_pool_members
    statement = (
        select(
            s.c.id,
            s.c.name,
            s.c.kind,
            s.c.env_var,
            s.c.sealed,
            s.c.nonce,
            s.c.key_id,
            s.c.expires_at,
            s.c.environment,
            s.c.owner_id,
            s.c.profile_id,
            func.coalesce(s.c.expires_at <= func.now(), False).label("ended"),
        )
        .join(m, m.c.secret_id == s.c.id)
        .where(m.c.pool_id == pool_id, s.c.kind == "env", s.c.deleted_at.is_(None), allowed_for(principal_id))
        .order_by(s.c.name)
    )
    return statement.with_for_update(read=True, of=s) if lock else statement


def usable_member(env_vars: tuple[str, ...] = MODEL_ENV_VARS, *, providers: bool = True):
    m, s, a, ap, r = (
        tables.account_pool_members,
        tables.secrets,
        tables.accounts,
        tables.agent_profiles.alias("of_run"),
        tables.runs,
    )
    kinds = [s.c.kind == PROVIDER_KIND] if providers else []
    return exists().where(
        ap.c.id == r.c.profile_id,
        m.c.pool_id == ap.c.account_pool_id,
        s.c.id == m.c.secret_id,
        for_run_principal(),
        s.c.deleted_at.is_(None),
        or_(
            s.c.expires_at.is_(None),
            s.c.expires_at > func.now(),
            exists().where(a.c.secret_id == s.c.id, a.c.oauth_sealed.is_not(None)),
        ),
        or_(*kinds, and_(s.c.kind == "env", s.c.env_var.in_(env_vars))),
        ~exists().where(
            a.c.secret_id == s.c.id,
            or_(a.c.paused_at.is_not(None), a.c.cooldown_until > func.now()),
        ),
    )


def picked_cooling():
    ra, a, r = tables.run_accounts, tables.accounts, tables.runs
    return exists().where(
        ra.c.run_id == r.c.id,
        ra.c.how == "manual",
        a.c.secret_id == ra.c.secret_id,
        or_(a.c.paused_at.is_not(None), a.c.cooldown_until > func.now()),
    )


def claim_gate():
    from evo_agents.hub.server.agents.repository import (
        placement as agent_placement,
    )

    r, ra = tables.runs, tables.run_accounts
    took = exists().where(ra.c.run_id == r.c.id, picked_for_run())
    return or_(
        ~agent_placement.pooled_run(),
        r.c.kind.in_((*runs.CURATOR_KINDS, "browser", "command")),
        and_(~picked_cooling(), or_(took, usable_member())),
    )


async def is_pooled(conn: AsyncConnection, run_id: int) -> bool:
    r, ap = tables.runs, tables.agent_profiles
    query = (
        select(ap.c.id)
        .join_from(r, ap, ap.c.id == r.c.profile_id)
        .where(r.c.id == run_id, r.c.kind.not_in((*runs.CURATOR_KINDS, "browser", "command")))
    )
    return (await conn.execute(query)).scalar_one_or_none() is not None
