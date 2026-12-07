"""The api's graphs: the file of each project's graph head, which worker-kg writes, mapped through evo_kgcore and
swapped for the next head's at each notice of the channel kg_graph (docs/hub.md, Knowledge graphs)."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import sys
import time
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import db
from evo_agents.hub.config.core import KG_FILES_ENV
from evo_agents.hub.kg.serve.files import Held, load
from evo_agents.hub.kg.store import branches as kg_branches
from evo_agents.hub.kg.store.files import FileHead, GraphFiles, pack_queued
from evo_agents.hub.kg.store.rows import CHANNEL, MAIN, GraphStore
from evo_agents.hub.tables import core as tables
from evo_agents.kg.buildfile import layout

if TYPE_CHECKING:
    from evo_agents.hub.config.core import HubConfig
    from evo_agents.hub.kg.serve.process import KgProcess

log = logging.getLogger(__name__)

REQUEST_WINDOW_SECONDS = 1.0
HELD_PROJECTS = 16
HELD_BRANCHES = 8
FRESH_WAIT = 5.0
FIRST_WAIT = 20.0
RECHECK_SECONDS = 30.0
WARM_DELAY = 0.0
WARM_DEADLINE = 240.0
WARM_DAYS = 7
KEPT_OPENS = 8
FILE_POLL_SECONDS = 1.0
PACK_WAIT_SECONDS = 300.0
PACK_RETRY_SECONDS = 60.0
PACK_TIMEOUT_SECONDS = 1800.0
PACK_ERROR_CHARS = 500
OPENED, SAME_FILE, PACKED = "opened", "same file", "packed"


def requests_waiting() -> bool:
    return any(pool.serving(REQUEST_WINDOW_SECONDS, but="task:kg-") for pool in db.live)


def memory_limit() -> int | None:
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            text = Path(path).read_text().strip()
        except OSError:
            continue
        return int(text) if text.isdigit() and int(text) < 2**60 else None  # "max", or v1's way to say none
    return None


def resident(pid: int | str = "self") -> int:
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


def anonymous(pid: int | str = "self") -> int | None:
    try:
        lines = Path(f"/proc/{pid}/status").read_text().splitlines()
    except OSError:
        return None
    found = next((line.split()[1] for line in lines if line.startswith("RssAnon:")), None)
    return None if found is None else int(found) * 1024


def mapped_bytes(path: str | None, pid: int | str = "self") -> int | None:
    if not path:
        return None
    try:
        text = Path(f"/proc/{pid}/smaps").read_text()
    except OSError:
        return None
    total, inside = 0, False
    for line in text.splitlines():
        head, _, rest = line.partition(" ")
        if "-" in head and not head.endswith(":"):
            inside = rest.rstrip().removesuffix(" (deleted)").endswith(path)
        elif inside and head == "Rss:":
            total += int(rest.split()[0]) * 1024
    return total


class PackFailed(Exception):
    pass


class Packer(Protocol):
    async def pack(self, engine: AsyncEngine, project_id: int, branch: str | None = None) -> None: ...


@dataclass(frozen=True)
class PackProcess:
    dsn: str | None = None
    data_dir: Path | None = None
    files_dir: Path | None = None
    timeout: float = PACK_TIMEOUT_SECONDS

    @classmethod
    def of(cls, config: HubConfig) -> PackProcess:
        return cls(config.dsn, config.data_dir, config.kg_files)

    def command(self, project: str, branch: str | None = None) -> list[str]:
        found = [sys.executable, "-m", "evo_agents", "hub", "kg", "pack", "--project", project, "--json"]
        return found if branch is None else [*found, "--branch", branch]

    def environment(self) -> dict[str, str]:
        env = dict(os.environ)
        for name, value in (
            ("EVO_HUB_DSN", self.dsn),
            ("EVO_HUB_DATA_DIR", self.data_dir),
            (KG_FILES_ENV, self.files_dir),
        ):
            if value is not None:
                env[name] = str(value)
        return env

    async def pack(self, engine: AsyncEngine, project_id: int, branch: str | None = None) -> None:
        async with engine.connect() as conn:
            project = await conn.scalar(select(tables.projects.c.name).where(tables.projects.c.id == project_id))
        if project is None:
            raise PackFailed(f"this hub has no project {project_id}")
        process = await asyncio.create_subprocess_exec(
            *self.command(project, branch),
            env=self.environment(),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, err = await asyncio.wait_for(process.communicate(), self.timeout)
        except TimeoutError as exc:
            raise PackFailed(f"hub kg pack ran past {self.timeout:.0f} s") from exc
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode != 0:
            last = next((line for line in reversed(err.decode(errors="replace").splitlines()) if line.strip()), "")
            raise PackFailed(f"hub kg pack exited {process.returncode}: {last[:PACK_ERROR_CHARS]}")


@dataclass(frozen=True)
class PackHere:
    files: GraphFiles

    async def pack(self, engine: AsyncEngine, project_id: int, branch: str | None = None) -> None:
        if branch is None:
            await self.files.pack(engine, project_id)
        else:
            await self.files.pack_branch(engine, project_id, branch)


class FileCoordinator:
    api: ClassVar[FileCoordinator | None] = None

    def __init__(
        self,
        engine: AsyncEngine | None = None,
        listener=None,
        files: GraphFiles | None = None,
        packer: Packer | None = None,
        warm_bytes: int | None = None,
        process: KgProcess | None = None,
    ):
        self.engine, self.files, self.packer, self.warm_bytes = engine, files, packer, warm_bytes
        self.process = process
        self._listener = listener
        self._held: dict[int, Held] = {}
        self._branches: dict[tuple[int, str], tuple[tuple, Held]] = {}
        self._opening: dict[int, asyncio.Task] = {}
        self._again: dict[int, bool] = {}
        self._began: dict[int, float] = {}
        self._took: dict[int, float] = {}
        self._asked: dict[int, tuple[int, float]] = {}
        self._awaited: dict[int, tuple[str, asyncio.Task]] = {}
        self._failed: dict[tuple[int, str | None], float] = {}
        self._packs: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
        self._tasks: set[asyncio.Task] = set()
        self._opens: dict[int, collections.deque[dict]] = {}
        self._served: dict[int, int | None] = {}
        self._dropped: list[weakref.ref] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closing = False
        self.warming: list[int] = []
        if listener is not None:
            listener.on(CHANNEL, self.notified)

    async def get(self, project_id: int) -> Held | None:
        if self._listener is not None:
            self._listener.start()
        held = self._held.pop(project_id, None)
        if held is not None:
            self._held[project_id] = held
            return self._given(project_id, held)
        return self._given(project_id, await asyncio.shield(self._open(project_id)))

    async def current(self, project_id: int, build_id: int, wait: float | None = None) -> Held | None:
        held = await self.get(project_id)
        if held is None or held.build_id == build_id:
            return held
        loop = asyncio.get_running_loop()
        asked = self._asked.get(project_id)
        if asked is None or asked[0] != build_id or loop.time() - asked[1] > RECHECK_SECONDS:
            self._asked[project_id] = build_id, loop.time()
            self._soon(project_id)
        task = self._opening.get(project_id)
        wait = FRESH_WAIT if wait is None else wait
        if task is not None:
            wait -= loop.time() - self._began.get(project_id, loop.time())
        if task is None or wait <= 0:
            return held
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(task), wait)
        return self._given(project_id, self._held.get(project_id, held))

    async def ready(self, project_id: int, build_id: int, wait: float | None = None) -> Held | None:
        if project_id in self._held:
            return await self.current(project_id, build_id)
        if self._listener is not None:
            self._listener.start()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(self._open(project_id)), FIRST_WAIT if wait is None else wait)
        return await self.current(project_id, build_id) if project_id in self._held else None

    async def held(self, project_id: int, build_id: int) -> Held | None:
        return await self.ready(project_id, build_id, wait=FRESH_WAIT)

    def held_build(self, project_id: int) -> int | None:
        held = self._held.get(project_id)
        return None if held is None else held.build_id

    def loading(self, project_id: int) -> float | None:
        if self._loop is None or project_id not in self._began:
            return None
        return self._loop.time() - self._began[project_id]

    def retry_after(self, project_id: int) -> int:
        took = self._took.get(project_id)
        return max(10, round(took - (self.loading(project_id) or 0.0))) if took else 60

    def unready(self, project_id: int) -> str:
        ran = self.loading(project_id) or 0.0
        took = self._took.get(project_id)
        left = (
            f"about {max(10, round(took - ran))} s more, as the last opening took {round(took)} s"
            if took
            else "a missing file is written from the database first"
        )
        return (
            f"the hub is opening this project's graph file (for {round(ran)} s so far; {left}): "
            "call this tool again then; the hub's other tools answer meanwhile"
        )

    def claimed(self, project_id: int) -> asyncio.Task | None:
        if project_id in self._held or self.engine is None:
            return None
        try:
            return self._open(project_id)
        except RuntimeError:
            return None

    def warm(self, delay: float | None = None) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(
            self._warm(WARM_DELAY if delay is None else delay), name="kg-warm"
        )
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    async def _warm(self, delay: float) -> None:
        await asyncio.sleep(delay)
        assert self.engine is not None
        async with self.engine.connect() as conn:
            self.warming = await self._searched(conn)
        for project_id in self.warming:
            if self.warm_bytes is not None and resident() > self.warm_bytes:
                log.warning(
                    "kg warm stopped for memory", extra={"unwarmed": self.unwarmed(), "warm_bytes": self.warm_bytes}
                )
                break
            if project_id in self._held:
                continue
            try:
                await self.get(project_id)
            except Exception:  # one project's file failing leaves the others to open
                log.warning("kg warm: a file did not open", extra={"project_id": project_id}, exc_info=True)
        log.info("kg files warmed", extra={"projects": self.warming, "held": list(self._held)})

    def unwarmed(self) -> list[int]:
        return [project_id for project_id in self.warming if project_id not in self._held]

    async def _searched(self, conn: AsyncConnection) -> list[int]:
        labels, heads = tables.kg_query_labels, tables.kg_graph_heads
        since = datetime.now(UTC) - timedelta(days=WARM_DAYS)
        found = await conn.scalars(
            select(labels.c.project_id)
            .where(
                labels.c.created_at >= since,
                select(heads.c.build_id)
                .where(heads.c.project_id == labels.c.project_id, heads.c.branch_id == MAIN)
                .exists(),
            )
            .group_by(labels.c.project_id)
            .order_by(func.count().desc(), labels.c.project_id)
            .limit(HELD_PROJECTS)
        )
        return list(found.all())

    async def branch(self, project_id: int, name: str) -> Held:
        assert self.engine is not None and self.files is not None
        async with self.engine.connect() as conn:
            branch = await kg_branches.BranchStore(conn, project_id).get(name)
            head = await GraphStore(conn, project_id).served_head()
        key = branch.id, branch.status, branch.ops, None if head is None else head[:2]
        found = self._branches.pop((project_id, name), None)
        if found is None or found[0] != key:
            found = key, await self._branch_file(project_id, name, key)
        self._branches[(project_id, name)] = found
        while len(self._branches) > HELD_BRANCHES:
            self._branches.pop(next(iter(self._branches)))
        return found[1]

    async def _branch_file(self, project_id: int, name: str, key: tuple) -> Held:
        assert self.engine is not None and self.files is not None
        if key[3] is None:
            raise kg_branches.BranchError(503, "the project has no graph on this hub yet")
        main = self._held.get(project_id)
        if (key[1] != "open" or not key[2]) and main is not None and main.content_hash == key[3][0]:
            return main
        built = await self.files.opened(self.engine, project_id, name)
        if built is None:
            try:
                await self._pack(project_id, name)
            except PackFailed as exc:
                raise kg_branches.BranchError(503, f"the branch's graph file could not be written: {exc}") from exc
            built = await self.files.opened(self.engine, project_id, name)
        if built is None:
            raise kg_branches.BranchError(503, "main's graph changed meanwhile: call this tool again")
        return Held(key[3][1], built, _now())

    def notified(self, payload: str | None) -> None:
        if payload is None:
            projects = list(self._held)
        else:
            try:
                note = json.loads(payload)
            except ValueError:
                return
            if not isinstance(note, dict) or note.get("branch_id", MAIN) != MAIN:
                return
            if note.get("project_id") not in self._held:
                return
            projects = [note["project_id"]]
        for project_id in projects:
            self._soon(project_id)

    def _open(self, project_id: int, pack: bool = False) -> asyncio.Task:
        task = self._opening.get(project_id)
        if task is not None and not task.done():
            return task
        self._loop = loop = asyncio.get_running_loop()
        task = loop.create_task(self._refresh(project_id, pack), name=f"kg-file-{project_id}")
        self._opening[project_id], self._began[project_id] = task, loop.time()
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _soon(self, project_id: int, pack: bool = False) -> None:
        task = self._opening.get(project_id)
        if task is not None and not task.done():
            self._again[project_id] = self._again.get(project_id, False) or pack
            return
        self._open(project_id, pack)

    async def _refresh(self, project_id: int, pack: bool) -> Held | None:
        began = time.time()
        try:
            return await self._read(project_id, pack, began)
        finally:
            if self._opening.get(project_id) is asyncio.current_task():
                del self._opening[project_id]
                queued = self._began.pop(project_id, None)
                if queued is not None:
                    self._took[project_id] = asyncio.get_running_loop().time() - queued
            if project_id in self._again and not self._closing:
                self._open(project_id, self._again.pop(project_id))

    async def _read(self, project_id: int, pack: bool, began: float) -> Held | None:
        assert self.engine is not None and self.files is not None
        for _ in range(2):
            head = await self.files.head(self.engine, project_id)
            held = self._held.get(project_id)
            if head is None:
                return held
            if held is not None and (held.content_hash, held.build_id) == (head.content_hash, head.build_id):
                return held
            built = await self.files.open_head(self.engine, project_id, head, None if held is None else held.file)
            if built is None and held is not None and not pack and await self._worker_packs(project_id):
                self._await_file(project_id, head)
                return held
            pack_s = None
            if built is None:
                pack_s = await self._pack(project_id)
                built = await self.files.open_head(self.engine, project_id, head)
            if built is None:
                continue
            found = Held(head.build_id, built, _now())
            if self.process is not None:
                await self.process.opened(built, wait=held is not None)
            same = held is not None and held.file.core is built.core
            how = PACKED if pack_s is not None else SAME_FILE if same else OPENED
            self._keep(project_id, found)
            await self._record(project_id, found, held, how, began, pack_s)
            return found
        return self._held.get(project_id)

    async def _worker_packs(self, project_id: int) -> bool:
        assert self.engine is not None
        async with self.engine.connect() as conn:
            return await pack_queued(conn, project_id)

    def _await_file(self, project_id: int, head: FileHead) -> None:
        awaited = self._awaited.get(project_id)
        if awaited is not None and awaited[0] == head.content_hash and not awaited[1].done():
            return
        if awaited is not None:
            awaited[1].cancel()
        task = asyncio.get_running_loop().create_task(
            self._file_written(project_id, head), name=f"kg-file-wait-{project_id}"
        )
        self._awaited[project_id] = head.content_hash, task
        self._tasks.add(task)
        task.add_done_callback(self._done)
        log.info("kg file awaited from worker-kg", extra={"project_id": project_id, "content_hash": head.content_hash})

    async def _file_written(self, project_id: int, head: FileHead) -> None:
        loop = asyncio.get_running_loop()
        deadline, written = loop.time() + PACK_WAIT_SECONDS, False
        try:
            while not written and loop.time() < deadline:
                await asyncio.sleep(FILE_POLL_SECONDS)
                held = self._held.get(project_id)
                if held is not None and held.content_hash == head.content_hash:
                    return
                written = await asyncio.to_thread(layout.current, head.path, head.content_hash)
        finally:
            awaited = self._awaited.get(project_id)
            if awaited is not None and awaited[1] is asyncio.current_task():
                del self._awaited[project_id]
        if not written:
            log.warning(
                "kg file not written by worker-kg in time; the api writes it",
                extra={"project_id": project_id, "content_hash": head.content_hash, "waited_s": PACK_WAIT_SECONDS},
            )
        self._soon(project_id, pack=not written)

    async def _pack(self, project_id: int, branch: str | None = None) -> float:
        if self.packer is None or self.engine is None:
            raise PackFailed("no packer writes a missing graph file here")
        loop = asyncio.get_running_loop()
        failed = self._failed.get((project_id, branch))
        if failed is not None and loop.time() - failed < PACK_RETRY_SECONDS:
            raise PackFailed(f"writing this graph's file failed {round(loop.time() - failed)} s ago")
        started = time.perf_counter()
        lock = self._packs.get(loop)
        if lock is None:
            lock = self._packs[loop] = asyncio.Lock()
        async with lock:
            try:
                await self.packer.pack(self.engine, project_id, branch)
            except Exception as exc:
                self._failed[(project_id, branch)] = loop.time()
                log.warning("kg file not packed", extra={"project_id": project_id, "branch": branch, "error": str(exc)})
                if isinstance(exc, PackFailed):
                    raise
                raise PackFailed(f"{type(exc).__name__}: {exc}") from exc
        self._failed.pop((project_id, branch), None)
        seconds = round(time.perf_counter() - started, 3)
        log.info("kg file packed for the api", extra={"project_id": project_id, "branch": branch, "s": seconds})
        return seconds

    def _keep(self, project_id: int, held: Held) -> None:
        old = self._held.pop(project_id, None)
        self._held[project_id] = held
        if old is not None and old.file is not held.file:
            self._dropped.append(weakref.ref(old.file))
        while len(self._held) > HELD_PROJECTS:
            dropped = next(iter(self._held))
            self._dropped.append(weakref.ref(self._held.pop(dropped).file))
            self._asked.pop(dropped, None)

    def lingering(self) -> int:
        self._dropped = [ref for ref in self._dropped if ref() is not None]
        return len(self._dropped)

    def _given(self, project_id: int, held: Held | None) -> Held | None:
        if held is not None and self._served.get(project_id) != held.build_id:
            self._served[project_id] = held.build_id
            for entry in reversed(self._opens.get(project_id, ())):
                if entry["build_id"] == held.build_id:
                    if entry.get("first_served_at") is None:
                        entry["first_served_at"] = _now()
                        entry["first_served_after_s"] = _after(entry.get("finished_at"), entry["first_served_at"])
                    break
        return held

    async def _record(
        self, project_id: int, held: Held, old: Held | None, how: str, began: float, pack_s: float | None
    ) -> None:
        entry = {
            "build_id": held.build_id,
            "content_hash": held.content_hash,
            "held_build_id": None if old is None else old.build_id,
            "how": how,
            "bytes": held.file.core.file_bytes,
            "began_at": datetime.fromtimestamp(began, UTC).isoformat(),
            "opened_at": held.opened_at,
            "s": round(time.time() - began, 3),
            "pack_s": pack_s,
            "finished_at": None,
            "opened_after_s": None,
            "first_served_at": None,
            "first_served_after_s": None,
        }
        self._opens.setdefault(project_id, collections.deque(maxlen=KEPT_OPENS)).append(entry)
        log.info("kg file opened", extra={"project_id": project_id, **entry, "lingering": self.lingering()})
        if held.build_id is None or self.engine is None:
            return
        finished = None
        with contextlib.suppress(Exception):
            async with self.engine.connect() as conn:
                finished = await conn.scalar(
                    select(tables.kg_builds.c.finished_at).where(tables.kg_builds.c.id == held.build_id)
                )
        if isinstance(finished, datetime):
            entry["finished_at"] = finished.astimezone(UTC).isoformat()
            entry["opened_after_s"] = _after(entry["finished_at"], entry["opened_at"])
            entry["first_served_after_s"] = _after(entry["finished_at"], entry["first_served_at"])

    def report(self, project_id: int) -> dict:
        held = self._held.get(project_id)
        limit, heap = memory_limit(), anonymous()
        mapped = None if held is None else mapped_bytes(os.path.realpath(held.file.core.path))
        own = None if held is None else held.file.heap()
        awaited = self._awaited.get(project_id)
        return {
            "build_id": None if held is None else held.build_id,
            "content_hash": None if held is None else held.content_hash,
            "bytes": None if held is None else held.file.core.file_bytes,
            "opened_at": None if held is None else held.opened_at,
            "mapped_mb": None if mapped is None else mapped >> 20,
            "heap_mb": None if own is None else own >> 20,
            "graph_mb": None if mapped is None or own is None else (mapped + own) >> 20,
            "anon_mb": None if heap is None else heap >> 20,
            "resident_mb": resident() >> 20,
            "limit_mb": None if limit is None else limit >> 20,
            "opening_s": None if (ran := self.loading(project_id)) is None else round(ran, 1),
            "awaiting": None if awaited is None else awaited[0],
            "lingering": self.lingering(),
            "opens": [dict(entry) for entry in reversed(tuple(self._opens.get(project_id, ())))],
            "process": None if self.process is None else self.process.report(None if held is None else held.file),
        }

    def project_of(self, build_id: int | None) -> int | None:
        for project_id, held in list(self._held.items()):
            if held.build_id == build_id:
                return project_id
        return None

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("kg file open failed", exc_info=task.exception())

    def use(self, engine: AsyncEngine) -> None:
        if engine is not self.engine:
            for kept in (self._held, self._branches, self._opening, self._awaited, self._again, self._asked):
                kept.clear()
        self.engine = engine

    def serve(self, engine: AsyncEngine) -> None:
        self.use(engine)
        FileCoordinator.api = self

    async def close(self) -> None:
        self._closing = True
        if FileCoordinator.api is self:
            FileCoordinator.api = None
        tasks = [*self._tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.process is not None:
            await self.process.close()


async def shared(
    engine: AsyncEngine, project_id: int, build_id: int | None = None, data_dir: Path | str | None = None
) -> Held | None:
    coordinator = FileCoordinator.api
    if coordinator is None or coordinator.engine is None:
        return await load(engine, project_id, data_dir)
    if build_id is None:
        return await coordinator.get(project_id)
    return await coordinator.current(project_id, build_id)


async def held_for(
    conn: AsyncConnection, project_id: int, build_id: int, data_dir: Path | str | None = None
) -> Held | None:
    coordinator = FileCoordinator.api
    if coordinator is not None and coordinator.engine is not None:
        return await coordinator.held(project_id, build_id)
    return await load(conn.engine, project_id, data_dir)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _after(start: str | None, end: str | None) -> float | None:
    if start is None or end is None:
        return None
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds(), 3)
