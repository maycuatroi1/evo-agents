"""Whether a hub process takes traffic: ``GET /v1/health/ready``, and its drain."""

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
    kg_warmed: int
    kg_pending: int


class Readiness:
    def __init__(self) -> None:
        self.state: State = "starting"
        self._coordinator = None
        self._follow: asyncio.Task | None = None
        self._signal = False

    def open(self, coordinator=None, warm: asyncio.Task | None = None, deadline: float = 240.0) -> None:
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
