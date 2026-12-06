"""Paces a long CPU-bound build in a thread beside an event loop, giving up the GIL on its own so the loop keeps
serving."""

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

YIELD_SECONDS = 0.002
# ``time.sleep(0)`` takes the GIL back before a waiting thread wakes, so the pause must be a real sleep.
PAUSE_SECONDS = 0.001
BUSY_PAUSE_SECONDS = 0.008
RUN = 8192

_on: ContextVar[bool] = ContextVar("evo_kg_paced", default=False)
_between: ContextVar[Callable[[], None] | None] = ContextVar("evo_kg_paced_between", default=None)
_busy: ContextVar[Callable[[], bool] | None] = ContextVar("evo_kg_paced_busy", default=None)
_foreground = 0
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


SWITCH_SECONDS = 0.001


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


CHUNK = 1024
OPEN = 64
HAND_OVER_SECONDS = 0.01
ALONE = 2  # ``sys.getrefcount`` of an object only a local variable holds: it and the argument of the call

log = logging.getLogger(__name__)

_aside: queue.SimpleQueue | None = None
_pending = 0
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
        held.clear()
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
            time.sleep(HAND_OVER_SECONDS)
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


_trim: list = []


def _malloc_trim():
    if not _trim:
        try:
            _trim.append(ctypes.CDLL("libc.so.6").malloc_trim)
        except (OSError, AttributeError):
            _trim.append(None)
    return _trim[0]


def _take_apart(objs: list) -> None:
    stack: list[tuple[list, bool]] = [(objs, True)]
    del objs
    opened: set[int] = set()
    x = None
    while stack:
        held: dict[int, Any] = {}
        for _ in paced(iter(lambda: bool(stack), False)):
            parts, deep = stack.pop()
            while parts:
                x = parts.pop()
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
        alone = [h for h in held.values() if sys.getrefcount(h) <= ALONE + 1]
        del held
        if alone:
            stack.append((alone, True))
        del alone
