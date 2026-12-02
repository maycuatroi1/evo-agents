"""The streams of server-sent events open in this api process: a run's (``RunStreams``), and what a subclass streams on
another channel (``chats.service.events.ChatStreams``, ``systems.routes.traces.TraceStreams``), each woken by its
channel's notifications on the process's one LISTEN."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from evo_agents.hub.server.listen import Listener
from evo_agents.hub.server.runs.service.state import EVENTS_CHANNEL


class Wakeup:
    """What one stream waits on: set by a notification of its run, cleared when the stream looks again."""

    def __init__(self):
        self._event = asyncio.Event()

    def set(self) -> None:
        self._event.set()

    async def wait(self, timeout: float) -> None:
        """Return once set, or after ``timeout`` seconds; cleared either way before the stream reads again, so a
        notification after this moment wakes the next wait."""
        try:
            await asyncio.wait_for(self._event.wait(), timeout)
        except TimeoutError:
            pass
        self._event.clear()


class RunStreams:
    """The streams open in this api process, by run, woken by EVENTS_CHANNEL on the process's one LISTEN; on another
    ``channel``, the streams of what that channel's notifications name by id (``chats.service.events.ChatStreams``)."""

    def __init__(self, listener: Listener, channel: str = EVENTS_CHANNEL):
        self._listener = listener
        self._waiting: dict[int, set[Wakeup]] = {}
        listener.on(channel, self._notified)

    def start(self) -> None:
        self._listener.start()

    def _notified(self, payload: str | None) -> None:
        if payload is None:  # connected again: every stream looks
            targets = [wakeup for group in self._waiting.values() for wakeup in group]
        elif payload.isdigit():
            targets = list(self._waiting.get(int(payload), ()))
        else:
            return
        for wakeup in targets:
            wakeup.set()

    @contextmanager
    def subscribe(self, run_id: int) -> Iterator[Wakeup]:
        wakeup = Wakeup()
        self._waiting.setdefault(run_id, set()).add(wakeup)
        try:
            yield wakeup
        finally:
            group = self._waiting.get(run_id, set())
            group.discard(wakeup)
            if not group:
                self._waiting.pop(run_id, None)

    def open_streams(self) -> int:
        return sum(len(group) for group in self._waiting.values())
