"""The queries of the sync of the model gateway (``service.sync``): the live provider accounts, with their sealed keys,
and the lock one round holds."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.credentials.core import PROVIDER_KIND
from evo_agents.hub.server.gateway.models.sync import ROUND_LOCK, ROUND_LOCK_WAIT
from evo_agents.hub.tables import core as tables


async def provider_accounts(engine: AsyncEngine) -> list:
    """Every live provider account, its key sealed, with its catalog provider, base URL, API format, pause and end."""
    s, p, a = tables.secrets, tables.provider_accounts, tables.accounts
    statement = (
        select(s.c.id, s.c.owner_id, s.c.profile_id, s.c.name, s.c.sealed, s.c.nonce, s.c.key_id, s.c.expires_at)
        .add_columns(p.c.provider, p.c.base_url, p.c.api_format, a.c.paused_at, func.now().label("now"))
        .join_from(s, p, p.c.secret_id == s.c.id)
        .outerjoin(a, a.c.secret_id == s.c.id)
        .where(s.c.kind == PROVIDER_KIND, s.c.deleted_at.is_(None))
        .order_by(s.c.id)
    )
    async with engine.connect() as conn:
        return list((await conn.execute(statement)).all())


@asynccontextmanager
async def round_lock(engine: AsyncEngine, wait: float | None = None) -> AsyncIterator[bool]:
    """Hold ROUND_LOCK, a session advisory lock, while the block runs: True once taken, False when another process held
    it for ``wait`` seconds (ROUND_LOCK_WAIT by default; the old and the new api of a deploy run side by side). The connection is in no
    transaction meanwhile; the lock goes with the session if the connection breaks."""
    key = func.hashtextextended(ROUND_LOCK, 0)
    async with engine.connect() as conn:
        deadline = asyncio.get_running_loop().time() + (ROUND_LOCK_WAIT if wait is None else wait)
        while True:
            taken = bool(await conn.scalar(select(func.pg_try_advisory_lock(key))))
            await conn.commit()
            if taken or asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(1.0)
        try:
            yield taken
        finally:
            if taken:
                await conn.scalar(select(func.pg_advisory_unlock(key)))
                await conn.commit()
