"""The queries of a copy of a secret between two hubs (``service.transfers``): the requests of secret_transfers on the
hub a secret goes to, and the sealed value of the secret on the hub it comes from."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.server.credentials.models.sealing import Sealed
from evo_agents.hub.tables import core as tables

WIPED = {"sealed_key": None, "nonce": None, "key_id": None}


async def wipe_expired(conn: AsyncConnection) -> int:
    """Drop the private key of every request that expired unused; how many."""
    t = tables.secret_transfers
    wiped = update(t).where(t.c.expires_at <= func.now(), t.c.sealed_key.is_not(None)).values(**WIPED)
    return (await conn.execute(wiped)).rowcount


async def add(
    conn: AsyncConnection,
    *,
    token: str,
    owner_id: int,
    name: str,
    project_id: int | None,
    source_url: str,
    public_key: bytes,
    sealed: Sealed,
    expires_at: datetime,
) -> int:
    t = tables.secret_transfers
    added = (
        insert(t)
        .values(
            token=token,
            owner_id=owner_id,
            name=name,
            project_id=project_id,
            source_url=source_url,
            public_key=public_key,
            sealed_key=sealed.ciphertext,
            nonce=sealed.nonce,
            key_id=sealed.key_id,
            expires_at=expires_at,
        )
        .returning(t.c.id)
    )
    return (await conn.execute(added)).scalar_one()


async def open_key(conn: AsyncConnection, token: str):
    """(id, name, public_key, expires_at) of request ``token`` while it is open: unused, not expired, its key kept."""
    t = tables.secret_transfers
    found = select(t.c.id, t.c.name, t.c.public_key, t.c.expires_at).where(
        t.c.token == token, t.c.used_at.is_(None), t.c.expires_at > func.now(), t.c.sealed_key.is_not(None)
    )
    return (await conn.execute(found)).one_or_none()


async def claim(conn: AsyncConnection, token: str, owner_id: int):
    """Request ``token`` of ``owner_id``, its row locked, with whether it expired and its project's name; None for
    none."""
    t, p = tables.secret_transfers, tables.projects
    found = (
        select(
            t.c.id,
            t.c.name,
            t.c.source_url,
            t.c.sealed_key,
            t.c.nonce,
            t.c.key_id,
            t.c.used_at,
            (t.c.expires_at <= func.now()).label("expired"),
            p.c.name.label("project"),
        )
        .select_from(t.outerjoin(p, p.c.id == t.c.project_id))
        .where(t.c.token == token, t.c.owner_id == owner_id)
        .with_for_update(of=t)
    )
    return (await conn.execute(found)).one_or_none()


async def use(conn: AsyncConnection, transfer_id: int) -> None:
    """Mark request ``transfer_id`` used and drop its private key: it opens one value, once."""
    t = tables.secret_transfers
    await conn.execute(update(t).where(t.c.id == transfer_id).values(used_at=func.now(), **WIPED))


async def wrote(conn: AsyncConnection, transfer_id: int, secret_id: int) -> None:
    t = tables.secret_transfers
    await conn.execute(update(t).where(t.c.id == transfer_id).values(secret_id=secret_id))


async def sealed_secret(conn: AsyncConnection, owner_id: int, name: str):
    """The live secret ``name`` of ``owner_id`` with its sealed value, kind and target; None for none, and for the key
    of a provider account."""
    s = tables.secrets
    found = select(
        s.c.id,
        s.c.kind,
        s.c.env_var,
        s.c.url_prefix,
        s.c.username,
        s.c.environment,
        s.c.expires_at,
        s.c.sealed,
        s.c.nonce,
        s.c.key_id,
    ).where(
        s.c.owner_id == owner_id,
        s.c.name == name,
        s.c.kind != PROVIDER_KIND,
        s.c.deleted_at.is_(None),
        s.c.sealed.is_not(None),
    )
    return (await conn.execute(found)).one_or_none()
