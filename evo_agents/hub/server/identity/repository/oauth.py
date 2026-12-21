"""The SQL of OAuth grants for /mcp and their codes, access and refresh tokens (``evo_agents.hub.server.identity.service.oauth``)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.identity.models.oauth import ACCESS, ACCESS_TTL, CODE, CODE_TTL, GRANT_TTL, REFRESH, GrantRow
from evo_agents.hub.tables import core as tables


async def insert_grant(
    conn: AsyncConnection,
    *,
    kind: str,
    row_hash: str,
    user_id: int,
    host: str,
    client_id: str,
    client_name: str,
    sink: str,
    resource: str,
    redirect_uri: str,
    code_challenge: str,
    code_hash: str,
) -> int:
    tokens = tables.tokens
    inserted = await conn.execute(
        insert(tokens)
        .values(
            user_id=user_id,
            kind=kind,
            token_hash=row_hash,
            host=host,
            expires_at=func.now() + CODE_TTL,
        )
        .returning(tokens.c.id)
    )
    token_id = inserted.scalar_one()
    await conn.execute(
        insert(tables.oauth_grants).values(
            token_id=token_id,
            client_id=client_id,
            client_name=client_name,
            sink=sink,
            resource=resource,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
        )
    )
    await _insert_secret(conn, token_id, CODE, code_hash, CODE_TTL)
    return token_id


async def locked_secret(conn: AsyncConnection, kind: str, digest: str, use: str) -> GrantRow | None:
    tokens, grants, secrets = tables.tokens, tables.oauth_grants, tables.oauth_secrets
    query = (
        select(
            tokens.c.id.label("token_id"),
            tokens.c.user_id,
            grants.c.client_id,
            grants.c.client_name,
            grants.c.sink,
            grants.c.resource,
            grants.c.redirect_uri,
            grants.c.code_challenge,
            (tokens.c.revoked_at.is_not(None)).label("revoked"),
            secrets.c.id.label("secret_id"),
            (secrets.c.spent_at.is_not(None)).label("spent"),
            ((secrets.c.expires_at <= func.now()) | (tokens.c.expires_at <= func.now())).label("expired"),
        )
        .join_from(secrets, grants, grants.c.token_id == secrets.c.token_id)
        .join(tokens, tokens.c.id == grants.c.token_id)
        .where(secrets.c.token_hash == digest, secrets.c.use == use, tokens.c.kind == kind)
        .with_for_update(of=(secrets, tokens))
    )
    row = (await conn.execute(query)).one_or_none()
    return None if row is None else GrantRow(**row._mapping)


async def spend(conn: AsyncConnection, secret_id: int) -> None:
    secrets = tables.oauth_secrets
    await conn.execute(update(secrets).values(spent_at=func.now()).where(secrets.c.id == secret_id))


async def issue_pair(conn: AsyncConnection, token_id: int, access_hash: str, refresh_hash: str) -> None:
    await _insert_secret(conn, token_id, ACCESS, access_hash, ACCESS_TTL)
    await _insert_secret(conn, token_id, REFRESH, refresh_hash, GRANT_TTL)
    tokens = tables.tokens
    await conn.execute(update(tokens).values(expires_at=func.now() + GRANT_TTL).where(tokens.c.id == token_id))


async def revoke_grant(conn: AsyncConnection, kind: str, token_id: int) -> bool:
    tokens = tables.tokens
    revoked = await conn.execute(
        update(tokens)
        .values(revoked_at=func.now())
        .where(tokens.c.id == token_id, tokens.c.kind == kind, tokens.c.revoked_at.is_(None))
        .returning(tokens.c.id)
    )
    return revoked.one_or_none() is not None


async def _insert_secret(conn: AsyncConnection, token_id: int, use: str, digest: str, ttl: timedelta) -> None:
    await conn.execute(
        insert(tables.oauth_secrets).values(token_id=token_id, use=use, token_hash=digest, expires_at=func.now() + ttl)
    )
