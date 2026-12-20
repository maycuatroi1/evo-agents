"""The SQL of what a member reads of their accounts at work: the figures of their accounts (the runs that took each
and the cost of the runs it served, the runs that hold it, its last usage) and the accounts a run took, with its usage limits
(``evo_agents.hub.server.accounts.service.views`` says what they mean). Never a value: no query here reads one."""

from __future__ import annotations

from sqlalchemy import Numeric, and_, case, cast, func, or_, select, union
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.account_providers import MODEL_ENV_VARS
from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.gateway_runs import GATEWAY
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.models.views import DAY, MAX_SWITCHES, RUNTIME_MODEL_VARS, TAKEN_BY, WEEK
from evo_agents.hub.tables import core as tables


def month_start():
    return func.timezone("UTC", func.date_trunc("month", func.timezone("UTC", func.now())))


def usage_cost(usage):
    total, other = usage["total_cost_usd"], usage["cost"]
    return case(
        (func.jsonb_typeof(total) == "number", func.greatest(cast(total, Numeric), 0)),
        (func.jsonb_typeof(other) == "number", func.greatest(cast(other, Numeric), 0)),
        else_=0,
    )


def owned(owner, secret_ids: list[int] | None):
    s = tables.secrets
    found = select(s.c.id).where(owner, s.c.kind.in_(("env", PROVIDER_KIND)), s.c.deleted_at.is_(None))
    return found if secret_ids is None else found.where(s.c.id.in_(secret_ids))


def served(run_ids):
    cl, s, r = tables.credential_leases, tables.secrets, tables.runs
    model = or_(s.c.kind == PROVIDER_KIND, and_(s.c.kind == "env", s.c.env_var.in_(MODEL_ENV_VARS)))
    runtime = or_(
        *(and_(r.c.runtime == name, s.c.env_var.in_(env_vars)) for name, env_vars in RUNTIME_MODEL_VARS.items())
    )
    rank = case((cl.c.provider == GATEWAY, 0), (runtime, 1), else_=2)
    return (
        select(cl.c.run_id, cl.c.secret_id)
        .ext(distinct_on(cl.c.run_id))
        .join_from(cl, s, s.c.id == cl.c.secret_id)
        .join(r, r.c.id == cl.c.run_id)
        .where(cl.c.provider.in_(TAKEN_BY), model, cl.c.run_id.in_(run_ids))
        .order_by(cl.c.run_id, rank, cl.c.id.desc())
        .subquery()
    )


def run_cost(took, r):
    paid = served(select(took.c.run_id))
    return paid, case((paid.c.secret_id == took.c.secret_id, usage_cost(r.c.usage)), else_=0)


def taken(owned):
    cl, r = tables.credential_leases, tables.runs
    took = (
        select(cl.c.secret_id, cl.c.run_id, func.min(cl.c.issued_at).label("at"))
        .where(cl.c.provider.in_(TAKEN_BY), cl.c.secret_id.in_(owned))
        .group_by(cl.c.secret_id, cl.c.run_id)
        .having(func.min(cl.c.issued_at) >= func.now() - WEEK)
        .subquery()
    )
    paid, cost = run_cost(took, r)
    recent = took.c.at >= func.now() - DAY
    return (
        select(
            took.c.secret_id,
            func.count().filter(recent).label("runs_24h"),
            func.count().label("runs_7d"),
            func.coalesce(func.sum(cost).filter(recent), 0).label("cost_24h"),
            func.coalesce(func.sum(cost), 0).label("cost_7d"),
        )
        .join_from(took, r, r.c.id == took.c.run_id)
        .outerjoin(paid, paid.c.run_id == took.c.run_id)
        .group_by(took.c.secret_id)
    )


def by_principal(owned, principal_id: int | None):
    cl, r, users = tables.credential_leases, tables.runs, tables.users
    principal = func.coalesce(cl.c.principal_id, r.c.dispatched_by)
    took = (
        select(cl.c.secret_id, cl.c.run_id, principal.label("principal_id"), func.min(cl.c.issued_at).label("at"))
        .join_from(cl, r, r.c.id == cl.c.run_id)
        .where(cl.c.provider.in_(TAKEN_BY), cl.c.secret_id.in_(owned))
        .group_by(cl.c.secret_id, cl.c.run_id, principal)
        .having(func.min(cl.c.issued_at) >= func.least(month_start(), func.now() - WEEK))
    )
    if principal_id is not None:
        took = took.where(principal == principal_id)
    took = took.subquery()
    paid, cost = run_cost(took, r)
    day, week, month = (took.c.at >= func.now() - DAY, took.c.at >= func.now() - WEEK, took.c.at >= month_start())
    return (
        select(
            took.c.secret_id,
            users.c.login,
            *(func.count().filter(when).label(f"runs_{span}") for span, when in (("24h", day), ("7d", week))),
            func.count().filter(month).label("runs_month"),
            *(
                func.coalesce(func.sum(cost).filter(when), 0).label(f"cost_{span}")
                for span, when in (("24h", day), ("7d", week), ("month", month))
            ),
        )
        .join_from(took, r, r.c.id == took.c.run_id)
        .outerjoin(paid, paid.c.run_id == took.c.run_id)
        .outerjoin(users, users.c.id == took.c.principal_id)
        .group_by(took.c.secret_id, users.c.login)
        .order_by(took.c.secret_id, users.c.login)
    )


def runs_of(secret_id: int, limit: int, offset: int):
    cl, r, projects, workers, ap, ra = (
        tables.credential_leases,
        tables.runs,
        tables.projects,
        tables.workers,
        tables.agent_profiles,
        tables.run_accounts,
    )
    took = (
        select(cl.c.run_id, func.min(cl.c.issued_at).label("at"))
        .where(cl.c.secret_id == secret_id, cl.c.provider.in_(TAKEN_BY))
        .group_by(cl.c.run_id)
        .order_by(func.min(cl.c.issued_at).desc(), cl.c.run_id.desc())
        .limit(limit)
        .offset(offset)
        .subquery()
    )
    paid = served(select(took.c.run_id))
    how = (
        select(ra.c.how)
        .where(ra.c.run_id == took.c.run_id, ra.c.secret_id == secret_id)
        .order_by(ra.c.env_var)
        .limit(1)
        .scalar_subquery()
    )
    return (
        select(
            took.c.run_id,
            took.c.at,
            projects.c.name.label("project"),
            ap.c.handle.label("agent"),
            workers.c.name.label("worker"),
            how.label("how"),
            case((paid.c.secret_id == secret_id, usage_cost(r.c.usage)), else_=0).label("cost"),
        )
        .join_from(took, r, r.c.id == took.c.run_id)
        .join(projects, projects.c.id == r.c.project_id)
        .outerjoin(workers, workers.c.id == r.c.worker_id)
        .outerjoin(ap, ap.c.id == r.c.profile_id)
        .outerjoin(paid, paid.c.run_id == took.c.run_id)
        .order_by(took.c.at.desc(), took.c.run_id.desc())
    )


def held(owned, principal_id: int | None):
    ra, cl, r, projects = tables.run_accounts, tables.credential_leases, tables.runs, tables.projects

    def holding(table, *more):
        statement = (
            select(table.c.secret_id, r.c.id, projects.c.name, r.c.state)
            .join_from(table, r, r.c.id == table.c.run_id)
            .join(projects, projects.c.id == r.c.project_id)
            .where(table.c.secret_id.in_(owned), r.c.state.in_(runs.HELD_STATES), *more)
        )
        return statement if principal_id is None else statement.where(r.c.dispatched_by == principal_id)

    found = union(holding(ra), holding(cl, cl.c.provider == GATEWAY, cl.c.revoked_at.is_(None))).subquery()
    return select(found).order_by(found.c.id, found.c.secret_id)


async def account_secret(conn: AsyncConnection, owner_id: int, name: str):
    s = tables.secrets
    found = select(s.c.id, s.c.kind, s.c.env_var).where(
        s.c.owner_id == owner_id, s.c.name == name, s.c.kind.in_(("env", PROVIDER_KIND)), s.c.deleted_at.is_(None)
    )
    return (await conn.execute(found)).one_or_none()


async def agent_account_secret(conn: AsyncConnection, project_id: int, handle: str, name: str):
    s, ap = tables.secrets, tables.agent_profiles
    found = (
        select(s.c.id, s.c.kind, s.c.env_var)
        .join_from(s, ap, ap.c.id == s.c.profile_id)
        .where(
            ap.c.project_id == project_id,
            ap.c.handle == handle,
            s.c.name == name,
            s.c.kind.in_(("env", PROVIDER_KIND)),
            s.c.deleted_at.is_(None),
        )
    )
    return (await conn.execute(found)).one_or_none()


async def last_usages(conn: AsyncConnection, owned) -> list:
    a = tables.accounts
    usage = select(a.c.secret_id, a.c.last_usage, a.c.last_usage_at).where(
        a.c.secret_id.in_(owned), a.c.last_usage_at.is_not(None)
    )
    return list(await conn.execute(usage))


async def rows(conn: AsyncConnection, statement) -> list:
    return list(await conn.execute(statement))


async def run_owner(conn: AsyncConnection, run_id: int) -> tuple[int, str]:
    r, users = tables.runs, tables.users
    owner = select(r.c.dispatched_by, users.c.login).join_from(r, users, users.c.id == r.c.dispatched_by)
    owner_id, login = (await conn.execute(owner.where(r.c.id == run_id))).one()
    return owner_id, login


async def secret_names(conn: AsyncConnection, owner_id: int) -> dict[int, str]:
    s = tables.secrets
    return {row.id: row.name for row in await conn.execute(select(s.c.id, s.c.name).where(s.c.owner_id == owner_id))}


async def run_accounts(conn: AsyncConnection, run_id: int) -> list:
    ra = tables.run_accounts
    return list((await conn.execute(select(ra).where(ra.c.run_id == run_id).order_by(ra.c.env_var))).all())


async def usage_limits(conn: AsyncConnection, run_id: int) -> list:
    e = tables.run_events
    statement = (
        select(e.c.at, e.c.body)
        .where(e.c.run_id == run_id, e.c.kind == "system", e.c.body.has_key("account_event"))
        .order_by(e.c.seq.desc())
        .limit(MAX_SWITCHES)
    )
    return list(reversed((await conn.execute(statement)).all()))
