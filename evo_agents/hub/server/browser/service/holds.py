"""Which run holds a browser identity."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.browser.repository import holds as repository


async def follow(conn: AsyncConnection, run_id: int, new: str) -> None:
    if new not in runs.HELD_STATES:
        await repository.release(conn, run_id)
        return
    if new == "leased":
        await take(conn, run_id)


async def take(conn: AsyncConnection, run_id: int) -> None:
    ids = await repository.dispatched_with(conn, run_id)
    if not ids:
        return
    await repository.hold(conn, run_id, ids)
