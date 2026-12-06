"""The refresh of an OAuth account's access token at lease time."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.claude import oauth as claude_oauth
from evo_agents.hub.server.accounts.models.oauth import OAUTH_ENV_VAR, OAuthTokens
from evo_agents.hub.server.accounts.repository import refresh as repository
from evo_agents.hub.server.accounts.repository.oauth import open_tokens, seal_tokens, store_tokens
from evo_agents.hub.server.accounts.service.choice import mark_relogin
from evo_agents.hub.server.credentials.models.sealing import Sealer, Unsealable, secret_aad

log = logging.getLogger("evo_agents.hub.accounts")

REFRESH_WINDOW = timedelta(minutes=5)


def is_due(expires_at: datetime | None, now: datetime) -> bool:
    return expires_at is not None and expires_at <= now + REFRESH_WINDOW


async def refresh_due(engine: AsyncEngine, sealer: Sealer, secrets) -> set[int]:
    now = datetime.now(UTC)
    rejected: set[int] = set()
    for secret in secrets:
        if secret.kind == "env" and secret.env_var == OAUTH_ENV_VAR and is_due(secret.expires_at, now):
            if await _refresh(engine, sealer, secret.owner_id, secret.id) == REJECTED:
                rejected.add(secret.id)
    return rejected


STORED, SKIPPED, REJECTED = "stored", "skipped", "rejected"


async def refresh_account(engine: AsyncEngine, sealer: Sealer, owner_id: int, secret_id: int) -> bool:
    return await _refresh(engine, sealer, owner_id, secret_id) == STORED


async def _refresh(engine: AsyncEngine, sealer: Sealer, owner_id: int, secret_id: int) -> str:
    async with engine.begin() as conn:
        found = await repository.lock_secret(conn, owner_id, secret_id)
        if found is None:
            return SKIPPED
        sealed = await repository.sealed_set(conn, secret_id)
        if sealed is None:
            return SKIPPED
        try:
            held = open_tokens(sealer, secret_id, sealed)
            ends = datetime.fromisoformat(held["expires_at"])
        except (Unsealable, ValueError, KeyError) as exc:
            log.warning(
                "an OAuth account's tokens do not open", extra={"secret": found.name, "why": type(exc).__name__}
            )
            return SKIPPED
        if not is_due(ends, datetime.now(UTC)):
            return SKIPPED
        try:  # the row stays locked: a run of the same account waits here and then finds the new set
            got = await asyncio.to_thread(claude_oauth.refresh, held["refresh_token"])
        except claude_oauth.OAuthError as exc:
            extra = {"secret": found.name, "why": str(exc), "rejected": isinstance(exc, claude_oauth.RefreshRejected)}
            log.warning("an OAuth account's access token could not be refreshed", extra=extra)
            if not extra["rejected"]:
                return SKIPPED
            await mark_relogin(conn, secret_id)
            return REJECTED
        oauth = OAuthTokens(
            refresh_token=SecretStr(got.refresh_token),
            access_expires_at=got.expires_at,
            account_uuid=got.account_uuid or held.get("account_uuid"),
            organization_uuid=got.organization_uuid or held.get("organization_uuid"),
            email=got.email or held.get("email"),
        )
        value = sealer.seal(got.access_token, secret_aad(owner_id, found.name, found.kind))
        await repository.store_value(conn, secret_id, value, got.expires_at)
        await store_tokens(conn, secret_id, seal_tokens(sealer, secret_id, got.access_token, oauth))
    log.info("an OAuth account's access token was refreshed", extra={"secret": found.name})
    return STORED
