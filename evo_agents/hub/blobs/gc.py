"""Deleting blobs nothing refers to any longer, without a moment when a row names an object that is gone.

docs/hub.md, section Blob store, describes the blob lock and the two transactions."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import BigInteger, Text, any_, column, delete, exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.blobs.core import BlobStore, blob_key
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

LOCK_KEY = 0x65766F2D626C6F62  # "evo-blob" in ASCII; the migrations' lock is another key
KEEP_DELETED = timedelta(days=30)


def hashes_in(sha256, hashes: list[str]):
    return sha256 == any_(literal(hashes, ARRAY(Text)))


def _referenced(hashes: list[str]):
    h = func.unnest(literal(hashes, ARRAY(Text))).table_valued(column("sha256", Text)).render_derived(name="h")
    references = (
        tables.blobs.c.sha256,
        tables.skill_versions.c.sha256,
        tables.plugin_versions.c.sha256,
        tables.kg_builds.c.artifact_sha256,
        tables.kg_ingests.c.log_sha256,
        tables.kg_pending_runs.c.log_sha256,
        tables.transcript_parts.c.sha256,
        tables.chats.c.image_sha256,
        tables.run_outputs.c.sha256,
        tables.attachments.c.sha256,
        tables.browser_identities.c.sha256,
        tables.browser_identities.c.previous_sha256,
        tables.docs.images.c.sha256,
    )
    return select(h.c.sha256).where(or_(*(exists().where(sha256 == h.c.sha256) for sha256 in references)))


@dataclass(frozen=True)
class Deleted:
    objects: int
    bytes: int
    dropped: int


async def lock_exclusive(conn: AsyncConnection) -> None:
    await conn.execute(select(func.pg_advisory_xact_lock(literal(LOCK_KEY, BigInteger))))


async def lock_shared(conn: AsyncConnection) -> None:
    await conn.execute(select(func.pg_advisory_xact_lock_shared(literal(LOCK_KEY, BigInteger))))


async def referenced(conn: AsyncConnection, hashes) -> set[str]:
    return set((await conn.execute(_referenced(sorted(set(hashes))))).scalars())


async def forget(conn: AsyncConnection, blobs: dict[str, tuple[int, str]]) -> list[str]:
    still = await referenced(conn, blobs)
    gone = sorted(sha for sha in blobs if sha not in still)
    if gone:
        deletions = tables.blob_deletions
        d = (
            func.unnest(
                literal(gone, ARRAY(Text)),
                literal([blobs[sha][0] for sha in gone], ARRAY(BigInteger)),
                literal([blobs[sha][1] for sha in gone], ARRAY(Text)),
            )
            .table_valued(column("sha256", Text), column("size", BigInteger), column("kind", Text))
            .render_derived(name="d")
        )
        recorded = pg_insert(deletions).from_select(["sha256", "size", "kind"], select(d.c.sha256, d.c.size, d.c.kind))
        again = {"size": recorded.excluded.size, "kind": recorded.excluded.kind}
        await conn.execute(
            recorded.on_conflict_do_update(
                index_elements=[deletions.c.sha256], set_={**again, "requested_at": func.now(), "deleted_at": None}
            )
        )
    return gone


async def revive(conn: AsyncConnection, hashes) -> list[str]:
    deletions = tables.blob_deletions
    revived = delete(deletions).where(hashes_in(deletions.c.sha256, sorted(set(hashes)))).returning(deletions.c.sha256)
    return sorted((await conn.execute(revived)).scalars())


async def pending(conn: AsyncConnection) -> tuple[int, int]:
    deletions = tables.blob_deletions
    waiting = select(func.count(), func.coalesce(func.sum(deletions.c.size), 0)).where(deletions.c.deleted_at.is_(None))
    count, size = (await conn.execute(waiting)).one()
    return int(count), int(size)


async def delete_pending(engine, store: BlobStore) -> Deleted:
    deletions = tables.blob_deletions
    async with engine.begin() as conn:
        await lock_exclusive(conn)
        waiting = (
            select(deletions.c.sha256, deletions.c.size)
            .where(deletions.c.deleted_at.is_(None))
            .order_by(deletions.c.sha256)
            .with_for_update()
        )
        sizes = {row.sha256: row.size for row in await conn.execute(waiting)}
        again = await referenced(conn, sizes)
        if again:
            await conn.execute(delete(deletions).where(hashes_in(deletions.c.sha256, sorted(again))))
        doomed = sorted(sha for sha in sizes if sha not in again)
        if doomed:
            await asyncio.to_thread(store.delete, [blob_key(sha) for sha in doomed])
            deleted = update(deletions).values(deleted_at=func.now()).where(hashes_in(deletions.c.sha256, doomed))
            await conn.execute(deleted)
        await conn.execute(delete(deletions).where(deletions.c.deleted_at < func.now() - KEEP_DELETED))
    result = Deleted(len(doomed), sum(sizes[sha] for sha in doomed), len(again))
    if doomed or again:
        log.info(
            "unreferenced blobs deleted",
            extra={"objects": result.objects, "bytes": result.bytes, "referenced_again": result.dropped},
        )
    return result
