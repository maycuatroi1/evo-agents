"""The process beside the api that answers kg_* reads from the graph files the api maps (``KgProcess`` of
``evo_agents.hub.kg.serve.process`` starts it): what crosses their socket and the loop that answers it."""

from __future__ import annotations

import itertools
import os
import pickle
import signal
import socket
import struct
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace

from evo_agents.hub.kg.serve.graph import BuiltGraph, Lent, ReadScope
from evo_agents.kg import call_timing, pacing
from evo_agents.kg import settings as kg_settings
from evo_agents.kg.buildfile.provenance import Derivations, Provenance, Wheres, batches
from evo_agents.kg.buildfile.view import BuildFile

FRAME = struct.Struct("!Q")
ASK_SECONDS = 30.0
READY, DONE, ASK, TOLD, DROP = "ready", "done", "ask", "told", "drop"
OPEN, CALL, HEAP = "open", "call", "heap"


@dataclass(frozen=True)
class Opening:
    ref: int
    path: str
    content_hash: str
    build: int
    summary: dict
    units: dict
    same: int | None = None


@dataclass(frozen=True)
class Asked:
    ref: int
    scope: ReadScope
    graph: BuiltGraph
    reader: frozenset[str]
    ceiling: tuple[int, int] | None
    view_tuning: kg_settings.Tuning
    tool: str
    arguments: dict
    explore: bool
    tuning: kg_settings.Tuning | None
    whole: bool
    named: dict[str, frozenset[str]] | None
    lent: Lent


def frame(message) -> bytes:
    data = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    return FRAME.pack(len(data)) + data


class Wire:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.incoming = sock.makefile("rb")
        self.lock = threading.Lock()

    def send(self, message) -> None:
        self.write(frame(message))

    def write(self, data: bytes) -> None:
        with self.lock:
            self.sock.sendall(data)

    def receive(self):
        head = self.incoming.read(FRAME.size)
        if len(head) < FRAME.size:
            return None
        size = FRAME.unpack(head)[0]
        body = self.incoming.read(size)
        return pickle.loads(body) if len(body) == size else None


class Asking(Provenance):
    def __init__(self, answering: Answering, ref: int):
        self.answering, self.ref = answering, ref

    def of(self, elem_id: str) -> tuple[Wheres, Derivations]:
        return self.answering.ask(self.ref, elem_id)

    def of_many(self, elem_ids) -> dict[str, tuple[Wheres, Derivations]]:
        found: dict[str, tuple[Wheres, Derivations]] = {}
        for batch in batches(elem_ids):
            found.update(self.answering.ask(self.ref, tuple(batch)))
        return found


class Answering:
    def __init__(self, sock: socket.socket, workers: int):
        self.wire = Wire(sock)
        self.files: dict[int, BuildFile] = {}
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix="kg-process")
        self.handlers = {OPEN: self.opened, CALL: self.called, HEAP: self.heap}
        self._asked: dict[int, Future] = {}
        self._asks = itertools.count(1)
        self._lock = threading.Lock()

    def serve(self) -> None:
        self.wire.send((READY, 0, os.getpid()))
        while (message := self.wire.receive()) is not None:
            kind, number, payload = message
            if kind == TOLD:
                self._told(number, payload)
            elif kind == DROP:
                self.files.pop(number, None)
            else:
                self.pool.submit(self._reply, kind, number, payload, time.perf_counter())

    def _reply(self, kind: str, number: int, payload, received: float) -> None:
        try:
            data = frame((DONE, number, (True, self.handlers[kind](payload, received))))
        except Exception as exc:
            data = frame((DONE, number, (False, f"{type(exc).__name__}: {exc}")))
        self.wire.write(data)

    def opened(self, opening: Opening, received: float) -> None:
        found = {
            "build": opening.build,
            "summary": opening.summary,
            "units": opening.units,
            "provenance": Asking(self, opening.ref),
        }
        same = None if opening.same is None else self.files.get(opening.same)
        if same is not None and str(same.core.path) == opening.path:
            self.files[opening.ref] = same.renamed(**found)
        else:
            self.files[opening.ref] = BuildFile.open(opening.path, content_hash=opening.content_hash, **found)

    def called(self, asked: Asked, received: float) -> tuple[dict, Lent, dict[str, float]]:
        began = time.perf_counter()
        built = self.files[asked.ref]
        view = built.view(asked.reader, asked.ceiling, asked.view_tuning)
        scope = replace(asked.scope, snapshot=(view, asked.graph))
        with call_timing.timing() as timed:
            result, lent = scope.answer_lent(
                asked.lent, asked.tool, asked.arguments, asked.explore, asked.tuning, asked.whole, asked.named
            )
        return result, lent, {**timed.phases, "queue": began - received, "thread": time.perf_counter() - began}

    def heap(self, ref: int, received: float) -> int:
        return self.files[ref].heap()

    def ask(self, ref: int, elem_id: str | tuple[str, ...]):
        number, waiting = next(self._asks), Future()
        with self._lock:
            self._asked[number] = waiting
        try:
            self.wire.send((ASK, number, (ref, elem_id)))
            return waiting.result(ASK_SECONDS)
        finally:
            with self._lock:
                self._asked.pop(number, None)

    def _told(self, number: int, payload: tuple[bool, object]) -> None:
        with self._lock:
            waiting = self._asked.get(number)
        if waiting is None:
            return
        ok, value = payload
        if ok:
            waiting.set_result(value)
        else:
            waiting.set_exception(LookupError(value))


def main(fd: int, workers: int) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the api stops this process: Ctrl-C in a dev shell reaches both
    pacing.serve_switching()
    Answering(socket.socket(fileno=fd), workers).serve()
    os._exit(0)  # the api went away: no read is worth finishing
