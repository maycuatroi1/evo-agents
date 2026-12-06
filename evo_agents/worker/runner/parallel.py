"""The repos of a run worked on several at a time, the first error in the run's order raised."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

GIT_AT_ONCE = 8

Item = TypeVar("Item")
Result = TypeVar("Result")


async def each(
    run: Run,
    items: Sequence[Item],
    work: Callable[[Item], Awaitable[Result]],
    *,
    at_once: int = GIT_AT_ONCE,
) -> list[Result]:
    results: list = [None] * len(items)
    errors: dict[int, Exception] = {}
    queue = iter(enumerate(items))

    async def worker() -> None:
        for index, item in queue:
            if errors:
                return
            try:
                run.check()
                results[index] = await work(item)
            except Exception as exc:
                errors[index] = exc
                return

    await asyncio.gather(*(worker() for _ in range(min(max(at_once, 1), len(items)))))
    if errors:
        raise errors[min(errors)]
    return results
