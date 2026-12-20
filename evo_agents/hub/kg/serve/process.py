"""The api's side of the process that answers its kg_* reads off the api's GIL (``evo_agents.hub.kg.serve.answering``):
``KgProcess`` starts it, opens in it each file the api holds, and answers a read in the api whenever it cannot."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import os
import pickle
import socket
import sys
import time
import weakref
from dataclasses import replace

from evo_agents.hub.kg.serve import pool as kg_pool
from evo_agents.hub.kg.serve.answering import (
    ASK,
    CALL,
    DONE,
    DROP,
    FRAME,
    HEAP,
    OPEN,
    READY,
    TOLD,
    Asked,
    Opening,
    frame,
)
from evo_agents.hub.kg.serve.coordinator import anonymous, mapped_bytes, resident
from evo_agents.hub.kg.serve.graph import Handles, ReadScope
from evo_agents.kg import call_timing
from evo_agents.kg import settings as kg_settings
from evo_agents.kg.buildfile.view import BuildFile

log = logging.getLogger(__name__)

IN_API = frozenset({"kg_status", "kg_more"})  # kg_status reports the api's own files, kg_more pages a handle it keeps
CHILD = "import sys; from evo_agents.hub.kg.serve.answering import main; main(int(sys.argv[1]), int(sys.argv[2]))"
START_SECONDS = 60.0
OPEN_SECONDS = 300.0
CALL_SECONDS = 120.0
HEAP_SECONDS = 30.0
STOP_SECONDS = 5.0
FIRST_BACKOFF_SECONDS = 1.0
LAST_BACKOFF_SECONDS = 60.0
OPEN_RETRY_SECONDS = 60.0


class ProcessGone(Exception):
    pass


class ProcessFailed(Exception):
    pass


class KgProcess:
    def __init__(self, workers: int = kg_pool.WORKERS):
        self.workers = workers
        self.pid: int | None = None
        self.answered = self.in_api = self.starts = 0
        self._ready = False
        self._closing = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._child: asyncio.subprocess.Process | None = None
        self._transport: asyncio.Transport | None = None
        self._starting: asyncio.Task | None = None
        self._up: asyncio.Future | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._numbers = itertools.count(1)
        self._refs: weakref.WeakKeyDictionary[BuildFile, int] = weakref.WeakKeyDictionary()
        self._files: dict[int, weakref.ref[BuildFile]] = {}
        self._opened: dict[int, asyncio.Task] = {}
        self._failed: dict[int, float] = {}
        self._tasks: set[asyncio.Task] = set()
        self._backoff = FIRST_BACKOFF_SECONDS
        self._not_before = 0.0

    @property
    def ready(self) -> bool:
        return self._ready

    async def answer(
        self,
        scope: ReadScope,
        handles: Handles,
        owner: tuple,
        tool: str,
        arguments: dict,
        explore: bool = False,
        tuning: kg_settings.Tuning | None = None,
        whole: bool = False,
        named: dict[str, frozenset[str]] | None = None,
    ) -> dict | None:
        if tool in IN_API or scope.snapshot is None or self._closing:
            return None
        view, graph = scope.snapshot
        built = getattr(view, "file", None)
        if not isinstance(built, BuildFile):
            return None
        opening = self._opening(built)
        if opening is None or not opening.done() or opening.cancelled() or opening.exception() is not None:
            self.in_api += 1
            return None
        ref = self._ref(built)
        lent = handles.lend(owner, tool, arguments)
        asked = Asked(
            ref,
            replace(scope, snapshot=None),
            graph,
            view.reader,
            view.ceiling,
            view.tuning,
            tool,
            arguments,
            explore,
            tuning,
            whole,
            named,
            lent,
        )
        sent = time.perf_counter()
        try:
            (result, lent, phases), received = await self._request(CALL, asked, CALL_SECONDS)
        except (ProcessGone, ProcessFailed, TimeoutError) as exc:
            if isinstance(exc, TimeoutError):
                self._kill()
            log.warning("kg read answered in the api", extra={"tool": tool, "why": f"{type(exc).__name__}: {exc}"})
            self.in_api += 1
            return None
        resumed = time.perf_counter()
        self._backoff = FIRST_BACKOFF_SECONDS
        handles.take_back(owner, tool, arguments, lent)
        timed = call_timing.current()
        if timed is not None:
            for name, seconds in phases.items():
                timed.add(name, seconds)
            timed.add("ipc", received - sent - phases.get("queue", 0.0) - phases.get("thread", 0.0))
            timed.add("resume", resumed - received)
        self.answered += 1
        return result

    async def opened(self, built: BuildFile, wait: bool = True) -> None:
        opening = None if self._closing else self._opening(built)
        if opening is not None and wait:
            await asyncio.wait({opening}, timeout=OPEN_SECONDS)

    def report(self, built: BuildFile | None) -> dict:
        found: dict = {
            "pid": self.pid,
            "ready": self._ready,
            "answered": self.answered,
            "in_api": self.in_api,
            "starts": self.starts,
        }
        if self.pid is None or not self._ready:
            return found
        anon, rss = anonymous(self.pid), resident(self.pid)
        mapped = None if built is None else mapped_bytes(os.path.realpath(built.core.path), self.pid)
        heap = None if built is None else self._heap(built)
        return {
            **found,
            "anon_mb": None if anon is None else anon >> 20,
            "resident_mb": rss >> 20,
            "mapped_mb": None if mapped is None else mapped >> 20,
            "heap_mb": None if heap is None else heap >> 20,
            "graph_mb": None if mapped is None or heap is None else (mapped + heap) >> 20,
        }

    def _heap(self, built: BuildFile) -> int | None:
        ref, loop = self._refs.get(built), self._loop
        if ref is None or ref not in self._opened or loop is None:
            return None
        with contextlib.suppress(RuntimeError):
            if asyncio.get_running_loop() is loop:
                return None
        asked = asyncio.run_coroutine_threadsafe(self._request(HEAP, ref, HEAP_SECONDS), loop)
        try:
            return asked.result(HEAP_SECONDS)[0]
        except Exception:
            return None

    def _opening(self, built: BuildFile) -> asyncio.Task | None:
        if self._ready:
            return self._open(built, self._ref(built))
        self._ref(built)
        self._start()
        return None

    def _ref(self, built: BuildFile) -> int:
        ref = self._refs.get(built)
        if ref is None:
            ref = self._refs[built] = next(self._numbers)
            self._files[ref] = weakref.ref(built)
            weakref.finalize(built, self._let_go, ref).atexit = False
        return ref

    def _let_go(self, ref: int) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._dropped, ref)

    def _dropped(self, ref: int) -> None:
        self._files.pop(ref, None)
        self._failed.pop(ref, None)
        opening = self._opened.pop(ref, None)
        if opening is None or not self._ready:
            return
        if opening.done():
            self._later(self._send((DROP, ref, None)))
        else:
            opening.add_done_callback(lambda _: self._ready and self._later(self._send((DROP, ref, None))))

    def _open(self, built: BuildFile, ref: int) -> asyncio.Task | None:
        opening = self._opened.get(ref)
        if opening is not None:
            return opening
        loop = asyncio.get_running_loop()
        failed = self._failed.get(ref)
        if failed is not None and loop.time() - failed < OPEN_RETRY_SECONDS:
            return None
        same = next((r for r, f in self._files.items() if r in self._opened and _core(f) is built.core), None)
        found = Opening(
            ref,
            os.path.realpath(built.core.path),
            built.content_hash,
            built.build,
            dict(built.summary),
            dict(built.units),
            same,
        )
        opening = self._opened[ref] = loop.create_task(self._request(OPEN, found, OPEN_SECONDS), name="kg-process-open")
        opening.add_done_callback(lambda task: self._open_done(ref, task))
        return opening

    def _open_done(self, ref: int, task: asyncio.Task) -> None:
        if task.cancelled() or task.exception() is None:
            return
        if self._opened.get(ref) is task:
            del self._opened[ref]
        if self._loop is not None:
            self._failed[ref] = self._loop.time()
        log.warning("kg file not opened in the kg process", extra={"ref": ref, "error": str(task.exception())})

    def _start(self) -> None:
        if self._closing or self._starting is not None or self._ready:
            return
        loop = self._loop = asyncio.get_running_loop()
        if loop.time() >= self._not_before:
            self._starting = loop.create_task(self._spawn(), name="kg-process-start")

    async def _spawn(self) -> None:
        loop = asyncio.get_running_loop()
        began, self._up = loop.time(), loop.create_future()
        ours, theirs = socket.socketpair()
        try:
            self._child = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                CHILD,
                str(theirs.fileno()),
                str(self.workers),
                pass_fds=(theirs.fileno(),),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
            )
            theirs.close()
            child = self._child
            self._transport, _ = await loop.create_unix_connection(lambda: Replies(self, child), sock=ours)
            await asyncio.wait_for(self._up, START_SECONDS)
        except Exception as exc:
            theirs.close()
            ours.close()
            self._kill()
            self._not_before = loop.time() + self._backoff
            self._backoff = min(self._backoff * 2, LAST_BACKOFF_SECONDS)
            log.warning("kg process did not start", extra={"error": f"{type(exc).__name__}: {exc}"})
            return
        finally:
            self._starting = None
        self.starts += 1
        log.info("kg process started", extra={"pid": self.pid, "s": round(loop.time() - began, 3)})
        for ref, held in list(self._files.items()):
            built = held()
            if built is not None:
                self._open(built, ref)

    def _received(self, message: tuple) -> None:
        kind, number, payload = message
        if kind == DONE:
            waiting = self._pending.get(number)
            if waiting is not None and not waiting.done():
                waiting.set_result((payload, time.perf_counter()))
        elif kind == ASK:
            self._later(self._tell(number, *payload))
        elif kind == READY:
            self.pid, self._ready = payload, True
            if self._up is not None and not self._up.done():
                self._up.set_result(None)

    async def _tell(self, number: int, ref: int, elem_id: str | tuple[str, ...]) -> None:
        held = self._files.get(ref)
        built = None if held is None else held()
        try:
            if built is None:
                raise LookupError(f"the api holds no file {ref}")
            if isinstance(elem_id, tuple):
                told = (True, await built.provenance.read_many(elem_id))
            else:
                told = (True, await built.provenance.read(elem_id))
        except Exception as exc:  # the read in the process fails, then the api answers it
            told = (False, f"{type(exc).__name__}: {exc}")
        await self._send((TOLD, number, told))

    async def _request(self, kind: str, payload, wait: float):
        loop = asyncio.get_running_loop()
        number, waiting = next(self._numbers), loop.create_future()
        self._pending[number] = waiting
        try:
            message = (kind, number, payload)
            self._write(await asyncio.to_thread(frame, message) if kind == OPEN else frame(message))
            (ok, value), received = await asyncio.wait_for(waiting, wait)
        finally:
            self._pending.pop(number, None)
        if not ok:
            raise ProcessFailed(value)
        return value, received

    async def _send(self, message: tuple) -> None:
        with contextlib.suppress(ProcessGone):
            self._write(frame(message))

    def _write(self, data: bytes) -> None:
        transport = self._transport
        if transport is None or transport.is_closing():
            raise ProcessGone("the kg process is not running")
        transport.write(data)

    async def _gone(self, child: asyncio.subprocess.Process) -> None:
        if child is not self._child:
            return
        self._child, was_ready, self._ready, self.pid = None, self._ready, False, None
        if self._up is not None and not self._up.done():
            self._up.set_exception(ProcessGone("the kg process ended before it was ready"))
        for waiting in self._pending.values():
            if not waiting.done():
                waiting.set_exception(ProcessGone("the kg process ended"))
        self._pending.clear()
        for opening in self._opened.values():
            opening.cancel()
        self._opened.clear()
        self._failed.clear()
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        _killed(child)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(child.wait(), STOP_SECONDS)
        if self._closing:
            return
        if self._loop is not None:
            self._not_before = self._loop.time() + self._backoff
            self._backoff = min(self._backoff * 2, LAST_BACKOFF_SECONDS)
        if was_ready:
            log.warning("kg process ended", extra={"returncode": child.returncode, "starts": self.starts})

    def _kill(self) -> None:
        _killed(self._child)

    def _later(self, work) -> None:
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        self._closing = True
        if self._starting is not None:
            self._starting.cancel()
            with contextlib.suppress(BaseException):
                await self._starting
        child, transport = self._child, self._transport
        if transport is not None:
            transport.close()
        if child is not None and child.returncode is None:
            try:
                await asyncio.wait_for(child.wait(), STOP_SECONDS)
            except TimeoutError:
                self._kill()
                await child.wait()
        tasks = [*self._tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._ready = False


class Replies(asyncio.Protocol):
    def __init__(self, process: KgProcess, child: asyncio.subprocess.Process):
        self.process, self.child = process, child
        self.held = bytearray()
        self.transport: asyncio.BaseTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport

    def data_received(self, data: bytes) -> None:
        self.held += data
        try:
            while len(self.held) >= FRAME.size:
                end = FRAME.size + FRAME.unpack_from(self.held)[0]
                if len(self.held) < end:
                    return
                message = pickle.loads(bytes(self.held[FRAME.size : end]))
                del self.held[:end]
                self.process._received(message)
        except Exception:
            log.exception("kg process sent a message the api cannot read")
            if self.transport is not None:
                self.transport.close()

    def connection_lost(self, exc: Exception | None) -> None:
        self.process._later(self.process._gone(self.child))


def _killed(child: asyncio.subprocess.Process | None) -> None:
    if child is not None and child.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            child.kill()


def _core(held: weakref.ref[BuildFile]):
    built = held()
    return None if built is None else built.core
