"""A process group, signalled and stopped whole (docs/structure.md, section Shared infrastructure).

``ProcessGroup(pgid)`` sends a signal to every process of the group (``signal``, False when none is there or none
may be signalled) and tells whether one is left (``alive``). ``stop`` and ``astop`` end it the one way the packages
of evo-agents do: SIGTERM, a wait of up to ``grace`` seconds that the caller gives (a process reaped, a record that
says the job ended), then SIGKILL of whatever is left. POSIX only: on Windows there is no process group to signal,
and ``signal`` is False.
"""

from __future__ import annotations

import os
import signal as signals
from collections.abc import Awaitable, Callable

TERM = signals.SIGTERM
KILL = getattr(signals, "SIGKILL", signals.SIGTERM)  # Windows has no SIGKILL


class ProcessGroup:
    """The process group ``pgid`` (the pid of the process that leads it)."""

    def __init__(self, pgid: int):
        self.pgid = pgid

    def __repr__(self) -> str:
        return f"ProcessGroup({self.pgid})"

    def signal(self, sig: int) -> bool:
        """Send ``sig`` to every process of the group; False when none is there or this user may signal none."""
        killpg = getattr(os, "killpg", None)
        if killpg is None:
            return False
        try:
            killpg(self.pgid, sig)
        except OSError:
            return False
        return True

    def alive(self) -> bool:
        """Whether the group has a process this user may signal."""
        return self.signal(0)

    def stop(self, grace: float, ended: Callable[[float], bool]) -> bool:
        """SIGTERM, then ``ended(grace)``, which waits up to ``grace`` seconds and says whether the group's work
        ended; then SIGKILL of what is left. Whether it ended on SIGTERM."""
        self.signal(TERM)
        done = ended(grace)
        self.signal(KILL)
        return done

    async def astop(self, grace: float, ended: Callable[[float], Awaitable[bool]]) -> bool:
        """``stop`` with a wait that is awaited."""
        self.signal(TERM)
        done = await ended(grace)
        self.signal(KILL)
        return done
