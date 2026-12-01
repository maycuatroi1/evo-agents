"""The process's cyclic garbage collector held while the api or a job loads a snapshot of a project's graph
(``evo_agents.hub.kg.serve.snapshots``): no full collection walks the millions of objects a snapshot is."""

from __future__ import annotations

import contextlib
import gc
import logging
import time

log = logging.getLogger("evo_agents.hub.kg.serve.snapshots")

ONLY_YOUNG = 2**31 - 1  # the last threshold of ``gc.set_threshold`` while loads run: no full collection is reached
# objects made since the last full collection after which a load's thread collects everything and freezes it
# (``settle``), as the collections of the middle generation count them: a collection then walks about as many
SETTLE = 100_000


class Collector:
    """The process's cyclic garbage collector as the loads running in it hold it (``uncollected``, ``settle``): one per
    process, as the collector is the process's whatever loop or job runs a load."""

    def __init__(self) -> None:
        self.loads = 0  # loads of the process running now, in ``uncollected``
        self.settled: list[float] = []  # the seconds of each ``settle`` that collected since the first of these loads
        self.thresholds = gc.get_threshold()  # the collector's thresholds before the first of the loads running now

    @contextlib.contextmanager
    def uncollected(self):
        """No full collection of Python's cyclic garbage collector reached by its thresholds while a snapshot is read
        and made, and what it made frozen out of the later ones (``gc.freeze``). A snapshot is millions of objects the
        collector tracks: each full collection walked them all, holding the GIL, the loop of the api with it, for
        seconds, dozens of times while a large graph loaded and again now and then once it was held, and the heartbeats
        and claims waiting meanwhile timed out on the pool. A snapshot has no reference cycle, so one dropped is freed
        though frozen. Loads share the process's collector: while one runs, the collections of the young generations go
        on, each walking the few thousand objects made since the one before, so the cyclic garbage the requests served
        meanwhile leave is freed as it would be. The thread making a snapshot, each time about SETTLE objects were made,
        collects everything and freezes what is left (``settle``), and the last load to end does it once more: a cycle
        that lived long enough to reach the old generation before it died is collected, not frozen with the snapshot,
        never to be freed, and each collection walks what was made since the one before, not the whole snapshot. One
        collection at the end walked the whole new snapshot instead, 9 seconds of a stalled loop on the hub's largest
        graph. An object of a request running at one of them is frozen with the snapshot, and a cycle it is in later is
        not collected."""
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
        """While loads run, once about SETTLE objects were made since the last full collection: collect everything and
        freeze what is left (``uncollected``). Called by a load's paced thread (``tend``). Each collection of the middle
        generation is one after ``threshold1`` of the youngest, each after ``threshold0`` objects made."""
        if self.loads and gc.get_count()[2] * self.thresholds[0] * self.thresholds[1] >= SETTLE:
            start = time.perf_counter()
            gc.collect()
            gc.freeze()
            self.settled.append(time.perf_counter() - start)


COLLECTOR = Collector()


def uncollected():
    """``Collector.uncollected`` of the process's collector."""
    return COLLECTOR.uncollected()


def settle() -> None:
    """``Collector.settle`` of the process's collector."""
    COLLECTOR.settle()
