"""The process's cyclic garbage collector held while the api or a job loads a snapshot of a project's graph
(``evo_agents.hub.kg.serve.snapshots``): no full collection walks the millions of objects a snapshot is."""

from __future__ import annotations

import contextlib
import gc
import logging
import time

log = logging.getLogger("evo_agents.hub.kg.serve.snapshots")

ONLY_YOUNG = 2**31 - 1  # the last threshold of ``gc.set_threshold`` while loads run: no full collection is reached
SETTLE = 100_000


class Collector:
    def __init__(self) -> None:
        self.loads = 0
        self.settled: list[float] = []
        self.thresholds = gc.get_threshold()

    @contextlib.contextmanager
    def uncollected(self):
        if self.loads == 0:
            self.thresholds = gc.get_threshold()
            gc.set_threshold(self.thresholds[0], self.thresholds[1], ONLY_YOUNG)
            self.settled.clear()
        self.loads += 1
        try:
            yield
        finally:
            self.loads -= 1
            if self.loads == 0:
                start = time.perf_counter()
                gc.collect()
                gc.freeze()
                log.info(
                    "kg snapshot frozen",
                    extra={
                        "collect_s": round(time.perf_counter() - start, 3),
                        "frozen": gc.get_freeze_count(),
                        "settled": len(self.settled),
                        "settle_max_s": round(max(self.settled, default=0.0), 3),
                    },
                )
                gc.set_threshold(*self.thresholds)

    def settle(self) -> None:
        if self.loads and gc.get_count()[2] * self.thresholds[0] * self.thresholds[1] >= SETTLE:
            start = time.perf_counter()
            gc.collect()
            gc.freeze()
            self.settled.append(time.perf_counter() - start)


COLLECTOR = Collector()


def uncollected():
    return COLLECTOR.uncollected()


def settle() -> None:
    COLLECTOR.settle()
