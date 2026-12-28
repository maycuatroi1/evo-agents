"""When the reaper last passed, for /v1/health, read from procrastinate's tables."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import Text, cast, column, func, select, table
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import jobs

LOOKBACK_JOBS = 50_000

_jobs = table("procrastinate_jobs", column("id"), column("task_name"), column("status"))
_events = table("procrastinate_events", column("job_id"), column("at"))
_periodic = table("procrastinate_periodic_defers", column("task_name"))


def _ended():
    newest = select(func.max(_jobs.c.id)).scalar_subquery()
    succeeded = (
        select(_jobs.c.id)
        .where(
            _jobs.c.task_name == jobs.RECOVER_RUNS,
            cast(_jobs.c.status, Text) == "succeeded",  # procrastinate's enum, read as text
            _jobs.c.id > newest - LOOKBACK_JOBS,
        )
        .order_by(_jobs.c.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return select(func.max(_events.c.at)).where(_events.c.job_id == succeeded)


async def last_pass(engine: AsyncEngine, timeout: float) -> tuple[datetime | None, bool]:

    async def query() -> tuple[datetime | None, bool]:
        ended = _ended()
        queued = select(select(_periodic.c.task_name).where(_periodic.c.task_name == jobs.RECOVER_RUNS).exists())
        async with engine.begin() as conn:
            await conn.execute(select(func.set_config("statement_timeout", f"{int(timeout * 1000)}ms", True)))
            at = (await conn.execute(ended)).scalar_one_or_none()
            ever = bool((await conn.execute(queued)).scalar_one())
        return at, ever

    return await asyncio.wait_for(query(), timeout=timeout + 1)


async def silent_for(conn: AsyncConnection) -> timedelta | None:
    return (await conn.execute(select(func.now() - _ended().scalar_subquery()))).scalar_one_or_none()
