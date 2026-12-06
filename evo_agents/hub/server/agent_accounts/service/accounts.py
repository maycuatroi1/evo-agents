"""Writing the env accounts of an agent profile: sealed secrets an admin gives the agent (``docs/credentials.md``)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Request
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.account_providers import category_of, provider_of
from evo_agents.hub.accounts import account_state
from evo_agents.hub.credentials.core import MAX_SECRET_BYTES, env_name_refusal
from evo_agents.hub.server import audit
from evo_agents.hub.server.accounts.models.views import Figures
from evo_agents.hub.server.accounts.repository.choice import end_cooldown
from evo_agents.hub.server.accounts.repository.oauth import drop_tokens
from evo_agents.hub.server.accounts.service.views import agent_account_figures, figured
from evo_agents.hub.server.agent_accounts.models.accounts import MAX_ACCOUNTS_PER_AGENT
from evo_agents.hub.server.agent_accounts.repository import accounts as repository
from evo_agents.hub.server.agent_accounts.service.shapes import (
    AgentAccount,
    AgentAccountChange,
    AgentAccountWrite,
    AgentAccountWritten,
)
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, NotFound, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.models.sealing import agent_secret_aad
from evo_agents.hub.server.credentials.repository.secrets import bound_names
from evo_agents.hub.server.credentials.service.secrets import sealer_of
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import Principal, holds


def view_of(row, figures: Figures | None) -> dict:
    values = dict(row._mapping)
    now = values.pop("now")
    del values["profile_id"]
    state = account_state(row.paused_at, row.cooldown_until, row.expires_at, now)
    provider = provider_of(row.env_var)
    category = category_of(provider)
    return {**values, "state": state, "provider": provider, "category": category, **figured(figures, category)}


async def view(conn: AsyncConnection, profile_id: int, name: str) -> dict:
    row = await repository.account_of(conn, bound_names, profile_id, name)
    figures = await agent_account_figures(conn, [profile_id], [row.id])
    return view_of(row, figures.get(row.id))


def value_of(secret: SecretStr) -> str:
    value = secret.get_secret_value()
    if len(value.encode()) > MAX_SECRET_BYTES:
        raise Unprocessable(f"an account's value is at most {MAX_SECRET_BYTES} bytes of UTF-8")
    if "\x00" in value:
        raise Unprocessable("an account's value may not hold a NUL character")
    return value


def check_end(expires_at: datetime | None) -> None:
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise Unprocessable("expires_at is past already: an account's end is in the future")


def unique(values: list[str]) -> list[str]:
    seen, kept = set(), []
    for value in values:
        if value.lower() not in seen:
            seen.add(value.lower())
            kept.append(value)
    return kept


async def admin_agent(conn: AsyncConnection, user: Principal, project: str, handle: str) -> tuple[ProjectAccess, int]:
    access = await project_access(conn, user, project)
    if not holds(access.role, "admin"):
        held = access.role or "no grant"
        raise Forbidden(
            f"changing the accounts of an agent of project {project} needs the admin role on it; you hold {held}"
        )
    found = await repository.locked_profile(conn, access.project_id, handle)
    if found is None:
        raise NotFound(f"project {project} has no agent @{handle}: see `evo-agents hub agent list --project {project}`")
    if found.is_default:
        raise Unprocessable(f"@{handle} is the default agent of project {project}, which takes no account of its own")
    if found.deleted_at is not None:
        raise Unprocessable(f"@{handle} is deleted: a deleted agent takes no account")
    return access, found.id


async def agent_workers(conn: AsyncConnection, user: Principal, access: ProjectAccess, names: list[str]) -> list[int]:
    found: dict[str, list] = {}
    for row in await repository.usable_workers(conn, user.user_id, access.project_id, names):
        found.setdefault(row.name, []).append(row)
    ids = []
    for name in names:
        rows = found.get(name.lower(), [])
        own = [row for row in rows if row.owner_id == user.user_id]
        if len(own or rows) != 1:
            why = (
                "is shared by more than one member" if rows else "is neither your worker, not revoked, nor a shared one"
            )
            raise Unprocessable(
                f"worker {name} {why} that serves project {access.name}: an account of an agent binds to your own "
                "workers and shared ones that serve its project (GET /v1/workers)"
            )
        ids.append((own or rows)[0].id)
    return ids


def agent_target(project: str, handle: str, secret_id: int, fields: list[str] | None = None) -> str:
    named = f" fields={','.join(fields)}" if fields else ""
    return f"{project}/@{handle} secret:{secret_id}{named}"


async def put(
    engine: AsyncEngine,
    request: Request,
    user: Principal,
    project: str,
    handle: str,
    name: str,
    body: AgentAccountWrite,
) -> AgentAccountWritten:
    async with UnitOfWork(engine) as conn:
        if (refusal := env_name_refusal(body.env_var)) is not None:
            raise Unprocessable(refusal)
        value = value_of(body.value)
        check_end(body.expires_at)
        access, profile_id = await admin_agent(conn, user, project, handle)
        sealer = sealer_of(request)
        worker_ids = await agent_workers(conn, user, access, unique(body.workers))
        if await repository.agent_provider_holds(conn, profile_id, name):
            raise Conflict(f"{name} is a provider account of @{handle}: change it under provider-accounts")
        if await repository.live_agent_accounts(conn, profile_id, name) >= MAX_ACCOUNTS_PER_AGENT:
            raise Conflict(f"@{handle} keeps {MAX_ACCOUNTS_PER_AGENT} accounts already: delete one first")
        sealed = sealer.seal(value, agent_secret_aad(profile_id, name))
        fields = {
            "env_var": body.env_var,
            "sealed": sealed.ciphertext,
            "nonce": sealed.nonce,
            "key_id": sealed.key_id,
            "expires_at": body.expires_at,
        }
        secret_id, created = await repository.put_secret(conn, profile_id, name, "env", fields)
        await repository.bind_agent_account(conn, secret_id, access.project_id, worker_ids)
        await drop_tokens(conn, secret_id)
        await repository.account_settings(conn, secret_id, body.weight, body.priority)
        await Auditor.of(conn, user, access).record(audit.AGENT_ACCOUNT_PUT, agent_target(project, handle, secret_id))
        return AgentAccountWritten(**await view(conn, profile_id, name), created=created)


async def _change(conn: AsyncConnection, sealer, profile_id: int, name: str, body: AgentAccountChange) -> int:
    secret_id = await repository.locked_env_account(conn, profile_id, name)
    if secret_id is None:
        raise NotFound(f"the agent has no account named {name}")
    values: dict = {}
    if body.value is not None:
        sealed = sealer.seal(value_of(body.value), agent_secret_aad(profile_id, name))
        values |= {"sealed": sealed.ciphertext, "nonce": sealed.nonce, "key_id": sealed.key_id}
    if "expires_at" in body.model_fields_set:
        values["expires_at"] = body.expires_at
    if values:
        await repository.change_secret(conn, secret_id, values)
    return secret_id


async def change(
    engine: AsyncEngine,
    request: Request,
    user: Principal,
    project: str,
    handle: str,
    name: str,
    body: AgentAccountChange,
) -> tuple[AgentAccount, list[str]]:
    async with UnitOfWork(engine) as conn:
        named = sorted(body.model_fields_set)
        if not named:
            raise Unprocessable("give something to change: value, workers, expires_at, weight, priority or paused")
        if body.value is not None:
            value_of(body.value)
        if "expires_at" in body.model_fields_set:
            check_end(body.expires_at)
        access, profile_id = await admin_agent(conn, user, project, handle)
        sealer = sealer_of(request) if body.value is not None else None
        worker_ids = None if body.workers is None else await agent_workers(conn, user, access, unique(body.workers))
        secret_id = await _change(conn, sealer, profile_id, name, body)
        if worker_ids is not None:
            await repository.bind_agent_account(conn, secret_id, access.project_id, worker_ids)
        await repository.account_settings(conn, secret_id, body.weight, body.priority, body.paused)
        if body.paused is False and await end_cooldown(conn, secret_id):
            named.append("cooldown")
        await Auditor.of(conn, user, access).record(
            audit.AGENT_ACCOUNT_SET, agent_target(project, handle, secret_id, named)
        )
        return AgentAccount(**await view(conn, profile_id, name)), named


async def delete(engine: AsyncEngine, user: Principal, project: str, handle: str, name: str) -> int:
    async with UnitOfWork(engine) as conn:
        access, profile_id = await admin_agent(conn, user, project, handle)
        secret_id = await repository.locked_env_account(conn, profile_id, name)
        if secret_id is None:
            raise NotFound(f"the agent has no account named {name}")
        revoked = await repository.retire_accounts(conn, [secret_id])
        await Auditor.of(conn, user, access).record(
            audit.AGENT_ACCOUNT_DELETE, agent_target(project, handle, secret_id)
        )
        return revoked


async def retire_profile_accounts(conn: AsyncConnection, profile_id: int) -> int:
    return await repository.retire_profile_accounts(conn, profile_id)
