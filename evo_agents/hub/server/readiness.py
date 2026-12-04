"""Whether a process of the hub takes traffic: ``GET /v1/health/ready`` of the api and of kg-serve, without sign-in, which
the compose file's healthchecks probe (plan hub-deploy-zero-downtime, criterion a3).

A process is ``starting`` until its lifespan opened (migrated, pools open) and the warm of its knowledge graphs ended
(``SnapshotCoordinator.warm``: the projects the process before it held, else the one searched most), or until
WARM_DEADLINE passed, past which it is ready all the same and logs ``ready before the kg warm finished`` with the
projects not held yet. An api that forwards the kg_* calls to kg-serve warms nothing, and is ready once it opened.
Once ready it stays ready: the route reads no database, blob store or gateway, so an outage of Postgres or R2 does not
turn a container unhealthy while it still answers from what it holds. It answers 503 again only once ``drain`` ran:
on DRAIN_SIGNAL, which reaches the process from the host alone (``docker kill --signal USR1 <container>``), or as its
lifespan closes. Draining changes nothing else: the process goes on answering every request until it is stopped, while
the proxy, which routes only to a healthy container, stops sending it new ones.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from typing import Literal

from pydantic import BaseModel

log = logging.getLogger(__name__)

DRAIN_SIGNAL = signal.SIGUSR1

State = Literal["starting", "ready", "draining"]


class Ready(BaseModel):
    status: State
    kg_warmed: int  # projects the warm loaded that are held
    kg_pending: int  # projects the warm has yet to load (or gave up on past WARM_DEADLINE)


class Readiness:
    """The readiness of one process (``app.state.readiness``): ``open`` once its lifespan opened, ``drain`` to turn it
    away from traffic, ``close`` as the lifespan ends."""

    def __init__(self) -> None:
        self.state: State = "starting"
        self._coordinator = None  # the SnapshotCoordinator whose warm it waits on; None: no warm
        self._follow: asyncio.Task | None = None
        self._signal = False

    def open(self, coordinator=None, warm: asyncio.Task | None = None, deadline: float = 240.0) -> None:
        """Ready now without ``warm``; else once ``warm`` (``coordinator.warm()``) ends, or ``deadline`` seconds
        passed, whichever comes first. Listens for DRAIN_SIGNAL where the loop can (the main thread)."""
        self._coordinator = coordinator
        self._listen()
        if warm is None:
            self._ready()
            return
        self._follow = asyncio.get_running_loop().create_task(self._wait(warm, deadline), name="readiness")

    async def _wait(self, warm: asyncio.Task, deadline: float) -> None:
        done, _ = await asyncio.wait({warm}, timeout=deadline)
        if not done:
            unwarmed = self._coordinator.unwarmed() if self._coordinator is not None else []
            log.warning("ready before the kg warm finished", extra={"deadline_s": deadline, "unwarmed": unwarmed})
        elif not warm.cancelled() and warm.exception() is not None:
            log.warning("ready after the kg warm failed", exc_info=warm.exception())
        self._ready()

    def _ready(self) -> None:
        if self.state == "starting":
            self.state = "ready"
            log.info("ready", extra=self.body().model_dump())

    def drain(self) -> None:
        """Answer 503 from now on, for good: the proxy stops routing new requests here."""
        if self.state != "draining":
            self.state = "draining"
            log.info("draining: /v1/health/ready answers 503")

    def _listen(self) -> None:
        try:
            asyncio.get_running_loop().add_signal_handler(DRAIN_SIGNAL, self.drain)
        except (NotImplementedError, RuntimeError, ValueError):  # not the main thread (a test's), or Windows
            return
        self._signal = True

    async def close(self) -> None:
        self.drain()
        if self._signal:
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                asyncio.get_running_loop().remove_signal_handler(DRAIN_SIGNAL)
            self._signal = False
        if self._follow is not None:
            self._follow.cancel()
            await asyncio.gather(self._follow, return_exceptions=True)

    def body(self) -> Ready:
        coordinator = self._coordinator
        warming = list(getattr(coordinator, "warming", ())) if coordinator is not None else []
        pending = len(coordinator.unwarmed()) if coordinator is not None else 0
        return Ready(status=self.state, kg_warmed=len(warming) - pending, kg_pending=pending)
