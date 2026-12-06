"""The sealed tokens of an account that signed in with OAuth (``docs/credentials.md``, section "Accounts")."""

from __future__ import annotations

import json

from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.accounts.models.oauth import OAuthTokens
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer
from evo_agents.hub.tables import core as tables


def oauth_aad(secret_id: int) -> bytes:
    return f"account-oauth:{secret_id}".encode()


def seal_tokens(sealer: Sealer, secret_id: int, access_token: str, oauth: OAuthTokens) -> Sealed:
    document = {
        "access_token": access_token,
        "refresh_token": oauth.refresh_token.get_secret_value(),
        "expires_at": oauth.access_expires_at.isoformat(),
        "account_uuid": oauth.account_uuid,
        "organization_uuid": oauth.organization_uuid,
        "email": oauth.email,
    }
    return sealer.seal(json.dumps(document), oauth_aad(secret_id))


def open_tokens(sealer: Sealer, secret_id: int, sealed: Sealed) -> dict:
    return json.loads(sealer.open(sealed, oauth_aad(secret_id)))


async def store_tokens(conn: AsyncConnection, secret_id: int, sealed: Sealed) -> None:
    a = tables.accounts
    values = {"oauth_sealed": sealed.ciphertext, "oauth_nonce": sealed.nonce, "oauth_key_id": sealed.key_id}
    statement = pg_insert(a).values(secret_id=secret_id, **values)
    await conn.execute(
        statement.on_conflict_do_update(index_elements=[a.c.secret_id], set_=values | {"updated_at": func.now()})
    )


async def drop_tokens(conn: AsyncConnection, secret_id: int) -> None:
    a = tables.accounts
    await conn.execute(
        update(a).values(oauth_sealed=None, oauth_nonce=None, oauth_key_id=None).where(a.c.secret_id == secret_id)
    )
