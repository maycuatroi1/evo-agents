"""The SQL of the capacity of a member's accounts: the usage each account last stored (never a provider call)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.tables import core as tables


async def stored_usage(conn: AsyncConnection, secret_ids: list[int]) -> dict[int, tuple[dict | None, object]]:
    """(``last_usage``, ``last_usage_at``) of each account of ``secret_ids`` that has an accounts row, by secret id."""
    a = tables.accounts
    rows = await conn.execute(
        select(a.c.secret_id, a.c.last_usage, a.c.last_usage_at).where(a.c.secret_id.in_(secret_ids))
    )
    return {row.secret_id: (row.last_usage, row.last_usage_at) for row in rows}
