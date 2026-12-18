"""The figures of a member's accounts and the accounts a run took."""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.account_providers import MODEL_ENV_VARS
from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.server.accounts.models.accounts import NO_ACCOUNT
from evo_agents.hub.server.accounts.models.views import (
    AccountRun,
    AccountUsage,
    Figures,
    HeldBy,
    PrincipalCost,
    RunAccount,
    RunAccountEvent,
)
from evo_agents.hub.server.accounts.repository import views as repository
from evo_agents.hub.server.accounts.service.budgets import budget_windows, with_budgets
from evo_agents.hub.server.base.errors import Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.runs.service.views import readable_run
from evo_agents.hub.server.security import Principal, holds
from evo_agents.hub.tables import core as tables


def _cost(row) -> PrincipalCost:
    return PrincipalCost(
        principal=row.login,
        runs_24h=row.runs_24h,
        runs_7d=row.runs_7d,
        runs_month=row.runs_month,
        cost_24h_usd=round(float(row.cost_24h), 6),
        cost_7d_usd=round(float(row.cost_7d), 6),
        cost_month_usd=round(float(row.cost_month), 6),
    )


def _usage(stored) -> AccountUsage | None:
    if not isinstance(stored, dict):
        return None
    try:
        return AccountUsage.model_validate(stored)
    except ValidationError:
        return None


async def _usages(conn: AsyncConnection, owned) -> dict[int, Figures]:
    rows = {row.secret_id: row for row in await repository.last_usages(conn, owned)}
    stored = with_budgets({i: row.last_usage for i, row in rows.items()}, await budget_windows(conn, owned))
    return {
        i: Figures(last_usage=_usage(found), last_usage_at=rows[i].last_usage_at if i in rows else None)
        for i, found in stored.items()
    }


async def _figures(conn: AsyncConnection, owned) -> dict[int, Figures]:
    found = await _usages(conn, owned)
    for row in await repository.rows(conn, repository.taken(owned)):
        figures = found.setdefault(row.secret_id, Figures())
        figures.runs_24h, figures.runs_7d = row.runs_24h, row.runs_7d
        figures.cost_24h_usd, figures.cost_7d_usd = round(float(row.cost_24h), 6), round(float(row.cost_7d), 6)
    for row in await repository.rows(conn, repository.held(owned, None)):
        held = HeldBy(run_id=row.id, project=row.name, state=row.state)
        found.setdefault(row.secret_id, Figures()).held_by.append(held)
    for row in await repository.rows(conn, repository.by_principal(owned, None)):
        found.setdefault(row.secret_id, Figures()).cost_by_principal.append(_cost(row))
    return found


async def _principal_figures(conn: AsyncConnection, owned, principal_id: int) -> dict[int, Figures]:
    found = await _usages(conn, owned)
    for row in await repository.rows(conn, repository.by_principal(owned, principal_id)):
        figures, cost = found.setdefault(row.secret_id, Figures()), _cost(row)
        figures.runs_24h, figures.runs_7d = cost.runs_24h, cost.runs_7d
        figures.cost_24h_usd, figures.cost_7d_usd = cost.cost_24h_usd, cost.cost_7d_usd
        figures.cost_by_principal.append(cost)
    for row in await repository.rows(conn, repository.held(owned, principal_id)):
        held = HeldBy(run_id=row.id, project=row.name, state=row.state)
        found.setdefault(row.secret_id, Figures()).held_by.append(held)
    return found


async def account_figures(
    conn: AsyncConnection, owner_id: int, secret_ids: list[int] | None = None, principal_id: int | None = None
) -> dict[int, Figures]:
    owned = repository.owned(tables.secrets.c.owner_id == owner_id, secret_ids)
    if principal_id is not None:
        return await _principal_figures(conn, owned, principal_id)
    return await _figures(conn, owned)


async def agent_account_figures(
    conn: AsyncConnection, profile_ids: list[int], secret_ids: list[int] | None = None
) -> dict[int, Figures]:
    return await _figures(conn, repository.owned(tables.secrets.c.profile_id.in_(profile_ids), secret_ids))


def figured(figures: Figures | None, category: str) -> dict:
    values = vars(figures or Figures()).copy()
    if category == "service":
        values |= {"cost_24h_usd": None, "cost_7d_usd": None}
    return values


def _event(at: datetime, body: dict, names: dict[int, str]) -> RunAccountEvent | None:
    action = body.get("account_event")
    if action not in ("failover", "stop"):
        return None
    until = body.get("cooldown_until")
    return RunAccountEvent(
        at=at,
        action=action,
        account=names.get(body.get("secret_id")),  # pyright: ignore[reportArgumentType]
        to=names.get(body.get("to_secret_id")) if action == "failover" else None,  # pyright: ignore[reportArgumentType]
        cooldown_until=datetime.fromisoformat(until) if isinstance(until, str) else None,
    )


async def accounts_of_run(
    engine: AsyncEngine, user: Principal, project: str, run_id: int, sink: str | None
) -> list[RunAccount]:
    async with UnitOfWork(engine) as conn:
        await readable_run(conn, user, project, run_id, sink)
        owner_id, login = await repository.run_owner(conn, run_id)
        if owner_id != user.user_id:
            raise Forbidden(f"only {login}, who dispatched run {run_id}, sees the accounts it took")
        names = await repository.secret_names(conn, owner_id)
        taken = await repository.run_accounts(conn, run_id)
        limits = await repository.usage_limits(conn, run_id)
        found = []
        for row in taken:
            events = [_event(at, body, names) for at, body in limits if body.get("env_var") == row.env_var]
            found.append(
                RunAccount(
                    env_var=row.env_var,
                    account=names.get(row.secret_id),
                    how=row.how,
                    failovers=row.failovers,
                    chosen_at=row.chosen_at,
                    events=[event for event in events if event is not None],
                )
            )
        return found


async def runs_of_account(
    engine: AsyncEngine,
    user: Principal,
    name: str,
    project: str | None,
    handle: str | None,
    limit: int,
    offset: int,
) -> list[AccountRun]:
    if (project is None) != (handle is None):
        raise Unprocessable("project and handle go together: give both for an account of an agent, or neither")
    async with UnitOfWork(engine) as conn:
        if project is None or handle is None:
            found = await repository.account_secret(conn, user.user_id, name)
            if found is None:
                raise NotFound(NO_ACCOUNT.format(name=name))
        else:
            access = await project_access(conn, user, project)
            if not holds(access.role, "admin"):
                raise Forbidden(f"the runs of an account of an agent of project {project} need the admin role on it")
            found = await repository.agent_account_secret(conn, access.project_id, handle, name)
            if found is None:
                raise NotFound(f"agent @{handle} of project {project} has no live account named {name}")
        model = found.kind == PROVIDER_KIND or found.env_var in MODEL_ENV_VARS
        rows = await repository.rows(conn, repository.runs_of(found.id, limit, offset))
    return [
        AccountRun(
            run_id=row.run_id,
            project=row.project,
            agent=row.agent,
            worker=row.worker,
            how=row.how,
            at=row.at,
            cost_usd=round(float(row.cost), 6) if model else None,
        )
        for row in rows
    ]
