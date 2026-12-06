"""The file of the head of each project's graph (``evo_agents.kg.buildfile``) in the volume api and worker-kg share:
the job hub.kg_pack and `hub kg pack` write it from the tables, the api maps it."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.db import make_engine, open_pool
from evo_agents.hub.heap import give_back
from evo_agents.hub.jobs import KG_PACK, KG_QUEUE, JobQueue, kg_pack_lock
from evo_agents.hub.kg.store.rows import GraphStore, assemble_graph
from evo_agents.hub.tables import core as tables
from evo_agents.kg.buildfile import layout
from evo_agents.kg.buildfile.write import write

if TYPE_CHECKING:
    from evo_agents.hub.config.core import HubConfig

log = logging.getLogger(__name__)

PRUNE_GRACE_SECONDS = 900.0


@dataclass(frozen=True)
class Packed:
    project_id: int
    content_hash: str
    path: str
    bytes: int
    written: bool
    seconds: float
    pruned: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)


async def queue_pack(conn: AsyncConnection, project_id: int) -> int | None:
    key = kg_pack_lock(project_id)
    return await JobQueue.in_transaction().defer(
        KG_PACK, lock=key, queueing_lock=key, queue=KG_QUEUE, connection=conn, project_id=project_id
    )


@dataclass(frozen=True)
class GraphFiles:
    root: Path

    def directory(self, project_id: int) -> Path:
        return self.root / str(project_id)

    def path(self, project_id: int, content_hash: str) -> Path:
        return self.directory(project_id) / layout.file_name(content_hash)

    def holds(self, project_id: int, content_hash: str) -> bool:
        return layout.current(self.path(project_id, content_hash), content_hash)

    async def pack(self, engine: AsyncEngine, project_id: int, *, again: bool = False) -> Packed | None:
        started = time.monotonic()
        async with engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                graph = GraphStore(conn, project_id)
                content_hash = await graph.content_hash()
                if content_hash is None:
                    return None
                written = again or not self.holds(project_id, content_hash)
                fetched = await graph.fetch() if written else None
        path = self.path(project_id, content_hash)
        if fetched is not None:
            rows = await assemble_graph(fetched)
            del fetched
            path = await asyncio.to_thread(write, rows, path.parent)
            del rows
            give_back()
        pruned = await asyncio.to_thread(self.prune, project_id, content_hash)
        seconds = round(time.monotonic() - started, 3)
        packed = Packed(project_id, content_hash, str(path), path.stat().st_size, written, seconds, pruned)
        log.info("kg file packed" if written else "kg file already there", extra=packed.to_json())
        return packed

    def prune(self, project_id: int, content_hash: str, now: float | None = None) -> list[str]:
        directory, kept = self.directory(project_id), layout.file_name(content_hash)
        try:
            head_written = (directory / kept).stat().st_mtime
        except FileNotFoundError:
            return []
        before = (time.time() if now is None else now) - PRUNE_GRACE_SECONDS
        if head_written > before:
            return []
        pruned = []
        for path in sorted(directory.iterdir()):
            if path.name != kept and path.is_file() and path.stat().st_mtime < before:
                path.unlink(missing_ok=True)
                pruned.append(path.name)
        return pruned


class UnknownProject(LookupError):
    pass


async def pack_project(config: HubConfig, project: str, *, again: bool = False) -> Packed | None:
    pool = await open_pool(config)
    engine = make_engine(pool)
    try:
        async with engine.connect() as conn:
            project_id = await conn.scalar(select(tables.projects.c.id).where(tables.projects.c.name == project))
        if project_id is None:
            raise UnknownProject(f"this hub has no project {project}")
        return await GraphFiles(config.kg_files).pack(engine, project_id, again=again)
    finally:
        await engine.dispose()
        await pool.close()
