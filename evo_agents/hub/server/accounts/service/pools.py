"""Account pools of a project and the pool an agent is attached to; a member's Default pool holds their own accounts
bound to the project by their policy of it, and an agent's own accounts show as a pool of that agent."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.account_providers import MODEL_ENV_VARS, provider_of
from evo_agents.hub.accounts import DEFAULT_POLICY
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.models.pools import (
    DEFAULT_PREFIX,
    AccountAdd,
    AccountPool,
    PoolAccount,
    PoolPolicy,
    PoolWrite,
)
from evo_agents.hub.server.accounts.repository import accounts as accounts_repository
from evo_agents.hub.server.accounts.repository import pools as repository
from evo_agents.hub.server.accounts.service.budgets import budget_windows, with_budgets
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds


def _admin(access: ProjectAccess, user: Principal, doing: str) -> None:
    if not user.admin and not holds(access.role, "admin"):
        held = access.role or "no grant"
        raise Forbidden(f"{doing} account pools of project {access.name} needs the admin role on it; you hold {held}")


async def _admitted(conn: AsyncConnection, user: Principal, project: str, doing: str) -> ProjectAccess:
    access = await project_access(conn, user, project)
    _admin(access, user, doing)
    return access


async def _pool_row(conn: AsyncConnection, access: ProjectAccess, name: str, *, lock: bool = False):
    if name.lower().startswith(DEFAULT_PREFIX):
        raise Conflict(
            f"{name} is a Default pool: it holds its member's own accounts of project {access.name} by itself, no "
            "agent uses it, and only its policy changes"
        )
    row = await repository.pool_row(conn, access.project_id, name, lock=lock)
    if row is None:
        raise NotFound(f"project {access.name} has no account pool {name}")
    return row


async def _accounts(conn: AsyncConnection, pool_ids: list[int], rows: list) -> dict[int, list[PoolAccount]]:
    found: dict[int, list[PoolAccount]] = {pool_id: [] for pool_id in pool_ids}
    ids = {row.id for row in rows}
    usages = with_budgets({row.id: row.last_usage for row in rows}, await budget_windows(conn, ids) if ids else {})
    for row in rows:
        env = row.kind == "env"
        provider = provider_of(row.env_var) if env else (row.catalog or "provider")
        found[row.pool_id].append(
            PoolAccount(
                id=row.id,
                name=row.name,
                kind=row.kind,
                env_var=row.env_var,
                provider=provider,
                category="model" if (not env or row.env_var in MODEL_ENV_VARS) else "service",
                owner=row.owner,
                agent=row.agent,
                weight=row.weight,
                priority=row.priority,
                paused=row.paused_at is not None,
                cooldown_until=row.cooldown_until if row.cooling else None,
                expires_at=row.expires_at,
                added_by=row.added_by,
                added_at=row.added_at,
                last_usage=usages.get(row.id),
            )
        )
    return found


def _pool(access: ProjectAccess, row, accounts: list[PoolAccount], created_by: str, **extra) -> AccountPool:
    return AccountPool(
        id=row.id,
        project=access.name,
        name=row.name,
        **{name: getattr(row, name) for name in DEFAULT_POLICY},
        created_by=created_by,
        created_at=row.created_at,
        accounts=accounts,
        **extra,
    )


async def _views(conn: AsyncConnection, access: ProjectAccess, rows) -> list[AccountPool]:
    if not rows:
        return []
    ids = [row.id for row in rows]
    accounts = await _accounts(conn, ids, await repository.member_rows(conn, ids))
    used: dict[int, list[str]] = {pool_id: [] for pool_id in ids}
    for row in await repository.users_of(conn, ids):
        used[row.account_pool_id].append(row.handle)
    logins = await repository.logins(conn, {row.created_by for row in rows})
    return [_pool(access, row, accounts[row.id], logins[row.created_by], agents=used[row.id]) for row in rows]


async def pool_view(conn: AsyncConnection, access: ProjectAccess, name: str) -> AccountPool:
    return (await _views(conn, access, [await _pool_row(conn, access, name)]))[0]


async def _default_view(conn: AsyncConnection, access: ProjectAccess, user: Principal) -> AccountPool | None:
    row = await repository.default_row(conn, access.project_id, user.user_id)
    if row is None:
        return None
    rows = await repository.own_rows(conn, row.id, access.project_id, user.user_id)
    accounts = (await _accounts(conn, [row.id], rows))[row.id]
    found = _pool(access, row, accounts, user.login, agents=[], is_default=True, owner=user.login)
    return found.model_copy(update={"name": DEFAULT_PREFIX + user.login})


async def _agent_views(conn: AsyncConnection, access: ProjectAccess) -> list[AccountPool]:
    agents = await repository.agents_with_accounts(conn, access.project_id)
    if not agents:
        return []
    ids = [-agent.id for agent in agents]
    accounts = await _accounts(conn, ids, await repository.agent_rows(conn, [agent.id for agent in agents]))
    logins = await repository.logins(conn, {agent.created_by for agent in agents})
    return [
        AccountPool(
            id=-agent.id,
            project=access.name,
            name=f"@{agent.handle}",
            **DEFAULT_POLICY,
            created_by=logins[agent.created_by],
            created_at=agent.created_at,
            accounts=accounts[-agent.id],
            agents=[agent.handle],
            agent=agent.handle,
        )
        for agent in agents
    ]


def _own_default(user: Principal, access: ProjectAccess, name: str) -> None:
    if name.lower() != (DEFAULT_PREFIX + user.login).lower():
        raise NotFound(
            f"project {access.name} has no Default pool {name} of yours: yours is {DEFAULT_PREFIX}{user.login}"
        )


async def _record(conn: AsyncConnection, user: Principal, access: ProjectAccess, action: str, target: str) -> None:
    await audit.record(
        conn,
        actor_id=user.user_id,
        token_id=user.token_id,
        action=action,
        target=f"{access.name} {target}",
        project_id=access.project_id,
    )


async def list_pools(engine: AsyncEngine, user: Principal, project: str) -> list[AccountPool]:
    async with engine.connect() as conn:
        access = await project_access(conn, user, project)
        own = await _default_view(conn, access, user)
        found = [own] if own is not None else []
        if user.admin or holds(access.role, "admin"):
            found += await _views(conn, access, await repository.pools(conn, access.project_id))
            found += await _agent_views(conn, access)
        return found


async def create(engine: AsyncEngine, user: Principal, project: str, body: PoolWrite) -> tuple[AccountPool, int]:
    async with UnitOfWork(engine) as conn:
        access = await _admitted(conn, user, project, "making")
        if await repository.name_taken(conn, access.project_id, body.name):
            raise Conflict(f"project {project} has an account pool {body.name} already")
        pool_id = await repository.create(conn, access.project_id, user.user_id, body.model_dump())
        await _record(conn, user, access, audit.ACCOUNT_POOL_CREATE, f"account-pool:{pool_id}")
        return await pool_view(conn, access, body.name), pool_id


async def read(engine: AsyncEngine, user: Principal, project: str, pool: str) -> AccountPool:
    async with engine.connect() as conn:
        if pool.lower().startswith(DEFAULT_PREFIX):
            access = await project_access(conn, user, project)
            _own_default(user, access, pool)
            found = await _default_view(conn, access, user)
            if found is None:
                raise NotFound(f"you set no policy for project {project}: your Default pool {pool} has the defaults")
            return found
        access = await _admitted(conn, user, project, "reading")
        return await pool_view(conn, access, pool)


def _policy_target(pool_id: int, row) -> str:
    failover = "yes" if row.failover else "no"
    return (
        f"account-pool:{pool_id} strategy={row.strategy} cooldown={row.cooldown_seconds} failover={failover}"
        f" max_failovers={row.max_failovers} hard_reserve_pct={row.hard_reserve_pct}"
        f" five_hour_ceiling_pct={row.five_hour_ceiling_pct}"
    )


async def _set_default(conn: AsyncConnection, user: Principal, project: str, pool: str, values: dict) -> AccountPool:
    access = await project_access(conn, user, project)
    _own_default(user, access, pool)
    if not holds(access.role, "writer"):
        role = access.role or "no role"
        raise Forbidden(f"a policy for project {project} needs the writer role on it; you hold {role}")
    if values:
        row = await repository.default_row(conn, access.project_id, user.user_id, lock=True)
        kept = dict(DEFAULT_POLICY) if row is None else {name: getattr(row, name) for name in DEFAULT_POLICY}
        policy = kept | values
        await accounts_repository.put_policy(conn, (user.user_id, user.login), access.project_id, policy)
        row = await repository.default_row(conn, access.project_id, user.user_id)
        await _record(conn, user, access, audit.ACCOUNT_POOL_POLICY, _policy_target(row.id, row))
    found = await _default_view(conn, access, user)
    if found is None:
        raise NotFound(f"you set no policy for project {project}: your Default pool {pool} has the defaults")
    return found


async def set_policy(engine: AsyncEngine, user: Principal, project: str, pool: str, body: PoolPolicy) -> AccountPool:
    async with UnitOfWork(engine) as conn:
        values = body.model_dump(exclude_none=True)
        if pool.lower().startswith(DEFAULT_PREFIX):
            return await _set_default(conn, user, project, pool, values)
        access = await _admitted(conn, user, project, "changing")
        row = await _pool_row(conn, access, pool, lock=True)
        if values:
            changed = await repository.set_policy(conn, row.id, values)
            await _record(conn, user, access, audit.ACCOUNT_POOL_POLICY, _policy_target(row.id, changed))
        return await pool_view(conn, access, pool)


async def delete(engine: AsyncEngine, user: Principal, project: str, pool: str) -> None:
    async with UnitOfWork(engine) as conn:
        access = await _admitted(conn, user, project, "deleting")
        row = await _pool_row(conn, access, pool, lock=True)
        users = await repository.agents_using(conn, row.id)
        if users:
            raise Conflict(
                f"account pool {row.name} is attached to {', '.join('@' + h for h in sorted(users))}: detach it first"
            )
        await repository.delete_pool(conn, row.id)
        await _record(conn, user, access, audit.ACCOUNT_POOL_DELETE, f"account-pool:{row.id}")


async def _secret_to_add(conn: AsyncConnection, user: Principal, access: ProjectAccess, body: AccountAdd):
    if body.agent is None:
        found = await repository.own_secret(conn, user.user_id, body.name)
        if found is None:
            raise NotFound(
                f"you have no env or provider account {body.name}: name one of yours, or pass the agent that owns it"
            )
        return found
    found = await repository.agent_secret(conn, access.project_id, body.agent, body.name)
    if found is None:
        raise NotFound(f"agent @{body.agent} of project {access.name} has no account {body.name}")
    return found


async def add(engine: AsyncEngine, user: Principal, project: str, pool: str, body: AccountAdd) -> AccountPool:
    async with UnitOfWork(engine) as conn:
        access = await _admitted(conn, user, project, "changing")
        row = await _pool_row(conn, access, pool, lock=True)
        secret = await _secret_to_add(conn, user, access, body)
        held = await repository.same_named(conn, row.id, secret.name)
        if secret.id in held:
            return await pool_view(conn, access, pool)
        if held:
            raise Conflict(f"account pool {row.name} holds an account named {secret.name} already")
        await repository.add_member(conn, row.id, secret.id, user.user_id)
        await _record(conn, user, access, audit.ACCOUNT_POOL_ADD, f"account-pool:{row.id} secret:{secret.id}")
        return await pool_view(conn, access, pool)


async def remove(engine: AsyncEngine, user: Principal, project: str, pool: str, secret_id: int) -> AccountPool:
    async with UnitOfWork(engine) as conn:
        access = await _admitted(conn, user, project, "changing")
        row = await _pool_row(conn, access, pool, lock=True)
        if not await repository.remove_member(conn, row.id, secret_id):
            raise NotFound(f"account pool {row.name} holds no account {secret_id}")
        await _record(conn, user, access, audit.ACCOUNT_POOL_REMOVE, f"account-pool:{row.id} secret:{secret_id}")
        return await pool_view(conn, access, pool)


async def attach(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, profile_id: int, handle: str, name: str | None
) -> None:
    pool_id = None if name is None else (await _pool_row(conn, access, name)).id
    await repository.attach(conn, profile_id, pool_id)
    target = f"account-pool:{pool_id} agent:@{handle}" if pool_id is not None else f"account-pool:none agent:@{handle}"
    await _record(conn, user, access, audit.ACCOUNT_POOL_ATTACH, target)
