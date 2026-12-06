"""The bounded thread pool the hub answers CPU-bound kg_* reads on, off the asyncio loop."""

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
