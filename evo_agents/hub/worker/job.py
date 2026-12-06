"""A job of the hub's worker as a class (name, queue, cron, lock, ``run``), registered on the procrastinate App.
A periodic job takes the queueing lock of its name, so at most one waits; ``locked`` keeps two from running at once.
``ShutdownRetry`` queues once more a job its worker's stop cancelled, unless ``retried_at_shutdown`` is False."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from procrastinate import App, JobContext, exceptions
from procrastinate.retry import BaseRetryStrategy, RetryDecision
from psycopg_pool import AsyncConnectionPool

from evo_agents.hub import jobs
from evo_agents.hub.blobs.core import BlobStore
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.db import make_engine

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from procrastinate.jobs import Job as QueuedJob
    from procrastinate.tasks import Task
    from sqlalchemy.ext.asyncio import AsyncEngine

    from evo_agents.hub.server.credentials.models.sealing import Sealer
    from evo_agents.hub.server.forge.client.github_app import GitHubApp


@dataclass(frozen=True)
class HubContext:
    config: HubConfig
    pool: AsyncConnectionPool
    blobs: BlobStore
    data_dir: Path
    sealer: Sealer | None = None
    github_app: GitHubApp | None = None
    engine: AsyncEngine | None = None
    curator_app: GitHubApp | None = None
    release_pass: Callable[[AsyncEngine, GitHubApp | None], Awaitable[dict]] | None = None
    loop_tick: Callable[..., Awaitable[dict]] | None = None
    memory_upkeep: Callable[[AsyncEngine, BlobStore, Path], Awaitable[dict]] | None = None
    entity_key: Callable[..., Awaitable[tuple[dict, str | None]]] | None = None
    hub_turn: Callable[..., Awaitable[dict]] | None = None
    cron_pass: Callable[[AsyncEngine], Awaitable[dict]] | None = None
    srs_proofs: Callable[..., Awaitable[dict]] | None = None

    def __post_init__(self):
        if self.engine is None:
            object.__setattr__(self, "engine", make_engine(self.pool))


def hub(context: JobContext) -> HubContext:
    return context.additional_context["hub"]


def hub_engine(context: JobContext) -> AsyncEngine:
    engine = hub(context).engine
    assert engine is not None
    return engine


class ShutdownRetry(BaseRetryStrategy):
    def get_retry_decision(self, *, exception: BaseException, job: QueuedJob) -> RetryDecision | None:
        stopped = isinstance(exception, (asyncio.CancelledError, exceptions.JobAborted))
        return RetryDecision() if stopped and job.attempts == 0 else None


class Job:
    name: ClassVar[str]
    queue: ClassVar[str] = jobs.DEFAULT_QUEUE
    cron: ClassVar[str | None] = None
    locked: ClassVar[bool] = False
    retried_at_shutdown: ClassVar[bool] = True

    async def run(self, context: JobContext, *args: Any, **kwargs: Any) -> dict | None:
        raise NotImplementedError

    def register(self, app: App) -> Task:
        task = app.task(
            name=self.name,
            pass_context=True,
            queue=self.queue,
            lock=self.name if self.locked else None,
            queueing_lock=self.name if self.cron else None,
            retry=ShutdownRetry() if self.retried_at_shutdown else False,
        )(self.run)
        if self.cron is not None:
            app.periodic(cron=self.cron)(task)  # pyright: ignore[reportArgumentType]
        return task
