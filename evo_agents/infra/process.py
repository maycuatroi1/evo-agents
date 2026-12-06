"""A process group, signalled and stopped whole; POSIX only (docs/structure.md, Shared infrastructure)."""

from __future__ import annotations

import os
import signal as signals
from collections.abc import Awaitable, Callable

TERM = signals.SIGTERM
KILL = getattr(signals, "SIGKILL", signals.SIGTERM)  # Windows has no SIGKILL


class ProcessGroup:
    def __init__(self, pgid: int):
        self.pgid = pgid

    def __repr__(self) -> str:
        return f"ProcessGroup({self.pgid})"

    def signal(self, sig: int) -> bool:
        killpg = getattr(os, "killpg", None)
        if killpg is None:
            return False
        try:
            killpg(self.pgid, sig)
        except OSError:
            return False
        return True

    def alive(self) -> bool:
        return self.signal(0)

    def stop(self, grace: float, ended: Callable[[float], bool]) -> bool:
        self.signal(TERM)
        done = ended(grace)
        self.signal(KILL)
        return done

    async def astop(self, grace: float, ended: Callable[[float], Awaitable[bool]]) -> bool:
        self.signal(TERM)
        done = await ended(grace)
        self.signal(KILL)
        return done
