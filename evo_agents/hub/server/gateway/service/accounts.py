"""Which provider accounts a run on a gateway model may use, and the check a dispatch makes of them."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import gateway_runs
from evo_agents.hub.accounts import FIVE_HOUR, QUOTA_PACING, SEVEN_DAY, Candidate, pick, window_of
from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.gateway_runs import GATEWAY_RUNTIMES, PICK_PREFIX
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.accounts.repository.choice import account_policy, pool_policy
from evo_agents.hub.server.accounts.service.budgets import budget_windows, with_budgets
from evo_agents.hub.server.accounts.service.choice import DEFAULT_POLICY, pacing_of
from evo_agents.hub.server.base.errors import Conflict, Unprocessable
from evo_agents.hub.server.credentials.service import share_leases
from evo_agents.hub.server.gateway.models.accounts import NOTHING, Account, Asker, Usable
from evo_agents.hub.server.gateway.repository import accounts as repo


def _sort(asker: Asker, rows, usable: Usable, picked: int | None, agent: bool) -> None:
    for row in rows:
        if picked is not None and row.id != picked:
            continue
        if row.paused:
            usable.reasons.append(f"account {row.id} is paused")
        elif row.ended:
            usable.reasons.append(f"account {row.id} is past its end")
        elif not asker.allows(row.name):
            usable.reasons.append(f"the run's agent does not allow account {row.id}")
        else:
            usable.accounts.append(Account(row.id, row.name, agent=agent))


async def usable_accounts(
    conn: AsyncConnection, asker: Asker, worker_id: int | None, prefix: str, picked: int | None = None
) -> Usable:
    usable = Usable()
    pooled, pool_id = await repo.account_pool(conn, asker.profile_id)
    if pooled:
        if pool_id is not None:
            rows = await repo.pool_rows(conn, pool_id, asker.project_id, prefix)
            _sort(asker, rows, usable, picked, agent=True)
        return usable
    if asker.agent_owned:
        rows = await repo.agent_rows(conn, asker.profile_id, asker.profile_project_id, worker_id, prefix)
        if rows:
            _sort(asker, rows, usable, picked, agent=True)
            return usable
    own = await repo.own_rows(conn, asker.owner_id, asker.project_id, worker_id, prefix)
    _sort(asker, own, usable, picked, agent=False)
    shared, refused = await share_leases.shared_secrets(conn, asker, worker_id or 0, lock=False, kinds=(PROVIDER_KIND,))
    ids = [row.id for row in shared if picked is None or row.id == picked]
    mine = await repo.of_prefix_ids(conn, ids, prefix)
    seen = {account.secret_id for account in usable.accounts}
    for row in shared:
        if row.id in mine and row.id not in seen and asker.allows(row.name):
            usable.accounts.append(Account(row.id, row.name, share_id=row.share_id))
            seen.add(row.id)
    usable.reasons += [refusal.text for refusal in refused]
    return usable


async def _policy(conn: AsyncConnection, asker: Asker, accounts: list[Account]) -> dict:
    pooled, pool_id = await repo.account_pool(conn, asker.profile_id)
    if pooled:
        return await pool_policy(conn, pool_id)
    if any(account.agent for account in accounts):
        return dict(DEFAULT_POLICY)
    return await account_policy(conn, asker.owner_id, asker.project_id)


async def paced_accounts(conn: AsyncConnection, asker: Asker, accounts: list[Account]) -> list[Account]:
    if len(accounts) < 2:
        return accounts
    policy = await _policy(conn, asker, accounts)
    if policy["strategy"] != QUOTA_PACING:
        return accounts
    ids = [account.secret_id for account in accounts]
    rows = await repo.pacing_rows(conn, ids)
    usages = with_budgets({i: rows[i].last_usage for i in rows}, await budget_windows(conn, ids))
    ready = [account for account in accounts if not (account.secret_id in rows and rows[account.secret_id].cooling)]
    candidates = [_candidate(account, rows.get(account.secret_id), usages.get(account.secret_id)) for account in ready]
    found = pick(
        candidates or [_candidate(account, None, None) for account in accounts], QUOTA_PACING, pacing_of(policy)
    )
    return [account for account in accounts if found is not None and account.secret_id == found[0].id]


def _candidate(account: Account, row, usage) -> Candidate:
    if row is None:
        return Candidate(account.secret_id, account.name)
    windows = window_of(usage, FIVE_HOUR), window_of(usage, SEVEN_DAY)
    return Candidate(account.secret_id, account.name, row.weight, row.priority, row.rotation, *windows)


async def prefix_for(conn: AsyncConnection, asker: Asker, runtime: str, model: str | None) -> str | None:
    split = gateway_runs.split(model)
    if split is None:
        return None
    if runtime in ("opencode", "any") and not await repo.known(
        conn, asker.owner_id, asker.project_id, split[0], agent_owned=asker.agent_owned, profile_id=asker.profile_id
    ):
        return None
    return split[0]


def _picked(asked, prefix: str | None) -> int | None:
    found = [picked for picked in asked.picked if picked.env_var.startswith(PICK_PREFIX)]
    if not found:
        return None
    pick = found[0]
    if prefix is None or pick.env_var != PICK_PREFIX + prefix:
        named = pick.env_var.removeprefix(PICK_PREFIX)
        raise Unprocessable(
            f"account {pick.name} is a provider account: it goes with a model {named}/<model> of its provider, which "
            f"the run does not ask for; {NOTHING}",
        )
    return pick.secret_id


async def check_dispatch(conn: AsyncConnection, asker: Asker, asked, model: str | None) -> str | None:
    prefix = await prefix_for(conn, asker, asked.runtime, model)
    picked = _picked(asked, prefix)
    if prefix is None:
        return None
    if asked.runtime not in (*GATEWAY_RUNTIMES, "any"):
        raise Unprocessable(
            f"model {model} goes through the model gateway, which runtime {asked.runtime} cannot use: dispatch it on "
            f"{', '.join(GATEWAY_RUNTIMES)} or any; {NOTHING}",
        )
    pinned = asked.pinned
    usable = await usable_accounts(conn, asker, None if pinned is None else pinned.id, prefix, picked)
    if not usable.accounts:
        where = "" if pinned is None else f" on worker {pinned.name}"
        raise Unprocessable(f"model {model}: {usable.why(prefix)}{where}; {NOTHING}")
    if pinned is not None and not gateway_runs.takes_gateway_runs(pinned.agent_version):
        version = pinned.agent_version or "of an unknown version"
        needed = runs.version_text(gateway_runs.GATEWAY_RUN_AGENT)
        raise Conflict(
            f"worker {pinned.name} cannot take this run: its daemon (evo-agents {version}) does not run a model through "
            f"the gateway, which takes {needed} or later; upgrade it and restart its daemon; {NOTHING}",
        )
    return prefix
