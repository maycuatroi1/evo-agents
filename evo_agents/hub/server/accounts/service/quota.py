"""The quota a provider account has left, read from its provider and kept as the account's last usage
(``docs/credentials.md``, section "Provider accounts"; the providers, their APIs and windows: ``evo_agents.hub.quota``,
``QUOTA_APIS``: Z.ai's Coding Plan and Kimi Code).

``fetch`` calls GET ``<origin><path>`` of the provider's ``QuotaApi`` with the account's key (a Bearer token or
``x-api-key``), the origin being the scheme, host and port of its base URL. It checks the URL again and calls the
address it checked, with the host name in the Host header and in TLS, follows no redirect, waits at most TIMEOUT_S
seconds and reads at most MAX_BODY_BYTES, as ``probe`` does. ``repository.quota.keep`` stores what it read in
``accounts.last_usage`` and ``last_usage_at``, replacing the last usage whole: the provider's answer is all of it. A
window used up (100%) is a limit: the account cools down until that window resets (reason ``quota_reason``), so no
run takes it before; a later read with room again ends that cooldown, and no other.

``refresh`` reads and keeps the quota of one account whose key it opens (a member's or an agent's); POST
/v1/provider-accounts/{name}/quota and the route of an agent's provider account call it, ``GatewaySync`` every
``gateway.models.sync.QUOTA_INTERVAL`` seconds and after a sweep took back the keys of runs that ended (``refresh_all``). An error is made
for a member to read: no answer, the status and what the endpoint said (``probe.sanitized``), never the key.
"""

from __future__ import annotations

import json
import logging
from urllib.parse import urlsplit, urlunsplit

import httpx
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.log import register_secret
from evo_agents.hub.quota import QUOTA_APIS, QuotaApi
from evo_agents.hub.server.accounts.models.probe import MAX_BODY_BYTES, TIMEOUT_S
from evo_agents.hub.server.accounts.models.quota import ProviderQuota, Quota, QuotaUsage, quota_reason
from evo_agents.hub.server.accounts.repository import quota as repository
from evo_agents.hub.server.accounts.service.probe import call_pinned, pinned_url, sanitized
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, agent_provider_aad, secret_aad
from evo_agents.hub.server.public_endpoint import EndpointRefused, Resolver, base_url, public_addresses

log = logging.getLogger(__name__)


def as_quota(found: Quota) -> ProviderQuota:
    usage = QuotaUsage.model_validate(found.usage) if found.usage is not None else None
    return ProviderQuota(ok=found.ok, usage=usage, status=found.status, error=found.error)


async def refresh_for(request: Request, secret_id: int) -> ProviderQuota:
    """``refresh`` with the app's sealer, transport and resolver, as a route answers it."""
    state = request.app.state
    hooks = (getattr(state, "provider_transport", None), getattr(state, "provider_resolver", None))
    return as_quota(await refresh(state.engine, state.sealer, secret_id, hooks))


def quota_url(url: str, path: str) -> str:
    """The quota API of the endpoint at ``url``: its origin and ``path``."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _headers(api: QuotaApi, key: str, host: str) -> dict[str, str]:
    given = f"Bearer {key}" if api.key_header == "authorization" else key
    return {"Host": host, "Accept": "application/json", "User-Agent": "evo-agents-hub", api.key_header: given}


async def fetch(
    api: QuotaApi,
    url: str,
    key: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
) -> Quota:
    """Read the quota of the account of ``api``'s provider at base URL ``url`` with ``key``, as the module says;
    nothing is kept."""
    try:
        url = quota_url(base_url(url), api.path)
        address = (await public_addresses(url, resolver))[0]
    except EndpointRefused as exc:
        return Quota(False, error=sanitized(str(exc), key))
    parts = urlsplit(url)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(TIMEOUT_S)) as client:
            status, body = await call_pinned(
                client, "GET", pinned_url(url, address), _headers(api, key, parts.netloc), None, parts.hostname or ""
            )
    except httpx.TimeoutException:
        return Quota(False, error=f"{api.label} did not answer within {TIMEOUT_S:g} seconds")
    except httpx.HTTPError as exc:
        return Quota(False, error=f"{api.label} could not be reached: {sanitized(type(exc).__name__, key)}")
    if not 200 <= status < 300:
        said = sanitized(body[:MAX_BODY_BYTES].decode("utf-8", "replace"), key)
        return Quota(False, status=status, error=f"HTTP {status}" + (f": {said}" if said else ""))
    try:
        usage = api.usage(json.loads(body))
    except ValueError:
        return Quota(False, status=status, error=f"{api.label}'s answer is not JSON")
    if usage is None:
        return Quota(False, status=status, error=f"{api.label}'s answer lists no five-hour, weekly or monthly limit")
    return Quota(True, usage, status)


def _key(sealer: Sealer, row) -> str:
    aad = (
        agent_provider_aad(row.profile_id, row.name)
        if row.profile_id
        else secret_aad(row.owner_id, row.name, PROVIDER_KIND)
    )
    key = sealer.open(Sealed(row.sealed, row.nonce, row.key_id), aad)
    register_secret(key)
    return key


async def refresh(engine: AsyncEngine, sealer: Sealer, secret_id: int, hooks: tuple = (None, None)) -> Quota:
    """Read and keep the quota of the live account ``secret_id`` of a provider with a quota API; ``hooks`` are
    (transport, resolver), the tests' or none."""
    async with engine.connect() as conn:
        row = await repository.quota_account(conn, secret_id)
    if row is None:
        return Quota(False, error="its provider has no quota API the hub reads (only Z.ai and Kimi Code have one)")
    api = QUOTA_APIS[row.provider]
    try:
        key = _key(sealer, row)
    except Exception as exc:  # a key sealed under another EVO_HUB_SECRETS_KEY
        return Quota(False, error=f"the account's key does not open: {type(exc).__name__}")
    transport, resolver = hooks
    found = await fetch(api, row.base_url, key, transport=transport, resolver=resolver)
    if found.ok and found.usage is not None:
        async with engine.begin() as conn:
            await repository.keep(conn, secret_id, found.usage, quota_reason(api.label))
    return found


async def refresh_all(engine: AsyncEngine, sealer: Sealer, hooks: tuple = (None, None)) -> int:
    """Read and keep the quota of every live account of a provider with a quota API; how many were kept. A failure
    is logged by the account's secret id and the error, never its key."""
    async with engine.connect() as conn:
        ids = await repository.quota_ids(conn)
    kept = 0
    for secret_id in ids:
        found = await refresh(engine, sealer, secret_id, hooks)
        kept += found.ok
        if not found.ok:
            log.warning("quota of a provider account not read", extra={"secret_id": secret_id, "error": found.error})
    return kept
