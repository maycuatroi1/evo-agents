"""The samples of machines: one row a machine, owner and minute of heartbeats. The owner is part of the key, since
two members can share or forge a machine's key."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import BigInteger, any_, case, delete, func, literal
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import machines
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

FIGURES = ("cpu_pct", "load1", "pressure_pct", "memory_used_pct", "stall_pct", "disk_free_gb")


async def record(conn: AsyncConnection, machine: str, owner_id: int, worker_id: int, health: dict | None) -> None:
    s = tables.machine_samples
    figures = machines.sample_figures(health)
    minute = func.date_trunc("minute", func.now())
    worker = literal(worker_id, BigInteger)
    statement = insert(s).values(
        machine=machine, owner_id=owner_id, minute=minute, heartbeats=1, worker_ids=[worker_id], **figures
    )
    excluded = statement.excluded
    statement = statement.on_conflict_do_update(
        index_elements=[s.c.machine, s.c.owner_id, s.c.minute],
        set_={
            "heartbeats": s.c.heartbeats + 1,
            "worker_ids": case(
                (worker == any_(s.c.worker_ids), s.c.worker_ids), else_=func.array_append(s.c.worker_ids, worker)
            ),
            **{name: func.coalesce(excluded[name], s.c[name]) for name in FIGURES},
        },
    )
    await conn.execute(statement)


async def prune(engine: AsyncEngine, days: int) -> dict:
    s = tables.machine_samples
    async with engine.begin() as conn:
        deleted = (await conn.execute(delete(s).where(s.c.minute < func.now() - timedelta(days=days)))).rowcount
    log.info("machine samples pruned", extra={"deleted": deleted, "days": days})
    return {"deleted": deleted, "days": days}


__all__ = ["FIGURES", "prune", "record"]
