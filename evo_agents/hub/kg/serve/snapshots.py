"""The api's in-RAM graphs (plan kg-centralized-on-hub, criterion a4): per project, the snapshot
(``evo_agents.kg.snapshot.core.Snapshot``) of the main branch as the hub's tables keep it (``GraphStore.read``).

A project's snapshot is loaded on its first read and kept; a tool call waits FIRST_WAIT for that first load and is then
told the graph is loading (``ready``), as a large graph takes minutes and an agent's MCP call gives up after 120 s. Once
the api opens, it loads the snapshots of the projects the process before it held (HELD_FILE in ``cache_dir``), else of
the project searched most in the last WARM_DAYS (``warm``, WARM_PROJECTS), so the first call after a deploy finds them
held; ``/v1/health/ready`` answers 503 until that warm ends or WARM_DEADLINE passes (``evo_agents.hub.server.readiness``). A build that writes the tables notifies ``kg_graph``
(``GraphStore.notify``); the coordinator, subscribed on the process's listener (``evo_agents.hub.server.listen``),
then builds the project's new snapshot in a background task (from the rows the notice names changed, applied to
the snapshot held, ``kg_graph_delta``, when it can; from every row otherwise) and swaps it in with one assignment: a reader holds the
snapshot it was given until it is done. A tool call is answered from the snapshot held while the next one loads
(``ready``, plan kg-search-fast-under-load criterion a4); another reader that found a build newer than the snapshot held
waits up to FRESH_WAIT for that load, so a graph read right after a build answers from it, and is given the older one
after. A load gives the GIL up as it goes (``evo_agents.kg.pacing``), an apply of a build's changes as a read of every
row does, and makes the masks of the readers of the snapshot it replaces before the swap (``warmed_like``). A notice
that comes while a read of every row runs is queued behind it and applied after it. After the listener (re)connects,
every project held is read again, since a notification sent while nobody listened is lost. A snapshot is the whole
graph: each reader sees it through its own clearance and audience (``evo_agents.kg.snapshot.search.SnapshotSearch``).

Given a directory (``cache_dir``, EVO_HUB_KG_SNAPSHOT_DIR), the coordinator keeps each snapshot it holds in a file
there too (``evo_agents.hub.kg.serve.cache``): its first load of a project after a start reads that file instead of
every row, and serves it at once even when a build wrote since, while a load catches up (``BEHIND``)."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import dataclasses
import json
import logging
import os
import secrets
import time
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import db
from evo_agents.hub.kg.serve import cache as kg_cache
from evo_agents.hub.kg.serve.collector import ONLY_YOUNG as ONLY_YOUNG
from evo_agents.hub.kg.serve.collector import SETTLE as SETTLE
from evo_agents.hub.kg.serve.collector import settle, uncollected
from evo_agents.hub.kg.store import branch_scope as kg_branch_scope
from evo_agents.hub.kg.store import branches as kg_branches
from evo_agents.hub.kg.store import delta as kg_graph_delta
from evo_agents.hub.kg.store.rows import CHANNEL, MAIN, GraphStore, assemble_graph
from evo_agents.hub.tables import core as tables
from evo_agents.kg import pacing as kg_pacing
from evo_agents.kg import settings as kg_settings
from evo_agents.kg.pacing import pacing
from evo_agents.kg.snapshot import masks as snapshot_masks
from evo_agents.kg.snapshot.core import Snapshot, SnapshotView, StoreRows
from evo_agents.kg.snapshot.delta.core import warmed

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Held:
    """A project's snapshot and the build that wrote the rows it was made of."""

    build_id: int | None
    snapshot: Snapshot

    def view(
        self,
        reader: frozenset[str],
        ceiling: tuple[int, int] | None = None,
        tuning: kg_settings.Tuning = kg_settings.DEFAULT,
    ) -> SnapshotView:
        """The snapshot as ``reader`` reads it: a view of its own, so a caller that sets its reader or clearance
        changes no other's, over the one snapshot every view shares."""
        return self.snapshot.view(reader, ceiling, tuning)


async def load(engine: AsyncEngine, project_id: int) -> Held | None:
    """The snapshot of the project's main branch read from the tables now, not kept: for a job that reads the graph
    once (``evo_agents.hub.server.kg.routes.health``); None before its first build kept a graph. The rows are read on a
    connection of their own, in one of the process's ``READS`` slots, and it goes back to the pool before the snapshot
    is made of them: making it takes minutes on a large graph, and a connection held meanwhile, idle in its
    transaction, is one the workers' heartbeats and claims wait for."""
    with uncollected():
        async with timed(project_id) as timing:
            async with read_slot():
                timing.phase("slot")
                async with engine.connect() as conn:
                    fetched = await _rows(conn, project_id)
                if fetched is not None:  # still in the slot, so the raw rows of at most READS loads wait in memory
                    build_id, raw = fetched
                    del fetched
                    rows = await _assembled(raw)
                    kg_pacing.give_aside([raw])  # freed in a thread: on the loop it held every request a second
                    del raw
                    fetched = build_id, rows
                    del rows
            timing.phase("rows")
            if fetched is None:
                return None
            held = await _made(*fetched)
            kg_pacing.give_aside([fetched[1]])
            del fetched
            timing.phase("made")
            return held


async def shared(engine: AsyncEngine, project_id: int, build_id: int | None = None) -> Held | None:
    """The project's snapshot for a request that reads it once: in the api, the one its coordinator keeps
    (``SnapshotCoordinator.api``), loaded once however many requests ask for it at once, or newer than build ``build_id`` once its
    load ends (``SnapshotCoordinator.current``); elsewhere, as in a job's process, one read now (``load``). A
    request that loaded a snapshot of its own made one copy of the graph each: a worker posting a judge's verdict
    again after 30 seconds had the api make four copies of its largest graph at once, gigabytes each, until it was
    restarted."""
    coordinator = SnapshotCoordinator.api
    if coordinator is None or coordinator.engine is None:
        return await load(engine, project_id)
    if build_id is None:
        return await coordinator.get(project_id)
    return await coordinator.current(project_id, build_id)


async def load_on(conn: AsyncConnection, project_id: int) -> Held | None:
    """``load`` on the caller's connection, which it holds while the snapshot is made: a caller that can give its
    connection back first uses ``load``."""
    with uncollected():
        found = await _rows(conn, project_id)
        return None if found is None else await _made(found[0], await _assembled(found[1]))


def tend() -> None:
    """What a load's paced thread calls between two steps: ``settle``, and a look at the api's memory
    (``SnapshotCoordinator.pressed`` of the one serving, ``SnapshotCoordinator.api``)."""
    settle()
    coordinator = SnapshotCoordinator.api
    if coordinator is not None:
        coordinator.pressed()


REQUEST_WINDOW = 1.0  # seconds a connection taken counts as a request in the middle of its transaction


def requests_waiting() -> bool:
    """Whether requests of the api are in the middle of their transactions, the load's own connection aside: each step
    of one is a turn of the loop that needs the GIL a paced thread holds (``evo_agents.kg.pacing``). The heartbeat
    pool's requests count too: a worker's heartbeat or claim in its transaction waits for the loop as any other."""
    return any(pool.serving(REQUEST_WINDOW, but="task:kg-snapshot") for pool in db.live)


PRESSURE = 0.75  # share of the api's memory limit past which it drops the snapshots it holds (``SnapshotCoordinator``)
PRESS_EVERY = 1.0  # seconds between two looks at the api's memory while a load runs


def memory_limit() -> int | None:
    """The memory limit of the process's cgroup in bytes (v2, else v1); None without one."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            text = Path(path).read_text().strip()
        except OSError:
            continue
        return int(text) if text.isdigit() and int(text) < 2**60 else None  # "max", or v1's way to say none
    return None


def resident() -> int:
    """The process's resident memory in bytes; 0 where /proc does not tell it."""
    try:
        return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


STALL = 0.1  # seconds the loop's watch sleeps between two looks at the clock


class Timing:
    """The seconds each phase of a load took and, meanwhile, the longest time the event loop ran nothing else: what a
    heartbeat or a claim arriving then waited before its handler started."""

    def __init__(self) -> None:
        self.phases: dict[str, dict[str, float]] = {}
        self._start = self._slept = time.perf_counter()
        self._stall = 0.0

    def phase(self, name: str) -> None:
        """End the phase running now as ``name``; the next one starts. A stall still running, which the watch has not
        woken up from yet, is the phase's too."""
        now = time.perf_counter()
        stall = max(self._stall, now - self._slept - STALL)
        self.phases[name] = {"s": round(now - self._start, 3), "stall_s": round(stall, 3)}
        self._start = self._slept = now
        self._stall = 0.0

    async def watch(self) -> None:
        """Sleep STALL at a time and keep the longest overrun: a loop that ran nothing else for a while wakes late."""
        while True:
            self._slept = time.perf_counter()
            await asyncio.sleep(STALL)
            self._stall = max(self._stall, time.perf_counter() - self._slept - STALL)


@contextlib.asynccontextmanager
async def timed(project_id: int):
    """A ``Timing`` of a load of the project's snapshot, logged as it ends."""
    timing = Timing()
    watch = asyncio.get_running_loop().create_task(timing.watch(), name=f"kg-snapshot-watch-{project_id}")
    try:
        yield timing
    finally:
        watch.cancel()
        log.info("kg snapshot load timed", extra={"project_id": project_id, "phases": timing.phases})


async def _rows(conn: AsyncConnection, project_id: int) -> tuple[int | None, tuple] | None:
    """(the build that wrote the rows of the project's main branch, those rows as ``GraphStore.fetch`` read them, still to
    be put together by ``assemble_graph``, which needs no connection); None before its first build."""
    heads = tables.kg_graph_heads
    build_id = await conn.scalar(
        select(heads.c.build_id).where(heads.c.project_id == project_id, heads.c.branch_id == MAIN)
    )
    with pacing(tend, requests_waiting):
        rows = await GraphStore(conn, project_id).fetch()
    return None if rows is None else (build_id, rows)


async def _assembled(fetched: tuple) -> StoreRows:
    """The rows ``_rows`` fetched, put together in a paced thread, with no connection held: it takes minutes on a large
    graph, and a connection held meanwhile, idle in its transaction, is one the heartbeats and claims wait for."""
    with pacing(tend, requests_waiting):
        return await assemble_graph(fetched)


async def _made(build_id: int | None, rows: StoreRows) -> Held:
    """The snapshot of ``rows``, made in a thread, with no connection held. The thread sleeps 1 ms every 2 ms
    (``evo_agents.kg.pacing.paced``): a large graph's snapshot takes a minute or two to make, and a
    thread that kept the GIL until forced to switch left the event loop one step every 5 ms meanwhile, every pooled
    connection held in a transaction the loop could not finish, and the workers' heartbeats and claims timed out
    waiting for one. The parts the first delta reads are made in the same thread (``snapshot_delta.warmed``), so
    that delta is served as soon as the next."""
    with pacing(tend, requests_waiting):
        snap = await asyncio.to_thread(lambda: warmed(Snapshot.from_stored(*hub_build(rows, build_id))))
        return Held(build_id, snap)


READS = 2  # graph reads a process runs at once, each on a connection of the pool; the next waits for a slot


class ReadSlots:
    """The semaphore of each loop of the process that bounds its graph reads to ``READS``: the rows of a large graph
    take a connection for a minute, so loads of many projects, or of the same project by several jobs, would otherwise
    hold the whole pool. One per loop, as a semaphore belongs to the loop it first waited on."""

    def __init__(self, reads: int | None = None) -> None:
        self.reads = reads  # None: READS as each loop's semaphore is made
        self._of: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()

    def slot(self) -> asyncio.Semaphore:
        """The running loop's semaphore."""
        loop = asyncio.get_running_loop()
        slot = self._of.get(loop)
        if slot is None:
            slot = self._of[loop] = asyncio.Semaphore(READS if self.reads is None else self.reads)
        return slot


READ_SLOTS = ReadSlots()


def read_slot() -> asyncio.Semaphore:
    """The running loop's semaphore of the process's ``READ_SLOTS``."""
    return READ_SLOTS.slot()


def hub_build(rows: StoreRows, build_id: int | None) -> tuple[StoreRows, int]:
    """(``rows`` whose summary names the kg_builds id ``build_id``, that id): a build makes its rows in a fresh store,
    whose own build is 1, so a tool's answer would name build 1 instead of the hub's."""
    if build_id is None:
        return rows, 0
    return dataclasses.replace(rows, summary={**rows.summary, "build_id": build_id}), build_id


def warmed_like(snap: Snapshot, old: Snapshot) -> Snapshot:
    """``snap`` with the masks of the readers ``old`` was read by made now (``snapshot_masks.sight``, and each
    ceiling a reader read within): the first calls after a swap made them, each in its turn, and were twice as slow
    for a minute. Runs in the load's paced thread, before the swap."""
    policies = old.__dict__.get("_policies")
    sights = {} if policies is None else dict(policies.__dict__.get("_sights") or {})
    for reader, sight in sights.items():
        made = snapshot_masks.sight(snap, reader)
        for ceiling in list(sight._within):
            made.within(ceiling)
    return snap


async def held_for(conn: AsyncConnection, project_id: int, build_id: int) -> Held | None:
    """The project's snapshot for a reader that has only its connection: the one the api keeps
    (``SnapshotCoordinator.api``, ``SnapshotCoordinator.held``), None while its first load runs, else one read on ``conn`` (``load_on``), as in a
    process with no api. The reader holds ``conn`` in its transaction, so it never waits for a load."""
    coordinator = SnapshotCoordinator.api
    if coordinator is not None and coordinator.engine is not None:
        return await coordinator.held(project_id, build_id)
    return await load_on(conn, project_id)


# why a load reads every row of a project's graph instead of applying a build's changes to the snapshot held (logged as
# "kg snapshot read whole" with ``reason``); a notice's own reason (``kg_graph_rows.reload_reason``) is logged as it
# names it, after "notice: "
FIRST = "first read"  # no snapshot of the project held yet (or one dropped past HELD_PROJECTS)
DROPPED = "dropped for memory"  # the snapshot held was dropped for memory (``_ease``)
RECONNECTED = "listener reconnected"  # notices sent while nobody listened are lost, and the head moved meanwhile
CAUGHT_UP = "newer build, no notice"  # a reader found a newer build and no notice of it came within NOTICE_WAIT
NO_NOTE = "notice names no changes"  # a notice with no change note and no reason (a writer older than this one)
UNREADABLE = "notice unreadable"  # a change note ``kg_graph_delta.note_of`` cannot read
OTHER_BASE = "held is not the build's base"  # the build changed rows of another snapshot than the one held
OVERTAKEN = "later build wrote meanwhile"  # the head is no longer the build the notice names
NOT_APPLIED = "changes did not apply"  # ``Snapshot.apply_changes`` raised
BEHIND = "file behind the head"  # the file read at start was of an older build than the head (``cache_dir``)
NOTICE_WAIT = 2.0  # seconds a reader that found a newer build waits for its notice before reading every row
HELD_PROJECTS = 16  # projects whose snapshot the api keeps in memory, the most recently read; another is loaded again
HELD_BRANCHES = 8  # draft branches whose snapshot the api keeps, the most recently read
FRESH_WAIT = 5.0  # seconds a read that found a newer build waits for its snapshot before the older one answers
FIRST_WAIT = 20.0  # seconds a tool call waits for the first load of a project's snapshot before it is told to retry
# seconds after the api opens before it warms: none, as /v1/health/ready keeps traffic away until the warm ends
WARM_DELAY = 0.0
WARM_DEADLINE = (
    240.0  # seconds past which /v1/health/ready answers 200 with the warm unfinished, logging what is not held
)
HELD_FILE = "held.json"  # in ``cache_dir``: the projects held, read least recently first, which the next start warms
# how many: one. A large graph is gigabytes of the api's memory, and with two (evo-lms held, evo-agents loading) the api
# died at its 7 GB limit on 2026-11-19 19:17, then warmed both again after its restart
WARM_PROJECTS = 1
WARM_MEMORY = 0.3  # share of the api's memory limit past which it warms nothing more
WARM_DAYS = 7  # the searches counted (kg_query_labels)
KEPT_LOADS = 8  # loads and notices per project the coordinator keeps for ``report``, the newest


def _over() -> bool:
    """Whether the api's resident memory is past PRESSURE of its limit; never without a limit."""
    limit = memory_limit()
    return limit is not None and resident() > limit * PRESSURE


async def _branch_key(conn: AsyncConnection, project_id: int, name: str) -> tuple:
    """What a draft branch's snapshot is made of: the branch, its status and operations, and main's rows now. Raises
    kg_branches.BranchError 404 for a branch the project lacks."""
    branch = await kg_branches.BranchStore(conn, project_id).get(name)
    heads = tables.kg_graph_heads
    head = (
        await conn.execute(
            select(heads.c.content_hash, heads.c.build_id).where(
                heads.c.project_id == project_id, heads.c.branch_id == MAIN
            )
        )
    ).one_or_none()
    content_hash, build_id = (None, None) if head is None else tuple(head)
    return branch.id, branch.status, branch.ops, content_hash, build_id


class SnapshotCoordinator:
    """The snapshots the api holds of its projects' graphs, made by its lifespan (``app.state.kg_snapshots``), which
    hands it to the routes and services that read a graph. ``api`` is the one serving, set by ``serve`` as the api
    opens: what a reader that has only a connection or an engine (``held_for``, ``shared``) or a load's paced thread
    (``tend``) reads it through."""

    api: ClassVar[SnapshotCoordinator | None] = None

    def __init__(
        self,
        engine: AsyncEngine | None = None,
        listener=None,
        cache_dir: Path | None = None,
        warm_bytes: int | None = None,
    ):
        self.engine = engine  # the api's, set once it opened
        self._listener = listener
        self.cache_dir = cache_dir  # where each snapshot held is kept as a file (``kg_cache``); None: nowhere
        # resident bytes past which ``warm`` loads nothing more (EVO_HUB_KG_WARM_BYTES): a deploy that starts this api
        # beside the old one on a host short of the memory of two sets it; None: WARM_MEMORY alone
        self.warm_bytes = warm_bytes
        self._tried: set[int] = set()  # projects whose file this process read, or found none or stale
        self._writing: dict[int, asyncio.Task] = {}  # project: the write of its file under way
        self._files: dict[int, dict] = {}  # project: the last write of its file (``report``)
        self._held: dict[int, Held] = {}
        self._loading: dict[int, asyncio.Task] = {}
        self._began: dict[int, float] = {}  # project: when its load in ``_loading`` began, on the loop's clock
        self._took: dict[int, float] = {}  # project: how many seconds its last finished load took
        self._tasks: set[asyncio.Task] = set()
        self._branches: dict[tuple[int, str], tuple[tuple, Held]] = {}  # (project, branch): (its key, snapshot)
        self._asked: dict[int, int] = {}  # project: the newest build ``current`` loaded again for
        self._dropped: list[weakref.ref[Snapshot]] = []  # the snapshots replaced or dropped, until they are freed
        self._loop: asyncio.AbstractEventLoop | None = None  # the api's, set by the first load
        self._looked = 0.0  # when ``pressed`` last looked at the memory
        self._evicted: set[int] = set()  # projects whose snapshot ``_ease`` dropped, until one is held again
        self._awaiting: dict[int, asyncio.Future] = {}  # project: the notice a load that caught up waits for
        self._parts: dict[int, tuple[object, list[str | None]]] = {}  # project: (build, the parts of its note so far)
        # project: its last KEPT_LOADS loads and notices, the newest last (``report``)
        self._loads: dict[int, collections.deque[dict]] = {}
        self._notices: dict[int, collections.deque[dict]] = {}
        self._served: dict[int, int | None] = {}  # project: the build of the snapshot a reader was given last
        self.warming: list[int] = []  # the projects ``warm`` loads, in its order, once it has read them
        if listener is not None:
            listener.on(CHANNEL, self.notified)

    async def get(self, project_id: int) -> Held | None:
        """The project's snapshot, loaded on first use; None before its first build kept a graph."""
        if self._listener is not None:
            self._listener.start()  # the first claim, stream or graph read starts it
        held = self._held.pop(project_id, None)
        if held is not None:
            self._held[project_id] = held  # the most recently read last: ``_keep`` drops the first ones
            return self._given(project_id, held)
        return self._given(project_id, await self._load(project_id))

    async def view(
        self, project_id: int, reader: frozenset[str], ceiling: tuple[int, int] | None = None
    ) -> SnapshotView | None:
        """The project's snapshot as ``reader`` reads it (``Held.view``); None before its first build kept a graph."""
        held = await self.get(project_id)
        return None if held is None else held.view(reader, ceiling)

    async def current(self, project_id: int, build_id: int, wait: float | None = None) -> Held | None:
        """The project's snapshot, None before its first build kept a graph. One older than build ``build_id``, the
        newest the caller found, starts a load, once per build, unless one runs (a caller that missed the
        notification, or reads without a listener, catches up), and the caller waits up to ``wait`` seconds
        (FRESH_WAIT) for the load running, counted from when that load began: a read right after a build answers from
        it, as its writer expects, and one coming after the load ran that long waits no more. Past that, or when the
        load fails, the older snapshot answers; the load goes on."""
        held = await self.get(project_id)
        if held is None or held.build_id == build_id:
            return held
        if self._asked.get(project_id) != build_id:
            self._asked[project_id] = build_id
            task = self._load(project_id, why=CAUGHT_UP)
            self._tasks.add(task)
            task.add_done_callback(self._done)
        task = self._loading.get(project_id)
        wait = FRESH_WAIT if wait is None else wait
        if task is not None:
            wait -= asyncio.get_running_loop().time() - self._began.get(project_id, 0.0)
        if task is None or wait <= 0:
            return held
        with contextlib.suppress(Exception):  # a slow load times out, a failed one is logged by ``_done``
            await asyncio.wait_for(asyncio.shield(task), wait)
        return self._given(project_id, self._held.get(project_id, held))

    async def ready(self, project_id: int, build_id: int, wait: float | None = None) -> Held | None:
        """``current`` for a tool call: a project with no snapshot in memory waits up to ``wait`` seconds (FIRST_WAIT)
        for its first load and then answers None while the load goes on (``loading``, ``unready``), instead of holding
        the call for the minutes a large graph takes, past the 120 s an agent's MCP call waits. A call never waits for
        a newer build's load (``current`` with no wait): it is answered from the snapshot held meanwhile."""
        if project_id in self._held:
            return await self.current(project_id, build_id, wait=0)
        if self._listener is not None:
            self._listener.start()
        task = self._load(project_id)
        if task not in self._tasks:
            self._tasks.add(task)
            task.add_done_callback(self._done)
        with contextlib.suppress(Exception):  # past ``wait`` the load goes on; a failed one is logged by ``_done``
            await asyncio.wait_for(asyncio.shield(task), FIRST_WAIT if wait is None else wait)
        return await self.current(project_id, build_id, wait=0) if project_id in self._held else None

    def held_build(self, project_id: int) -> int | None:
        """The build of the project's snapshot in memory, None when none is held."""
        held = self._held.get(project_id)
        return None if held is None else held.build_id

    def loading(self, project_id: int) -> float | None:
        """Seconds the load of the project's snapshot has run, None when none runs."""
        if self._loop is None or project_id not in self._began:
            return None
        return self._loop.time() - self._began[project_id]

    def unready(self, project_id: int) -> str:
        """What a tool call is told while the project's first snapshot loads (``ready`` answered None)."""
        ran = self.loading(project_id) or 0.0
        took = self._took.get(project_id)
        left = (
            f"about {max(10, round(took - ran))} s more, as the last load took {round(took)} s"
            if took
            else ("a large graph takes about 3 minutes")
        )
        return (
            f"the hub is loading this project's graph into memory (for {round(ran)} s so far; {left}): "
            "call this tool again then; the hub's other tools answer meanwhile"
        )

    def warm(self, delay: float | None = None) -> asyncio.Task:
        """Load, one at a time, the snapshots of the projects the process before this one held (HELD_FILE, the read
        last first, at most HELD_PROJECTS), else of the WARM_PROJECTS projects searched most in the last WARM_DAYS,
        once ``delay`` (WARM_DELAY) passed: the api opens after each deploy with none held, and the first tool call would
        otherwise wait for a load of minutes. Each load reads the project's file in ``cache_dir`` first. Loads nothing
        more past WARM_MEMORY of the api's memory limit, nor past ``warm_bytes`` of resident memory; a load that fails is
        logged and the next one runs; cancelled by ``close``. ``evo_agents.hub.server.readiness`` waits on the task."""
        task = asyncio.get_running_loop().create_task(
            self._warm(WARM_DELAY if delay is None else delay), name="kg-warm"
        )
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    async def _warm(self, delay: float) -> None:
        await asyncio.sleep(delay)
        assert self.engine is not None
        before = self._held_before()
        async with self.engine.connect() as conn:
            self.warming = await (self._still_held(conn, before) if before else self._searched(conn))
        limit = memory_limit()
        for project_id in self.warming:
            if (
                _over()
                or (limit is not None and resident() > limit * WARM_MEMORY)
                or (self.warm_bytes is not None and resident() > self.warm_bytes)
            ):
                log.warning(
                    "kg warm stopped for memory", extra={"unwarmed": self.unwarmed(), "warm_bytes": self.warm_bytes}
                )
                break
            if project_id in self._held:
                continue
            try:
                await self.get(project_id)
            except Exception:  # one project's load failing leaves the others to warm
                log.warning("kg warm: a load failed", extra={"project_id": project_id}, exc_info=True)
        log.info(
            "kg snapshots warmed",
            extra={"projects": self.warming, "held": list(self._held), "from": "held" if before else "searched"},
        )

    def unwarmed(self) -> list[int]:
        """The projects ``warm`` loads that are not held yet."""
        return [project_id for project_id in self.warming if project_id not in self._held]

    async def _searched(self, conn: AsyncConnection) -> list[int]:
        """The WARM_PROJECTS projects with a graph searched most in the last WARM_DAYS (kg_query_labels)."""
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
            .limit(WARM_PROJECTS)
        )
        return list(found.all())

    @staticmethod
    async def _still_held(conn: AsyncConnection, before: list[int]) -> list[int]:
        """Of ``before`` (read least recently first), the HELD_PROJECTS read last that still have a graph, the read
        last first."""
        heads = tables.kg_graph_heads
        graphs = set(
            (
                await conn.scalars(
                    select(heads.c.project_id).where(heads.c.project_id.in_(before), heads.c.branch_id == MAIN)
                )
            ).all()
        )
        return [project_id for project_id in reversed(before) if project_id in graphs][:HELD_PROJECTS]

    def _held_before(self) -> list[int]:
        """The projects HELD_FILE names, read least recently first: what the process before this one held, or holds
        still while a deploy starts this one beside it; empty without the file or when it cannot be read."""
        if self.cache_dir is None:
            return []
        try:
            found = json.loads((self.cache_dir / HELD_FILE).read_text())
            return list(dict.fromkeys(int(project_id) for project_id in found["projects"]))
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log.warning("kg warm: the file of the projects held was not read", extra={"error": type(exc).__name__})
            return []

    def _record_held(self) -> None:
        """Write the projects held, read least recently first, to HELD_FILE in ``cache_dir``, through a file of its
        own renamed over it: another api beside this one during a deploy writes the same file."""
        if self.cache_dir is None:
            return
        target = self.cache_dir / HELD_FILE
        written = target.with_name(f".{HELD_FILE}.{os.getpid()}.{secrets.token_hex(4)}")
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            written.write_text(json.dumps({"projects": list(self._held), "at": _now()}))
            os.replace(written, target)
        except OSError as exc:  # a cache: the next start warms the projects searched most instead
            log.warning("kg: the file of the projects held was not written", extra={"error": type(exc).__name__})
            with contextlib.suppress(OSError):
                written.unlink()

    async def held(self, project_id: int, build_id: int) -> Held | None:
        """``current`` for a caller that must not wait for a load: None while the project has no snapshot in memory,
        whose load this starts in the background (``kg_graph.reading`` then answers "try again shortly")."""
        if project_id in self._held:
            return await self.current(project_id, build_id, wait=0)
        if self._listener is not None:
            self._listener.start()
        task = self._load(project_id)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return None

    def claimed(self, project_id: int) -> asyncio.Task | None:
        """A worker claimed a run of the project: start its snapshot load in the background (``held``) so the run's
        first kg call finds it held. Nothing when the project is held already, when the api is under memory pressure
        (``_over``) or past WARM_MEMORY of its limit, or without a running loop; None then."""
        if project_id in self._held or self.engine is None:
            return None
        limit = memory_limit()
        if _over() or (limit is not None and resident() > limit * WARM_MEMORY):
            return None
        try:
            task = asyncio.get_running_loop().create_task(self.held(project_id, 0), name=f"kg-claim-{project_id}")
        except RuntimeError:
            return None
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    async def branch(self, project_id: int, name: str) -> Held:
        """The snapshot of draft branch ``name``: main's snapshot with what the branch's operations change of the rows
        within their reach applied (``kg_branches.BranchStore.changes``, ``kg_branch_scope.delta``), made again once it or main
        changed. Reads on connections of its own, given back before the snapshot is made, as ``load`` does: the caller
        holds none meanwhile. Raises kg_branches.BranchError: 404 for a branch the project lacks, 503 while main's
        snapshot of the graph main has now is not in memory (its load is then under way)."""
        assert self.engine is not None
        async with self.engine.connect() as conn:
            key = await _branch_key(conn, project_id, name)
        found = self._branches.pop((project_id, name), None)
        if found is None or found[0] != key:
            main = await self.ready(project_id, key[4] or 0)
            if main is None or main.snapshot.content_hash != key[3]:
                raise kg_branches.BranchError(503, self.unready(project_id))
            async with read_slot(), self.engine.connect() as conn:
                before, rows = await kg_branches.BranchStore(conn, project_id).changes(name)
            if before.content_hash != main.snapshot.content_hash:
                raise kg_branches.BranchError(503, "main's graph changed meanwhile: call this tool again")
            snapshot = main.snapshot
            if rows is not before:
                change = kg_branch_scope.delta(before, rows, main.build_id)
                try:
                    with uncollected():
                        snapshot = await asyncio.to_thread(main.snapshot.apply_changes, change)
                except ValueError as exc:  # snapshot_delta.DeltaError
                    log.warning("kg branch changes not applied", extra={"project_id": project_id, "branch": name})
                    raise kg_branches.BranchError(
                        503, f"the branch's changes did not apply to main's graph: {exc}"
                    ) from exc
            if found is not None and found[1].snapshot is not main.snapshot:
                self._watch(found[1].snapshot)
            found = key, Held(main.build_id, snapshot)
        self._branches[(project_id, name)] = found
        while len(self._branches) > HELD_BRANCHES:
            dropped = self._branches.pop(next(iter(self._branches)))[1].snapshot
            if all(dropped is not held.snapshot for held in self._held.values()):  # a branch with no change is main's
                self._watch(dropped)
        return found[1]

    def _load(self, project_id: int, fresh: bool = False, changes: str | None = None, why: str = FIRST) -> asyncio.Task:
        """The task loading the project's snapshot; ``fresh``: one that reads the tables after this call, queued
        behind a load already running, which may have read them before the build that notified; ``changes``: what
        that build changed (``kg_graph_rows.change_note``), applied to the snapshot held when it is the one the build
        changed (``_patched``); ``why``: what the load reads every row for when it has to (``_build``)."""
        self._loop = asyncio.get_running_loop()
        task = self._loading.get(project_id)
        if task is None or task.done() or fresh:
            build = self._build(project_id, None if task is None or task.done() else task, changes, why)
            task = asyncio.get_running_loop().create_task(build, name=f"kg-snapshot-{project_id}")
            self._loading[project_id] = task
            self._began[project_id] = asyncio.get_running_loop().time()
        return task

    async def _build(
        self, project_id: int, after: asyncio.Task | None = None, changes: str | None = None, why: str = FIRST
    ) -> Held | None:
        """The project's snapshot after the build that notified, if any: the one held with the build's changes
        applied, or the head's build named when its rows are those held (``_patched``); else one of every row,
        logged as "kg snapshot read whole" with the reason. A load for a reader that found a newer build first waits
        up to NOTICE_WAIT for that build's notice (``notified``): the reader sees the head at its commit, as the
        listener does, and a load of every row begun before the notice came read the graph whole for a build of a few
        rows, with a second copy of the graph in memory for minutes."""
        if after is not None:
            await asyncio.gather(after, return_exceptions=True)
        assert self.engine is not None
        began, stats = time.time(), {}
        old = self._held.get(project_id)
        try:
            if why == CAUGHT_UP and changes is None and self._listener is not None and project_id in self._held:
                changes, why = await self._notice(project_id, why)
            held, why, path = await self._patched(project_id, changes, why, stats)
            if held is None and old is None and self._fileable(project_id):
                held, why, path = await self._from_file(project_id, why, stats)
            if held is None:
                old = self._held.get(project_id)
                log.info(
                    "kg snapshot read whole",
                    extra={
                        "project_id": project_id,
                        "reason": why,
                        "held_build_id": None if old is None else old.build_id,
                        "resident_mb": resident() >> 20,
                    },
                )
                start = time.perf_counter()
                held = await load(self.engine, project_id)
                stats["read_s"] = round(time.perf_counter() - start, 3)
        finally:
            if self._loading.get(project_id) is asyncio.current_task():
                del self._loading[project_id]  # a finished load is not kept; a fresh one queued behind it stays
                queued = self._began.pop(project_id, None)  # the loop's clock, not the wall's ``began``
                if queued is not None:
                    self._took[project_id] = asyncio.get_running_loop().time() - queued
        if held is None:
            return None
        if old is not None and held.snapshot is not old.snapshot:
            start = time.perf_counter()
            with pacing(tend, requests_waiting):
                await asyncio.to_thread(warmed_like, held.snapshot, old.snapshot)
            stats["warm_s"] = round(time.perf_counter() - start, 3)
        self._keep(project_id, held)
        await self._record(project_id, held, old, path, why, began, stats)
        if path == "cache" and stats.get("behind"):
            task = self._load(project_id, fresh=True, why=f"{BEHIND}: {stats['behind']}")
            self._tasks.add(task)
            task.add_done_callback(self._done)
        elif path != "cache":
            self._write_later(project_id)
        log.info(
            "kg snapshot loaded",
            extra={
                "project_id": project_id,
                "build_id": held.build_id,
                "path": path,
                "lingering": self.lingering(),
                "resident_mb": resident() >> 20,
            },
        )
        self._ease()
        return held

    def _fileable(self, project_id: int) -> bool:
        """Whether a load of the project reads its file first: once per process, for its first load alone."""
        if self.cache_dir is None or project_id in self._tried or project_id in self._evicted:
            return False
        self._tried.add(project_id)
        return True

    async def _from_file(self, project_id: int, why: str, stats: dict) -> tuple[Held | None, str, str]:
        """(the snapshot of the project's file, named the head's build when its rows are the head's, ``why``,
        "cache"), or (None, ``why`` with why the file was not read, "whole"). A file of an older build is given all
        the same, with what it is behind in ``stats["behind"]``: the load after it catches up."""
        assert self.cache_dir is not None and self.engine is not None
        start = time.perf_counter()
        try:
            with uncollected(), pacing(tend, requests_waiting):
                build_id, snapshot, stale = await asyncio.to_thread(kg_cache.read, self.cache_dir, project_id)
        except Exception as exc:  # the file is a cache: the tables are read instead
            log.warning("kg snapshot file not read", exc_info=True)
            build_id, snapshot, stale = None, None, f"unreadable: {type(exc).__name__}"
        if snapshot is None:
            return None, f"{why}; file: {stale}", "whole"
        stats["read_s"] = round(time.perf_counter() - start, 3)
        heads = tables.kg_graph_heads
        async with self.engine.connect() as conn:
            head = (
                await conn.execute(
                    select(heads.c.build_id, heads.c.content_hash).where(
                        heads.c.project_id == project_id, heads.c.branch_id == MAIN
                    )
                )
            ).one_or_none()
        if head is None:
            return None, f"{why}; file: the project has no graph now", "whole"
        if head.content_hash == snapshot.content_hash:
            build_id = head.build_id
        else:
            stats["behind"] = f"file of build {build_id}, head build {head.build_id}"
        return Held(build_id, snapshot), why, "cache"

    def _write_later(self, project_id: int) -> None:
        """Write the project's snapshot held to its file in the background, once the write under way ends: a
        write is not done twice at once, and what it writes is the snapshot held when it starts."""
        if self.cache_dir is None or project_id in self._writing:
            return
        task = asyncio.get_running_loop().create_task(self._write(project_id), name=f"kg-snapshot-file-{project_id}")
        self._writing[project_id] = task
        self._tasks.add(task)
        task.add_done_callback(self._done)

    async def _write(self, project_id: int) -> None:
        assert self.cache_dir is not None
        try:
            while (held := self._held.get(project_id)) is not None:
                if self._files.get(project_id, {}).get("build_id") == held.build_id:
                    return
                start = time.perf_counter()
                with pacing(tend, requests_waiting):
                    size = await asyncio.to_thread(
                        kg_cache.write, self.cache_dir, project_id, held.build_id, held.snapshot
                    )
                entry = {"build_id": held.build_id, "at": _now(), "s": round(time.perf_counter() - start, 3)}
                self._files[project_id] = {**entry, "bytes": size}
                log.info("kg snapshot file written", extra={"project_id": project_id, **entry, "bytes": size})
                del held
        finally:
            del self._writing[project_id]

    async def _notice(self, project_id: int, why: str) -> tuple[str | None, str]:
        """(the changes of the notice ``notified`` hands this load within NOTICE_WAIT, and the reason it names when
        it names none) or (None, ``why``) when none came."""
        waiting = asyncio.get_running_loop().create_future()
        self._awaiting[project_id] = waiting
        try:
            return await asyncio.wait_for(waiting, NOTICE_WAIT)
        except TimeoutError:
            return None, why
        finally:
            if self._awaiting.get(project_id) is waiting:
                del self._awaiting[project_id]

    async def _patched(
        self, project_id: int, changes: str | None, why: str, stats: dict | None = None
    ) -> tuple[Held | None, str, str]:
        """(the snapshot held with what a build changed applied (``kg_graph_delta``), the rows it touched read, not
        every row; the reason a load is to read every row, ``why`` or a more precise one, when that snapshot is None;
        the path taken: "delta", "unchanged" or "whole"). Without ``changes`` the head may still hold the rows of the
        snapshot held (a listener reconnected, a notice never came, a skipped build named the head): it is then kept,
        named the head's build. None, for a load of every row, with no snapshot held, when the snapshot held is not
        the one the build changed, when a later build wrote meanwhile, or when applying the changes fails. ``stats``
        gets the seconds the rows took to read (``read_s``) and to apply (``apply_s``)."""
        stats = {} if stats is None else stats
        old = self._held.get(project_id)
        if old is None:
            return None, DROPPED if project_id in self._evicted else why, "whole"
        held_hash = getattr(old.snapshot, "content_hash", None)
        if changes:
            note = kg_graph_delta.note_of(changes)
            if note is None:
                return None, UNREADABLE, "whole"
            if held_hash == note.content_hash:  # a read of every row the notice was queued behind holds it already
                changes, note = None, kg_graph_delta.unchanged(held_hash)
            elif held_hash != note.base:
                return None, OTHER_BASE, "whole"
        elif held_hash is None:
            return None, why, "whole"
        else:
            note = kg_graph_delta.unchanged(held_hash)
        assert self.engine is not None
        start = time.perf_counter()
        try:
            async with self.engine.connect() as conn:
                found = await kg_graph_delta.read(conn, project_id, note)
            if found is None:
                return None, OVERTAKEN if changes else why, "whole"
            if not changes and found.build_id == old.build_id:
                return old, why, "unchanged"
            read = time.perf_counter()
            stats["read_s"] = round(read - start, 3)
            with uncollected(), pacing(tend, requests_waiting):  # paced as a read of every row is
                snapshot = await asyncio.to_thread(kg_graph_delta.applied, old.snapshot, found)
            stats["apply_s"] = round(time.perf_counter() - read, 3)
        except Exception as exc:
            log.warning("kg snapshot changes not applied; reading every row", exc_info=True)
            return None, f"{NOT_APPLIED}: {type(exc).__name__}" if changes else why, "whole"
        log.info(
            "kg snapshot changes applied",
            extra={
                "project_id": project_id,
                "build_id": found.build_id,
                "s": round(time.perf_counter() - start, 3),
                "read_s": round(read - start, 3),
                "nodes": len(note.nodes),
                "edges": len(note.edges),
                "text": len(note.text),
                "vectors": len(note.vectors),
            },
        )
        return Held(found.build_id, snapshot), why, "delta" if changes else "unchanged"

    def _keep(self, project_id: int, held: Held) -> None:
        """Hold ``held`` as the project's snapshot, the most recently read, and drop the least recently read ones
        past HELD_PROJECTS: a notification for a dropped project is ignored, and its next read loads it again."""
        old = self._held.pop(project_id, None)
        self._held[project_id] = held  # one assignment: a reader sees the old snapshot or the new one
        self._evicted.discard(project_id)
        if old is not None and old.snapshot is not held.snapshot:
            self._watch(old.snapshot)
        while len(self._held) > HELD_PROJECTS:
            dropped = next(iter(self._held))
            self._watch(self._held.pop(dropped).snapshot)
            self._asked.pop(dropped, None)
        self._record_held()

    def pressed(self) -> None:
        """From a load's paced thread (``tend``), once a PRESS_EVERY at most: past PRESSURE of the api's memory limit,
        drop a snapshot on the loop (``_ease``)."""
        now = time.monotonic()
        if self._loop is None or now - self._looked < PRESS_EVERY:
            return
        self._looked = now
        if _over():
            self._loop.call_soon_threadsafe(self._ease)

    def _ease(self) -> None:
        """Past PRESSURE of the api's memory limit, drop one snapshot: a draft branch's, then the projects read least
        recently, and only then the old snapshot of a project whose load runs, whose readers then wait for the new
        one. A large graph is gigabytes and the api makes the new one beside the old: with two of
        them, or one loaded again, the api was over its limit and the kernel killed it, every graph lost. One at a
        time, the next only once the one before is freed (``lingering``, ``kg_pacing.freeing``), so what it frees is
        counted before more is dropped. The project read last keeps its snapshot unless it loads: dropped, the one just
        loaded would be loaded again at its next read."""
        if not _over() or self.lingering() or kg_pacing.freeing():
            return
        loading = [p for p in self._held if p in self._loading]
        resting = [p for p in self._held if p not in self._loading]
        if self._branches:
            key = next(iter(self._branches))
            self._watch(self._branches.pop(key)[1].snapshot)
            dropped = {"project_id": key[0], "branch": key[1]}
        elif resting[:-1] or loading:
            project_id = (resting[:-1] or loading)[0]
            self._watch(self._held.pop(project_id).snapshot)
            self._asked.pop(project_id, None)
            self._evicted.add(project_id)
            dropped = {"project_id": project_id, "loading": project_id in self._loading}
            self._record_held()
        else:
            return
        limit = memory_limit() or 0
        log.warning(
            "kg snapshot dropped for memory",
            extra={**dropped, "resident_mb": resident() >> 20, "limit_mb": limit >> 20},
        )

    def _watch(self, dropped: Snapshot) -> None:
        if isinstance(dropped, Snapshot):
            self._dropped.append(weakref.ref(dropped))

    def lingering(self) -> int:
        """The snapshots this coordinator replaced or dropped that are still in memory: a reader holds one until it is
        done, so a few for a while; more after each build means something holds them for good, and the api grows by a
        whole graph each time (``evo_agents.kg.snapshot.core.SnapshotView.ranker``). Logged with each load."""
        self._dropped = [ref for ref in self._dropped if ref() is not None]
        return len(self._dropped)

    def notified(self, payload: str | None) -> None:
        """A listener's handler: rebuild the snapshot a notification names, or each held one after a reconnection.
        The parts of a long change note (``GraphStore.notify``) are kept until the last one came; a load waiting for
        the notice (``_notice``) is handed it instead of one queued behind it."""
        changes, why = None, RECONNECTED
        if payload is None:
            projects = list(self._held)
            self._parts.clear()
        else:
            try:
                note = json.loads(payload)
            except ValueError:
                return
            if not isinstance(note, dict) or note.get("branch_id", MAIN) != MAIN:
                return
            project_id = note.get("project_id")
            queued = project_id not in self._held and project_id in self._loading  # a read of every row runs
            if project_id not in self._held and not queued:
                if isinstance(project_id, int) and project_id in self._loads:
                    self._noticed(project_id, note, "not held: the next read loads it")
                return  # a project nobody read yet is loaded on its first read
            projects = [project_id]
            changes = note.get("changes")
            why = f"notice: {note['reload']}" if note.get("reload") else NO_NOTE
            if "parts" in note:
                changes = self._joined(project_id, note)
                if changes is None:
                    return  # more parts to come
            waiting = self._awaiting.pop(project_id, None)
            if waiting is not None and not waiting.done():
                self._noticed(project_id, note, "handed to the load waiting for it", changes)
                waiting.set_result((changes, why))
                return
            self._noticed(project_id, note, "queued behind the read under way" if queued else "load started", changes)
        for project_id in projects:
            task = self._load(project_id, fresh=True, changes=changes, why=why)
            self._tasks.add(task)
            task.add_done_callback(self._done)

    def _joined(self, project_id: int, note: dict) -> str | None:
        """The change note whose part ``note`` is, once each part of it came; None before. A part of a later build
        drops those of the one before, which a full read then stands for."""
        try:
            part, parts = int(note["part"]), int(note["parts"])
        except (KeyError, TypeError, ValueError):
            return None
        build, got = self._parts.get(project_id, (None, []))
        if build != note.get("build_id") or len(got) != parts:
            got = [None] * parts
            self._parts[project_id] = note.get("build_id"), got
        if not 0 <= part < parts or not isinstance(note.get("changes"), str):
            return None
        got[part] = note["changes"]
        if any(p is None for p in got):
            return None
        del self._parts[project_id]
        return "".join(p for p in got if p is not None)

    def _noticed(self, project_id: int, note: dict, outcome: str, changes: str | None = None) -> None:
        """Keep what a notice of the project said and what became of it, for ``report``."""
        self._notices.setdefault(project_id, collections.deque(maxlen=KEPT_LOADS)).append(
            {
                "build_id": note.get("build_id"),
                "at": _now(),
                "parts": note.get("parts", 1) if changes else 0,
                "note_bytes": len(changes or ""),
                "reload": note.get("reload"),
                "outcome": outcome,
            }
        )

    def _given(self, project_id: int, held: Held | None) -> Held | None:
        """``held``, given to a reader: the first reader of a build's snapshot is when it was first served."""
        if held is not None and self._served.get(project_id) != held.build_id:
            self._served[project_id] = held.build_id
            for entry in reversed(self._loads.get(project_id, ())):
                if entry["build_id"] == held.build_id:
                    if entry.get("first_served_at") is None:
                        entry["first_served_at"] = _now()
                        entry["first_served_after_s"] = _after(entry.get("finished_at"), entry["first_served_at"])
                    break
        return held

    async def _record(
        self, project_id: int, held: Held, old: Held | None, path: str, why: str, began: float, stats: dict
    ) -> None:
        """Keep a load of the project for ``report``: its build, the path it took and why, how long its reads took,
        when it was held against when its build finished, and the api's memory then. Kept before the build's finish
        is read, as a reader may be given the snapshot meanwhile (``_given``)."""
        limit = memory_limit()
        entry = {
            "build_id": held.build_id,
            "held_build_id": None if old is None else old.build_id,
            "path": path,
            "reason": None if path == "delta" else why,
            "began_at": datetime.fromtimestamp(began, UTC).isoformat(),
            "held_at": _now(),
            "s": round(time.time() - began, 3),
            "read_s": stats.get("read_s"),
            "apply_s": stats.get("apply_s"),
            "warm_s": stats.get("warm_s"),
            "finished_at": None,
            "held_after_s": None,
            "first_served_at": None,
            "first_served_after_s": None,
            "resident_mb": resident() >> 20,
            "limit_mb": None if limit is None else limit >> 20,
        }
        self._loads.setdefault(project_id, collections.deque(maxlen=KEPT_LOADS)).append(entry)
        if held.build_id is None or self.engine is None:
            return
        finished = None
        with contextlib.suppress(Exception):  # the record is for a person to read; it never fails the load
            async with self.engine.connect() as conn:
                finished = await conn.scalar(
                    select(tables.kg_builds.c.finished_at).where(tables.kg_builds.c.id == held.build_id)
                )
        if isinstance(finished, datetime):
            entry["finished_at"] = finished.astimezone(UTC).isoformat()
            entry["held_after_s"] = _after(entry["finished_at"], entry["held_at"])
            entry["first_served_after_s"] = _after(entry["finished_at"], entry["first_served_at"])

    def report(self, project_id: int) -> dict:
        """What this coordinator did of the project's snapshot lately, for a reader of the project: the build held,
        how long a load has run, its last KEPT_LOADS loads (path "delta", "unchanged" or "whole", the reason of a
        whole read, read and apply seconds, when the snapshot was held and first served against when its build
        finished) and notices (their build, size, the reason a writer named, and what became of them), the newest
        first, and the api's memory against its limit and PRESSURE. Safe to call from a thread."""
        held = self._held.get(project_id)
        limit = memory_limit()
        return {
            "held_build_id": None if held is None else held.build_id,
            "loading_s": None if (ran := self.loading(project_id)) is None else round(ran, 1),
            "resident_mb": resident() >> 20,
            "limit_mb": None if limit is None else limit >> 20,
            "pressure_mb": None if limit is None else int(limit * PRESSURE) >> 20,
            "loads": [dict(entry) for entry in reversed(tuple(self._loads.get(project_id, ())))],
            "file": dict(self._files.get(project_id) or {}) or None,
            "notices": [dict(entry) for entry in reversed(tuple(self._notices.get(project_id, ())))],
        }

    def project_of(self, build_id: int | None) -> int | None:
        """The project whose snapshot held was made of build ``build_id``; None when none is."""
        for project_id, held in list(self._held.items()):
            if held.build_id == build_id:
                return project_id
        return None

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("kg snapshot rebuild failed", exc_info=task.exception())

    def serve(self, engine: AsyncEngine) -> None:
        """Serve the api's reads on ``engine``, as ``SnapshotCoordinator.api``, until ``close``."""
        self.engine = engine
        SnapshotCoordinator.api = self

    async def close(self) -> None:
        if SnapshotCoordinator.api is self:
            SnapshotCoordinator.api = None
        for task in [*self._tasks, *self._loading.values()]:
            task.cancel()
        await asyncio.gather(*self._tasks, *self._loading.values(), return_exceptions=True)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _after(start: str | None, end: str | None) -> float | None:
    """Seconds from ``start`` to ``end``, both ISO times; None without either."""
    if start is None or end is None:
        return None
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds(), 3)
