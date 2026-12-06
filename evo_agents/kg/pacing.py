"""Pacing of a long CPU-bound build run in a thread of a process whose event loop serves requests: the api making a
graph's snapshot (``evo_agents.kg.snapshot.core.Snapshot.from_stored``) beside the requests of agents and workers.

A thread that never blocks keeps the GIL until the interpreter forces a switch, once per ``sys.getswitchinterval()``
(5 ms). The event loop gives the GIL up at every wait on its sockets and then waits up to that interval to get it
back, so each step of a request costs 5 ms, and 200 ms on the busy host of the hub, where a thread takes long to
wake: there, the minute or two a large graph's snapshot took to make held every pooled connection in a transaction long
enough that the workers' heartbeats and claims timed out waiting for one. ``paced`` gives the GIL up of its own will
for ``PAUSE_SECONDS`` every ``YIELD_SECONDS`` of the loop it wraps, so the event loop runs whole turns while the build
goes on, which takes a third longer. It paces only inside ``pacing()``, which the api's loads enter: a build with no
event loop beside it (``kg build``, the bench) runs at full speed."""

from __future__ import annotations

import asyncio
import ctypes
import heapq
import logging
import queue
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType
from typing import Any, TypeVar

T = TypeVar("T")

YIELD_SECONDS = 0.002  # the longest stretch ``paced`` runs before it gives the GIL up
# how long it sleeps then: ``time.sleep(0)`` takes the GIL back before a waiting thread wakes, and on a busy host the
# loop's thread takes a while to wake; a third of the build's time spent asleep kept the hub's loop turning every 10 ms
PAUSE_SECONDS = 0.001
# how long it sleeps instead while ``busy`` says requests are in the middle of their transactions: each of their
# steps is a turn of the loop that waits for the GIL, and a pause of 1 ms left a heartbeat of ten queries 2 s on the
# hub's busy host; the build then runs at a fifth of its speed, which only lasts as long as the requests do
BUSY_PAUSE_SECONDS = 0.008
RUN = 8192  # items ``paced_sorted`` sorts in one go

_on: ContextVar[bool] = ContextVar(
    "evo_kg_paced", default=False
)  # within ``pacing()``; a thread of ``asyncio.to_thread`` gets it
_between: ContextVar[Callable[[], None] | None] = ContextVar("evo_kg_paced_between", default=None)
_busy: ContextVar[Callable[[], bool] | None] = ContextVar("evo_kg_paced_busy", default=None)
_foreground = 0  # reads ``serving`` runs now: CPU work a request waits on, in a thread of the same process
_serving_lock = threading.Lock()


@contextmanager
def serving():
    global _foreground
    with _serving_lock:
        _foreground += 1
    try:
        yield
    finally:
        with _serving_lock:
            _foreground -= 1


SWITCH_SECONDS = 0.001  # the api's switch interval (``serve_switching``)


def serve_switching() -> None:
    sys.setswitchinterval(SWITCH_SECONDS)


def served() -> bool:
    return _foreground > 0


@contextmanager
def pacing(between: Callable[[], None] | None = None, busy: Callable[[], bool] | None = None):
    token, step, wait = _on.set(True), _between.set(between), _busy.set(busy)
    try:
        yield
    finally:
        _busy.reset(wait)
        _between.reset(step)
        _on.reset(token)


def paced(items: Iterable[T]) -> Iterator[T]:
    if not _on.get():
        return iter(items)
    return _paced(items)


def _paced(items: Iterable[T]) -> Iterator[T]:
    clock, between, busy = time.perf_counter, _between.get(), _busy.get()
    last = clock()
    for item in items:
        yield item
        now = clock()
        if now - last >= YIELD_SECONDS:
            hurry = _foreground > 0 or (busy is not None and busy())
            time.sleep(BUSY_PAUSE_SECONDS if hurry and not _in_loop() else PAUSE_SECONDS)
            if between is not None:
                between()
            last = clock()


def _in_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def paced_sorted(items: Iterable[T], key: Callable[[T], Any] | None = None) -> list[T]:
    if not _on.get():
        return sorted(items, key=key)
    items = list(paced(items))
    runs = [sorted(items[i : i + RUN], key=key) for i in paced(range(0, len(items), RUN))]
    return list(paced(heapq.merge(*runs, key=key)))


CHUNK = 1024  # items ``let_go`` frees at once: a few milliseconds of the GIL
OPEN = 64  # items of a container ``let_go`` opens, not frees at once: such a container's items may be large ones
HAND_OVER = 0.01  # seconds the thread waits before it takes apart what it was given: ``let_go`` returns meanwhile
ALONE = 2  # ``sys.getrefcount`` of an object only a local variable holds: it and the argument of the call

log = logging.getLogger(__name__)

_aside: queue.SimpleQueue | None = None  # what ``let_go`` was given, for the thread ``free_aside`` started
_pending = 0  # what ``let_go`` gave the thread that it has not taken apart yet
_counting = threading.Lock()


def free_aside(busy: Callable[[], bool] | None = None) -> None:
    global _aside
    if _aside is None:
        _aside = queue.SimpleQueue()
        threading.Thread(target=_freeing, args=(_aside, busy), name="kg-free-aside", daemon=True).start()


def give_aside(parts: list) -> None:
    if _aside is not None:
        _count(1)
        _aside.put(parts)


def let_go(dying: Any) -> None:
    if _aside is not None:
        held = vars(dying)
        parts = list(held.values())
        held.clear()  # the thread is the only holder of what nothing else holds, once this returns
        _count(1)
        _aside.put(parts)


def freeing() -> bool:
    return _pending > 0


def _count(step: int) -> None:
    global _pending
    with _counting:
        _pending += step


def _freeing(given: queue.SimpleQueue, busy: Callable[[], bool] | None = None) -> None:
    with pacing(busy=busy):
        while True:
            parts = given.get()
            time.sleep(HAND_OVER)
            try:
                _take_apart(parts)
            except Exception:  # the thread goes on: ended, every snapshot dropped after it would stay in memory
                log.exception("kg free aside failed")
            del parts
            _count(-1)
            if given.empty():
                give_back()


def give_back() -> None:
    trim = _malloc_trim()
    if trim is not None:
        start = time.perf_counter()
        trim(0)
        log.info("kg memory given back", extra={"trim_ms": round((time.perf_counter() - start) * 1000, 1)})


_trim: list = []  # glibc's ``malloc_trim``, or None, once looked up


def _malloc_trim():
    if not _trim:
        try:
            _trim.append(ctypes.CDLL("libc.so.6").malloc_trim)
        except (OSError, AttributeError):
            _trim.append(None)
    return _trim[0]


def _take_apart(objs: list) -> None:
    stack: list[tuple[list, bool]] = [(objs, True)]  # (references, whether an instance among them is opened)
    del objs
    opened: set[int] = set()  # what was opened: an object in a cycle is opened once
    x = None
    while stack:
        held: dict[int, Any] = {}  # what another part held too, once each
        for _ in paced(iter(lambda: bool(stack), False)):
            parts, deep = stack.pop()
            while parts:
                x = parts.pop()  # the one before freed, but what it held when opened
                if id(x) in opened:
                    continue
                if sys.getrefcount(x) > ALONE:
                    held[id(x)] = x
                elif isinstance(x, (tuple, list, set, frozenset, dict, MappingProxyType)):
                    if len(x) > OPEN:
                        items = [*x.keys(), *x.values()] if isinstance(x, (dict, MappingProxyType)) else list(x)
                        opened.add(id(x))
                        stack.extend((items[i : i + CHUNK], False) for i in range(0, len(items), CHUNK))
                        del items
                elif deep and hasattr(x, "__dict__") and not isinstance(x, type):
                    opened.add(id(x))
                    stack.append((list(vars(x).values()), True))
                x = None
        alone = [h for h in held.values() if sys.getrefcount(h) <= ALONE + 1]  # ``held`` holds it too
        del held
        if alone:
            stack.append((alone, True))
        del alone
