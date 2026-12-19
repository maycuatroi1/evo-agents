"""The seconds a build spends in each of its stages, and the stage it is in or ended in, for the hub to record."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

CLOCK: ContextVar[StageClock | None] = ContextVar("kg_stage_clock", default=None)


class StageClock:
    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._seconds: dict[str, float] = {}
        self._open: list[tuple[str, float]] = []
        self._raised: str | None = None

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        with self._lock:
            entry = (f"{self._open[-1][0]}/{name}" if self._open else name, self._now())
            self._open.append(entry)
        ended = False
        try:
            yield
            ended = True
        finally:
            with self._lock:
                # a cancelled await leaves the stages of its thread open above this one
                self._open.remove(entry)
                path = entry[0]
                self._seconds[path] = self._seconds.get(path, 0.0) + self._now() - entry[1]
                if not ended and self._raised is None:
                    self._raised = path

    def read(self) -> dict:
        with self._lock:
            now, seconds = self._now(), dict(self._seconds)
            for path, since in self._open:
                seconds[path] = seconds.get(path, 0.0) + now - since
            return {
                "seconds": {path: round(spent, 3) for path, spent in seconds.items()},
                "ended_in": self._open[-1][0] if self._open else self._raised,
            }


@contextmanager
def stage(name: str) -> Iterator[None]:
    clock = CLOCK.get()
    if clock is None:
        yield
        return
    with clock.stage(name):
        yield
