"""The threads the hub answers kg_* reads on (plan kg-sound-fast-optimal, criterion a3): search, context, impact and
path are CPU work on a snapshot, and they run here, off the asyncio loop, on a pool of bounded size, so a burst of
reads waits its turn instead of taking every thread of the loop's default executor (which file and blob work
shares). Each call runs in a copy of the caller's context, as ``asyncio.to_thread`` runs it, so the pacing of a
read (``evo_agents.kg.pacing``) reaches the thread."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import ParamSpec, TypeVar

from evo_agents.kg import call_timing, pacing

P = ParamSpec("P")
T = TypeVar("T")

WORKERS = max(2, min(8, (os.cpu_count() or 2)))
POOL = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="hub-kg")


def _served(func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    with pacing.serving():
        return func(*args, **kwargs)


async def run(func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """``func(*args, **kwargs)`` on the kg pool, in a copy of the current context. Within a call's timing
    (``evo_agents.kg.call_timing``) it records the wait for a thread (``queue``), the time on it (``thread``) and the
    wait for the loop to take the answer back (``resume``). While it runs, paced threads (a snapshot load, the freeing
    of a replaced one) take their long pause (``pacing.serving``)."""
    timed = call_timing.current()
    if timed is None:
        call = functools.partial(contextvars.copy_context().run, _served, func, *args, **kwargs)
        return await asyncio.get_running_loop().run_in_executor(POOL, call)
    submitted = time.perf_counter()
    ended = submitted

    def on_thread() -> T:
        nonlocal ended
        began = time.perf_counter()
        timed.add("queue", began - submitted)
        try:
            with pacing.serving():
                return func(*args, **kwargs)
        finally:
            ended = time.perf_counter()
            timed.add("thread", ended - began)

    try:
        return await asyncio.get_running_loop().run_in_executor(POOL, contextvars.copy_context().run, on_thread)
    finally:
        if ended > submitted:
            timed.add("resume", time.perf_counter() - ended)
