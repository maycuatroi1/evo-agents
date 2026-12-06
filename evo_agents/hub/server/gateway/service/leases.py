"""The lease of a run on a gateway model: a gateway key the hub holds and a run token its worker gets."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.credentials.core import Lease
from evo_agents.hub.gateway_runs import GATEWAY, PICK_PREFIX, ROUTE, RUNTIME_FORMATS
from evo_agents.hub.model.router import routed_model
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, Unsealable, lease_aad
from evo_agents.hub.server.gateway.client.omniroute import GatewayClient, GatewayError, GatewayOff
from evo_agents.hub.server.gateway.models.accounts import Asker
from evo_agents.hub.server.gateway.models.leases import GRACE_SECONDS, SWEEP_BATCH, Prepared
from evo_agents.hub.server.gateway.models.sync import NAME
from evo_agents.hub.server.gateway.repository import leases as repo
from evo_agents.hub.server.gateway.service import accounts, sync
from evo_agents.hub.server.gateway.service.tokens import run_token, token_hash

log = logging.getLogger(__name__)


def _asker(run) -> Asker:
    return Asker(
        run.id,
        run.owner_id,
        run.principal,
        run.project_id,
        run.profile_id,
        run.profile_project_id,
        agent_owned=run.agent_owned,
        permissions={"credential": run.credentials} if run.credentials else None,
    )


async def _connections(client: GatewayClient, accounts, reasons: list[str]) -> dict[int, str]:
    found = {}
    for connection in await client.connections():
        match = NAME.fullmatch(connection.name)
        if match and connection.active:
            found[int(match.group(1))] = connection.id
    for account in accounts:
        if account.secret_id not in found:
            reasons.append(f"account {account.secret_id} has no active connection at the model gateway yet")
    return found


async def prepare(app, engine: AsyncEngine, run, worker_id: int, base_url: str) -> Prepared | None:
    async with engine.connect() as conn:
        row = await repo.gateway_run(conn, run.id)
        if row.gateway_provider is None:
            return None
        prefix = row.gateway_provider
        model = row.model or routed_model(row.routing)
        found = Prepared(run.id, prefix, model, RUNTIME_FORMATS.get(row.runtime, ""), base_url + ROUTE)
        picked = await repo.picked(conn, run.id, prefix)
        usable = await accounts.usable_accounts(conn, _asker(run), worker_id, prefix, picked)
        if not usable.accounts:
            found.reasons = [usable.why(prefix)]
            return found
        paced = await accounts.paced_accounts(conn, _asker(run), usable.accounts)
        wanted = {account.secret_id for account in usable.accounts}
        found.held = await repo.held_key(conn, run.id, worker_id, wanted, within=len(paced) < len(usable.accounts))
    if found.held is not None:
        found.accounts = usable.accounts
        return found
    usable.accounts = paced
    try:
        client = sync.client_of(app)
        connections = await _connections(client, usable.accounts, found.reasons)
        found.accounts = [account for account in usable.accounts if account.secret_id in connections]
        if not found.accounts:
            return found
        found.expires_at = datetime.now(UTC) + timedelta(seconds=row.timeout_s + GRACE_SECONDS)
        reach = [connections[account.secret_id] for account in found.accounts]
        made = await client.create_key(f"evo-run-{run.id}", reach, found.expires_at)
    except (GatewayOff, GatewayError) as exc:
        found.accounts = []
        found.reasons.append(f"the model gateway made no key: {exc}")
        return found
    found.key_id, found.key = made.id, made.value
    return found


async def _opened(conn: AsyncConnection, sealer: Sealer, lease_id: int) -> str | None:
    row = await repo.sealed_key(conn, lease_id)
    try:
        return sealer.open(Sealed(row.sealed_value, row.nonce, row.key_id), lease_aad(lease_id))
    except Unsealable as exc:
        log.warning("a gateway key does not open", extra={"lease_id": lease_id, "why": str(exc)})
        return None


async def _record_key(conn: AsyncConnection, found: Prepared, run, worker_id: int, sealer: Sealer) -> int:
    await repo.revoke_earlier(conn, run.id)
    common = {
        "run_id": run.id,
        "worker_id": worker_id,
        "provider": GATEWAY,
        "target": found.model,
        "external_id": found.key_id,
        "expires_at": found.expires_at,
        **run.lease_columns(),
    }
    lease_id = await repo.insert_lease(conn, {**common, "secret_id": None})
    key = found.key.get_secret_value()
    sealed = sealer.seal(key, lease_aad(lease_id))
    values = {"sealed_value": sealed.ciphertext, "nonce": sealed.nonce, "key_id": sealed.key_id}
    values["token_hash"] = token_hash(run_token(key, lease_id))
    await repo.store_key(conn, lease_id, values)
    for account in found.accounts:
        await repo.insert_lease(conn, {**common, "secret_id": account.secret_id, "share_id": account.share_id})
    await repo.stamp_leased(conn, [account.secret_id for account in found.accounts])
    return lease_id


async def record(conn: AsyncConnection, found: Prepared | None, run, worker_id: int, sealer: Sealer) -> list[Lease]:
    if found is None:
        return []
    if not found.accounts:
        from evo_agents.hub.server.runs.service.state import (
            write_event,
        )

        text = f"model {found.prefix}/... gets no lease of the model gateway: {'; '.join(dict.fromkeys(found.reasons))}"
        await write_event(conn, found.run_id, {"text": text})
        return []
    if found.held is not None:
        lease_id = found.held
        key = await _opened(conn, sealer, lease_id)
        if key is None:
            return []
        found.expires_at = await repo.expires_at(conn, lease_id)
    else:
        lease_id = await _record_key(conn, found, run, worker_id, sealer)
        key = found.key.get_secret_value()
    lease = Lease(
        id=lease_id,
        kind=GATEWAY,
        provider=GATEWAY,
        name=f"{PICK_PREFIX}{found.prefix}",
        value=run_token(key, lease_id),
        expires_at=found.expires_at,
        base_url=found.base_url,
        model=found.model,
        api_format=found.api_format,
    )
    return [lease]


async def undo(app, found: Prepared | None) -> None:
    if found is None or found.key_id is None:
        return
    try:
        await sync.client_of(app).revoke_key(found.key_id)
    except (GatewayOff, GatewayError) as exc:
        log.warning("a gateway key made for a failed ask is left to its end", extra={"why": str(exc)})


def used_with(usage, used: dict) -> dict:
    usage = dict(usage) if isinstance(usage, dict) else {}
    before = usage.get("gateway") if isinstance(usage.get("gateway"), dict) else {}
    merged = {key: (before.get(key) or 0) + value for key, value in used.items()}  # pyright: ignore[reportOptionalMemberAccess]
    merged["cost_usd"] = round(merged["cost_usd"], 6)
    return {**usage, "gateway": merged, "total_cost_usd": merged["cost_usd"]}


async def _take(engine: AsyncEngine, row, used: dict) -> bool:
    async with engine.begin() as conn:
        if not await repo.drop_key(conn, row):
            return False
        usage = await repo.run_usage(conn, row.run_id)
        await repo.set_run_usage(conn, row.run_id, used_with(usage, used))
    return True


async def sweep(client: GatewayClient, engine: AsyncEngine, batch: int = SWEEP_BATCH) -> int:
    async with engine.connect() as conn:
        rows = await repo.ended_keys(conn, batch)
    done = 0
    for row in rows:
        try:
            used = await client.key_usage(row.external_id)
            await client.revoke_key(row.external_id)
        except GatewayError as exc:
            log.warning("gateway: a run's key is left for the next sweep", extra={"lease_id": row.id, "why": str(exc)})
            continue
        figures = {
            "requests": used.requests,
            "input_tokens": used.prompt_tokens,
            "output_tokens": used.completion_tokens,
            "cost_usd": used.cost_usd,
        }
        done += await _take(engine, row, figures)
    if done:
        log.info("gateway: keys of ended runs taken back", extra={"keys": done})
    return done
