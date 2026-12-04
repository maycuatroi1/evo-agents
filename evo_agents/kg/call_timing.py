"""Where one kg_* call spends its time in the hub's api, phase by phase (plan kg-hub-serve-latency, criterion a1).

The route of POST /v1/kg/{project}/tools/{tool} and the hub's /mcp open a ``CallTiming`` with ``timing()`` around
``evo_agents.hub.server.kg.service.tools.tool_result``; the code on the call's way records its phases with ``phase``,
on the event loop and on the kg pool's threads alike, as a thread of ``kg_pool.run`` runs in a copy of the caller's
context and so holds the same ``CallTiming``. Outside ``timing()`` (``kg serve``, the bench, the hub's other reads)
``phase`` records nothing.

The phases, in the order a call meets them (each in milliseconds; a phase the call skipped is absent):

- ``pre``: from the request's arrival (``RequestContext``) to the route: the middlewares, the credential's check
  (``Authenticate``), the body's parsing.
- ``db``: the transaction that reads the caller's access, the project's builds, the reader's audience and the project's
  search settings, its connection taken from the pool included; within it ``db_access``, ``db_graphs``,
  ``db_audience`` and ``db_settings`` (the settings, the named graph and a run's default graph).
- ``branch``: the snapshot of a draft branch the call names.
- ``policy``: the reader's ceiling (``ProjectRules.ceiling``).
- ``snapshot``: the snapshot held for the project (``SnapshotCoordinator.ready``), a wait for a newer build's load
  included, and the reader's view of it.
- ``queue``: from the call's submission to the kg pool to the start of its thread; ``thread``: the call's time on the
  thread; ``resume``: from the thread's end to the loop taking the answer back, the loop's lag.
- On the thread: ``search`` (the hits, or a context's or an impact's seeds), ``walk`` (a context's walk, an impact's
  walk back), ``pack`` (``tool`` less ``search`` and ``walk``: the text and the data written), ``tool`` (the tool's
  whole run) and ``envelope`` (the MCP result: the label of what it read, the cut for kg_more). Within ``search``:
  ``embed`` (the embedding model's run on the query, ``semantic.query_vector``), ``vectors`` (the nearest vectors)
  ``rank`` (the project's walk, or locate's reading, over the scored hits), ``entities`` (an entity's place given
  to the documents that mention it), ``mentions`` (what the hits mention) and ``terms`` (the code a Vietnamese
  query's English terms find, ``evo_agents.kg.glossary``); the rest of ``search`` is the full-text
  retrieval.
- ``serve``: with the KG serving process (``evo_agents.hub.server.kg.service.remote``), the round trip to it less the
  phases it timed, which join the call's.
- ``trace``: a run's call recorded in its system's traces; ``rerank``: the project's plugins' rankers;
  ``note``: what a run's call revealed, noted.
- ``total``: from the request's arrival (or the start of ``timing()`` without one) to the result, before it is
  written as JSON. The route's Server-Timing header adds ``serialise``, which the body cannot hold, and its
  ``total`` counts it.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

KEY = "timing_ms"  # the key of the phases in a result's structuredContent


class CallTiming:
    """The seconds each phase of one call took, summed when a phase runs twice."""

    def __init__(self, started: float | None = None):
        self.started = time.perf_counter() if started is None else started
        self.phases: dict[str, float] = {}

    def add(self, name: str, seconds: float) -> None:
        self.phases[name] = self.phases.get(name, 0.0) + max(seconds, 0.0)

    def ms(self, *, total: bool = True) -> dict[str, float]:
        """The phases in milliseconds, ``pack`` derived from ``tool``, and ``total`` until now when asked."""
        phases = dict(self.phases)
        if "tool" in phases:
            phases["pack"] = max(phases["tool"] - phases.get("search", 0.0) - phases.get("walk", 0.0), 0.0)
        if total:
            phases["total"] = time.perf_counter() - self.started
        return {name: round(seconds * 1000, 3) for name, seconds in phases.items()}

    def header(self, **extra: float) -> str:
        """The phases as a Server-Timing header's value, ``extra`` (in milliseconds) added."""
        shown = {**self.ms(), **extra}
        return ", ".join(f"{name};dur={value:.3f}" for name, value in shown.items())


_current: ContextVar[CallTiming | None] = ContextVar("evo_kg_call_timing", default=None)


def current() -> CallTiming | None:
    return _current.get()


@contextmanager
def timing(started: float | None = None) -> Iterator[CallTiming]:
    """A ``CallTiming`` that ``phase`` records into while the block runs; ``started``: when the request arrived, a
    ``time.perf_counter()`` reading."""
    found = CallTiming(started)
    token = _current.set(found)
    try:
        yield found
    finally:
        _current.reset(token)


@contextmanager
def phase(name: str) -> Iterator[None]:
    """Time the block as phase ``name`` of the current call; nothing outside ``timing()``."""
    found = _current.get()
    if found is None:
        yield
        return
    began = time.perf_counter()
    try:
        yield
    finally:
        found.add(name, time.perf_counter() - began)


def attach(result: dict, found: CallTiming | None) -> dict:
    """``result`` with ``found``'s phases under KEY in its structuredContent, when it has one."""
    data = result.get("structuredContent") if isinstance(result, dict) else None
    if found is None or not isinstance(data, dict):
        return result
    return {**result, "structuredContent": {**data, KEY: found.ms()}}
