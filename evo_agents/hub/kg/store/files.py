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
from evo_agents.hub.jobs import KG_PACK, KG_QUEUE, JobQueue, kg_pack_lock, procrastinate_jobs
from evo_agents.hub.kg.store.rows import MAIN, GraphStore, assemble_graph
from evo_agents.hub.tables import core as tables
from evo_agents.kg.buildfile import layout
from evo_agents.kg.buildfile.provenance import Derivations, Provenance, Wheres
from evo_agents.kg.buildfile.write import write

if TYPE_CHECKING:
    from evo_agents.hub.config.core import HubConfig
    from evo_agents.kg.buildfile.view import BuildFile

log = logging.getLogger(__name__)

PRUNE_GRACE_SECONDS = 900.0
PROVENANCE_WAIT_SECONDS = 30.0
# worker-kg takes jobs by priority, then age; a pack behind queued builds would leave the api to write the file.
PACK_PRIORITY = 10
BRANCHES = "branches"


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


@dataclass(frozen=True)
class FileHead:
    content_hash: str
    build_id: int | None
    summary: dict
    path: Path


async def queue_pack(conn: AsyncConnection, project_id: int) -> int | None:
    key = kg_pack_lock(project_id)
    return await JobQueue.in_transaction().defer(
        KG_PACK,
        lock=key,
        queueing_lock=key,
        queue=KG_QUEUE,
        connection=conn,
        priority=PACK_PRIORITY,
        project_id=project_id,
    )


async def pack_queued(conn: AsyncConnection, project_id: int) -> bool:
    jobs = procrastinate_jobs
    found = select(jobs.c.id).where(jobs.c.lock == kg_pack_lock(project_id), jobs.c.status.in_(("todo", "doing")))
    return await conn.scalar(found.limit(1)) is not None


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
                live = await self.open_branch_names(conn, project_id, content_hash)
        path = self.path(project_id, content_hash)
        if fetched is not None:
            rows = await assemble_graph(fetched)
            del fetched
            path = await asyncio.to_thread(write, rows, path.parent)
            del rows
            give_back()
        pruned = await asyncio.to_thread(self.prune, project_id, content_hash, None, live)
        seconds = round(time.monotonic() - started, 3)
        packed = Packed(project_id, content_hash, str(path), path.stat().st_size, written, seconds, pruned)
        log.info("kg file packed" if written else "kg file already there", extra=packed.to_json())
        return packed

    def prune(
        self, project_id: int, content_hash: str, now: float | None = None, branches: frozenset[str] = frozenset()
    ) -> list[str]:
        directory, kept = self.directory(project_id), layout.file_name(content_hash)
        if not (directory / kept).exists():
            return []
        before = (time.time() if now is None else now) - PRUNE_GRACE_SECONDS
        pruned = []
        for folder, keep in ((directory, {kept}), (self.branch_directory(project_id), branches)):
            try:
                entries = sorted(folder.iterdir())
            except FileNotFoundError:
                continue
            for path in entries:
                if path.name in keep or not path.is_file():
                    continue
                try:
                    if path.stat().st_mtime < before:
                        path.unlink(missing_ok=True)
                        pruned.append(path.name)
                except FileNotFoundError:
                    continue
        return pruned

    async def open_branch_names(self, conn: AsyncConnection, project_id: int, content_hash: str) -> frozenset[str]:
        from evo_agents.hub.kg.store.branches import BranchStore

        store = BranchStore(conn, project_id)
        names = set()
        for branch in await store.branches("open"):
            ops = await store.open_ops(branch.name)
            if ops:
                names.add(self.target(project_id, content_hash, ops)[1].name)
        return frozenset(names)

    def branch_directory(self, project_id: int) -> Path:
        return self.directory(project_id) / BRANCHES

    def branch_path(self, project_id: int, content_hash: str) -> Path:
        return self.branch_directory(project_id) / layout.file_name(content_hash)

    def target(self, project_id: int, content_hash: str, ops: list[dict]) -> tuple[str, Path]:
        from evo_agents.hub.kg.store.branches import merged_hash

        if not ops:
            return content_hash, self.path(project_id, content_hash)
        branch_hash = merged_hash(content_hash, [ops])
        return branch_hash, self.branch_path(project_id, branch_hash)

    async def pack_branch(self, engine: AsyncEngine, project_id: int, name: str) -> Packed | None:
        from evo_agents.hub.kg.store.branches import BranchStore, branch_rows

        started = time.monotonic()
        async with engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                graph = GraphStore(conn, project_id)
                content_hash = await graph.content_hash()
                if content_hash is None:
                    return None
                ops = await BranchStore(conn, project_id).open_ops(name)
                packed_hash, path = self.target(project_id, content_hash, ops)
                written = not layout.current(path, packed_hash)
                fetched = await graph.fetch() if written else None
                live = await self.open_branch_names(conn, project_id, content_hash)
        if fetched is not None:
            rows = branch_rows(await assemble_graph(fetched), ops)
            del fetched
            path = await asyncio.to_thread(write, rows, path.parent)
            del rows
            give_back()
        pruned = await asyncio.to_thread(self.prune, project_id, content_hash, None, live)
        seconds = round(time.monotonic() - started, 3)
        packed = Packed(project_id, packed_hash, str(path), path.stat().st_size, written, seconds, pruned)
        log.info("kg branch file packed" if written else "kg branch file already there", extra=packed.to_json())
        return packed

    async def head(self, engine: AsyncEngine, project_id: int, branch: str | None = None) -> FileHead | None:
        from evo_agents.hub.kg.store.branches import BranchStore

        async with engine.connect() as conn:
            head = await GraphStore(conn, project_id).served_head()
            if head is None:
                return None
            ops = [] if branch is None else await BranchStore(conn, project_id).open_ops(branch)
        content_hash, build_id, summary = head
        content_hash, path = self.target(project_id, content_hash, ops)
        return FileHead(
            content_hash, build_id, summary if build_id is None else {**summary, "build_id": build_id}, path
        )

    async def open_head(
        self, engine: AsyncEngine, project_id: int, head: FileHead, held: BuildFile | None = None
    ) -> BuildFile | None:
        from evo_agents.kg.buildfile.view import BuildFile

        same = held is not None and held.content_hash == head.content_hash
        if not same and not await asyncio.to_thread(layout.current, head.path, head.content_hash):
            return None
        async with engine.connect() as conn:
            units = await GraphStore(conn, project_id).units()
        provenance = StoredProvenance(engine, project_id)
        found = {"build": head.build_id or 0, "summary": head.summary, "units": units, "provenance": provenance}
        if same:
            assert held is not None
            return held.renamed(**found)
        return await asyncio.to_thread(BuildFile.open, head.path, content_hash=head.content_hash, **found)

    async def opened(self, engine: AsyncEngine, project_id: int, branch: str | None = None) -> BuildFile | None:
        head = await self.head(engine, project_id, branch)
        return None if head is None else await self.open_head(engine, project_id, head)


class StoredProvenance(Provenance):
    def __init__(self, engine: AsyncEngine, project_id: int, branch_id: int = MAIN):
        self.engine, self.project_id, self.branch_id = engine, project_id, branch_id
        self.loop = asyncio.get_running_loop()

    def _off_loop(self) -> None:
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if here is self.loop:
            raise RuntimeError("the provenance of a build's file is read from a thread off its event loop")

    def of(self, elem_id: str) -> tuple[Wheres, Derivations]:
        self._off_loop()
        return asyncio.run_coroutine_threadsafe(self.read(elem_id), self.loop).result(PROVENANCE_WAIT_SECONDS)

    def of_many(self, elem_ids) -> dict[str, tuple[Wheres, Derivations]]:
        self._off_loop()
        return asyncio.run_coroutine_threadsafe(self.read_many(elem_ids), self.loop).result(PROVENANCE_WAIT_SECONDS)

    async def read(self, elem_id: str) -> tuple[Wheres, Derivations]:
        async with self.engine.connect() as conn:
            return await GraphStore(conn, self.project_id, self.branch_id).provenance_of(elem_id)

    async def read_many(self, elem_ids) -> dict[str, tuple[Wheres, Derivations]]:
        async with self.engine.connect() as conn:
            return await GraphStore(conn, self.project_id, self.branch_id).provenance_of_many(elem_ids)


class UnknownProject(LookupError):
    pass


async def pack_project(
    config: HubConfig, project: str, *, again: bool = False, branch: str | None = None
) -> Packed | None:
    pool = await open_pool(config)
    engine = make_engine(pool)
    try:
        async with engine.connect() as conn:
            project_id = await conn.scalar(select(tables.projects.c.id).where(tables.projects.c.name == project))
        if project_id is None:
            raise UnknownProject(f"this hub has no project {project}")
        files = GraphFiles(config.kg_files)
        if branch is not None:
            return await files.pack_branch(engine, project_id, branch)
        return await files.pack(engine, project_id, again=again)
    finally:
        await engine.dispose()
        await pool.close()
