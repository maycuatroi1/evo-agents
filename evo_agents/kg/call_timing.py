"""Where one kg_* call spends its time in the hub's api, phase by phase, recorded inside ``timing()`` only."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

KEY = "timing_ms"


class CallTiming:
    def __init__(self, started: float | None = None):
        self.started = time.perf_counter() if started is None else started
        self.phases: dict[str, float] = {}

    def add(self, name: str, seconds: float) -> None:
        self.phases[name] = self.phases.get(name, 0.0) + max(seconds, 0.0)

    def ms(self, *, total: bool = True) -> dict[str, float]:
        phases = dict(self.phases)
        if "tool" in phases:
            phases["pack"] = max(phases["tool"] - phases.get("search", 0.0) - phases.get("walk", 0.0), 0.0)
        if total:
            phases["total"] = time.perf_counter() - self.started
        return {name: round(seconds * 1000, 3) for name, seconds in phases.items()}

    def header(self, **extra: float) -> str:
        shown = {**self.ms(), **extra}
        return ", ".join(f"{name};dur={value:.3f}" for name, value in shown.items())


_current: ContextVar[CallTiming | None] = ContextVar("evo_kg_call_timing", default=None)


def current() -> CallTiming | None:
    return _current.get()


@contextmanager
def timing(started: float | None = None) -> Iterator[CallTiming]:
    found = CallTiming(started)
    token = _current.set(found)
    try:
        yield found
    finally:
        _current.reset(token)


@contextmanager
def phase(name: str) -> Iterator[None]:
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
    data = result.get("structuredContent") if isinstance(result, dict) else None
    if found is None or not isinstance(data, dict):
        return result
    return {**result, "structuredContent": {**data, KEY: found.ms()}}
