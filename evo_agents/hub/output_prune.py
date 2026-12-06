"""Deleting outputs of runs: one a member deletes, and those of source tool that go with their run's events,
with the blobs no output names any longer (docs/hub.md, Outputs of runs)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import and_, delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import outputs
from evo_agents.hub.blobs import gc as blob_gc
from evo_agents.hub.blobs.core import BlobStore, BlobStoreUnavailable
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)


@dataclass
class Dropped:
    outputs: list = field(default_factory=list)
    blobs: int = 0

    @property
    def bytes(self) -> int:
        return sum(row.size for row in self.outputs)


def _named(project_id):
    o, b = tables.run_outputs, tables.blobs
    return select(o.c.id).where(o.c.sha256 == b.c.sha256, o.c.project_id == project_id).correlate(b).exists()


async def drop(conn: AsyncConnection, where) -> Dropped:
    o, b = tables.run_outputs, tables.blobs
    gone = (
        await conn.execute(delete(o).where(where).returning(o.c.id, o.c.run_id, o.c.project_id, o.c.sha256, o.c.size))
    ).all()
    if not gone:
        return Dropped()
    by_project: dict[int, set[str]] = {}
    for row in gone:
        by_project.setdefault(row.project_id, set()).add(row.sha256)
    left: dict[str, tuple[int, str]] = {}
    for project_id, hashes in by_project.items():
        released = await conn.execute(
            delete(b)
            .where(
                b.c.project_id == project_id, b.c.kind == outputs.KIND, blob_gc.hashes_in(b.c.sha256, sorted(hashes))
            )
            .where(~_named(project_id))
            .returning(b.c.sha256, b.c.size)
        )
        left.update({row.sha256: (row.size, outputs.KIND) for row in released})
    await blob_gc.forget(conn, left)
    return Dropped(list(gone), len(left))


async def delete_objects(engine: AsyncEngine, store: BlobStore | None) -> None:
    if store is None:
        return
    try:
        await blob_gc.delete_pending(engine, store)
    except BlobStoreUnavailable:
        log.warning("output blobs not deleted from the store yet; a later pass deletes them")


def tool_outputs_of_runs_ended_before(days: int):
    r, o, k = tables.runs, tables.run_outputs, tables.run_output_links
    old = select(r.c.id).where(r.c.finished_at.is_not(None), r.c.finished_at < func.now() - timedelta(days=days))
    return and_(o.c.source == outputs.TOOL, o.c.run_id.in_(old), ~exists().where(k.c.output_id == o.c.id))


async def prune_tool_outputs(engine: AsyncEngine, store: BlobStore | None, days: int) -> dict:
    async with engine.begin() as conn:
        await blob_gc.lock_exclusive(conn)
        dropped = await drop(conn, tool_outputs_of_runs_ended_before(days))
    if dropped.outputs:
        await delete_objects(engine, store)
        log.info(
            "tool outputs pruned",
            extra={"outputs": len(dropped.outputs), "bytes": dropped.bytes, "blobs": dropped.blobs, "days": days},
        )
    return {"tool_outputs": len(dropped.outputs), "tool_output_bytes": dropped.bytes}
