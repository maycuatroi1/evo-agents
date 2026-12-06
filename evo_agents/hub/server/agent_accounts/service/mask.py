"""Masking the values of the secrets a run or an agent was leased in what it posts to the hub."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.log import MIN_SECRET_LENGTH
from evo_agents.hub.server.agent_accounts.repository import mask as repository
from evo_agents.hub.server.credentials.models.sealing import (
    Sealed,
    Sealer,
    Unsealable,
    agent_secret_aad,
    lease_aad,
    secret_aad,
)

MASK = "***"


async def mask_values(conn: AsyncConnection, sealer: Sealer | None, profile_id: int, text: str) -> str:
    for value in await profile_values(conn, sealer, profile_id):
        text = text.replace(value, MASK)
    return text


async def profile_values(conn: AsyncConnection, sealer: Sealer | None, profile_id: int) -> list[str]:
    if sealer is None:
        return []
    rows = await repository.profile_secrets(conn, profile_id)
    values = []
    for row in rows:
        try:
            values.append(
                sealer.open(Sealed(row.sealed, row.nonce, row.key_id), agent_secret_aad(profile_id, row.name))
            )
        except Unsealable:
            continue
    return sorted(filter(None, values), key=len, reverse=True)


def _open(sealer: Sealer, row) -> str | None:
    try:
        if row.sealed_value is not None:
            return sealer.open(Sealed(row.sealed_value, row.nonce, row.key_id), lease_aad(row.id))
        if row.sealed is None:
            return None
        aad = (
            secret_aad(row.owner_id, row.name, row.kind)
            if row.profile_id is None
            else agent_secret_aad(row.profile_id, row.name)
        )
        return sealer.open(Sealed(row.sealed, row.secret_nonce, row.secret_key_id), aad)
    except Unsealable:
        return None


async def run_values(conn: AsyncConnection, sealer: Sealer | None, run_id: int) -> list[str]:
    if sealer is None:
        return []
    values = {_open(sealer, row) for row in await repository.run_leases(conn, run_id)}
    return sorted((value for value in values if value and len(value) >= MIN_SECRET_LENGTH), key=len, reverse=True)


def masked(value, values: list[str]):
    if not values:
        return value
    if isinstance(value, str):
        for secret in values:
            value = value.replace(secret, MASK)
        return value
    if isinstance(value, dict):
        return {key: masked(item, values) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [masked(item, values) for item in value]
    return value


async def mask_run(conn: AsyncConnection, sealer: Sealer | None, run_id: int, text: str) -> str:
    return masked(text, await run_values(conn, sealer, run_id))
