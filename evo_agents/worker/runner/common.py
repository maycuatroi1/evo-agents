"""The exceptions that end a run, or a step of one, and the helpers every part of a run uses."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Collection
from datetime import UTC, datetime

from evo_agents.hub.runs import remote_failures
from evo_agents.worker import gitops

log = logging.getLogger("evo_agents.worker")

HARD_STOP_TRIES = 3


class RunGone(Exception):
    pass


class ReportRefused(RunGone):
    def __init__(self, message: str, status: int | None):
        super().__init__(message)
        self.status = status


class Parked(Exception):
    pass


class RunFailed(Exception):
    def __init__(self, error: str, **fields):
        super().__init__(error)
        self.error = error
        self.fields = fields


class Stopped(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def now() -> datetime:
    return datetime.now(UTC)


def fetch_cause(exc: Exception) -> str:
    if isinstance(exc, gitops.GitRemoteUnavailable):
        return remote_failures.REMOTE_UNAVAILABLE
    return "credentials" if isinstance(exc, gitops.GitAuthError) else "checkout"


def push_cause(exc: Exception) -> str | None:
    if isinstance(exc, gitops.GitRemoteUnavailable):
        return remote_failures.REMOTE_UNAVAILABLE
    if isinstance(exc, gitops.GitAuthError):
        return "credentials"
    if isinstance(exc, gitops.GitIdentityError):
        return "environment"
    if gitops.rejected(exc):
        return "push_conflict"
    return "push_declined" if isinstance(exc, gitops.PushDeclined) else None


def commit_cause(exc: Exception) -> str | None:
    return "environment" if isinstance(exc, gitops.GitIdentityError) else None


def json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


async def wait_or(event: asyncio.Event, seconds: float) -> bool:
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(event.wait(), max(0.0, seconds))
    return event.is_set()


def asked_to_wait(error: BaseException) -> bool:
    return (getattr(error, "retry_after", None) or 0) > 0


async def pause_or_defer(stop: asyncio.Event, delay: float, asked: bool) -> bool:
    if asked and stop.is_set():
        return True
    return await wait_or(stop, delay) and asked


async def first_of(events: Collection[asyncio.Event], seconds: float) -> None:
    waits = {asyncio.create_task(event.wait()) for event in events}
    try:
        await asyncio.wait(waits, timeout=max(0.0, seconds), return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in waits:
            task.cancel()
