"""The samples of machines (plan worker-machine-health, criterion a3): one row of ``tables.machine_samples`` a machine
and owner a minute, however many of the owner's daemons on it send heartbeats. The owner is part of the key: the key of
a machine is its hostname or what its daemons say, which two members can share or forge, so a member reads only the
rows of the owners whose workers they list on it (``evo_agents.hub.server.workers.repository.machines``).

Each heartbeat adds itself to the row of its machine's minute with one upsert that reads nothing first (``record``): it
counts the heartbeat, adds its worker to those that sent one, and sets each figure its health gives, keeping the one
before where it gives none. ``prune`` (the job hub.prune_machine_samples, daily) deletes the rows older than
EVO_HUB_WORKER_SAMPLE_DAYS days.

SQLAlchemy Core on ``evo_agents.hub.tables.core``; nothing here imports ``evo_agents.hub.server``.
"""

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
    """Add a heartbeat of worker ``worker_id``, of member ``owner_id``, on machine ``machine`` (``machines.key``), with
    the stored ``health`` it set, to the sample of the current minute."""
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
    """Delete the samples older than ``days`` days (EVO_HUB_WORKER_SAMPLE_DAYS), on machine_samples_minute_idx."""
    s = tables.machine_samples
    async with engine.begin() as conn:
        deleted = (await conn.execute(delete(s).where(s.c.minute < func.now() - timedelta(days=days)))).rowcount
    log.info("machine samples pruned", extra={"deleted": deleted, "days": days})
    return {"deleted": deleted, "days": days}


__all__ = ["FIGURES", "prune", "record"]
