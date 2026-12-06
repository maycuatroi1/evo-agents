"""Deleting files attached to messages: one its uploader drops, those no message took, and those of old runs.

The files of a chat message stay with the chat."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import attachments
from evo_agents.hub.blobs import gc as blob_gc
from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.output_prune import delete_objects
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)


async def drop(conn: AsyncConnection, where) -> list:
    a = tables.attachments
    gone = (await conn.execute(delete(a).where(where).returning(a.c.id, a.c.sha256, a.c.size))).all()
    if gone:
        await blob_gc.forget(conn, {row.sha256: (row.size, attachments.KIND) for row in gone})
    return gone


def unsent():
    a = tables.attachments
    return and_(a.c.inbox_id.is_(None), a.c.chat_message_id.is_(None))


async def remove_stale(engine: AsyncEngine, store: BlobStore | None, now: datetime | None = None) -> dict:
    cutoff = (now or datetime.now(UTC)) - attachments.STALE_AFTER
    a = tables.attachments
    async with engine.begin() as conn:
        await blob_gc.lock_exclusive(conn)
        gone = await drop(conn, and_(unsent(), a.c.created_at < cutoff))
    if gone:
        await delete_objects(engine, store)
        log.info("stale attachments removed", extra={"attachments": len(gone), "cutoff": cutoff.isoformat()})
    return {"attachments": len(gone)}


def of_runs_ended_before(days: int):
    a, r, i = tables.attachments, tables.runs, tables.run_inbox
    old = select(i.c.id).join_from(i, r, r.c.id == i.c.run_id)
    old = old.where(r.c.finished_at.is_not(None), r.c.finished_at < func.now() - timedelta(days=days))
    return a.c.inbox_id.in_(old)


async def prune_run_files(engine: AsyncEngine, store: BlobStore | None, days: int) -> dict:
    async with engine.begin() as conn:
        await blob_gc.lock_exclusive(conn)
        gone = await drop(conn, of_runs_ended_before(days))
    if gone:
        await delete_objects(engine, store)
        size = sum(row.size for row in gone)
        log.info("run attachments pruned", extra={"attachments": len(gone), "bytes": size, "days": days})
    return {"attachments": len(gone)}
