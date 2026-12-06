"""The limits and the refusal of the web terminal (``evo_agents.hub.server.runs.routes.terminal``), and what of a terminal session
the service reads and sets when it opens one."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Protocol

SESSION_MAX_AGE = timedelta(hours=12)
OPEN_STATES = ("leased", "running", "interactive")
WORKER_STATES = ("interactive",)


class Refusal(Exception):
    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


class Reserving(Protocol):
    def reserve(self, session) -> bool: ...


class TerminalSession(Protocol):
    @property
    def terminals(self) -> Reserving: ...

    user: Any
    run_id: int
    worker_id: int | None
    project_id: int | None
    target: str
