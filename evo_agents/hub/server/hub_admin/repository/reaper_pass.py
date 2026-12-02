"""When the reaper last passed, for ``/v1/health`` (``evo_agents.hub.server.hub_admin.routes.health``): the end of the
newest job hub.recover_runs (``runs.service.reaper.recover_runs``) that succeeded, read from procrastinate's tables, and
whether the hub's worker ever queued that job.

A job that failed or still runs is no pass: a reaper that raises on every pass, or hangs, ends no run past its timeout
and no lost run, and the health check says so. The newest succeeded job is looked for among the last LOOKBACK_JOBS jobs
only, so a reaper that failed for days costs the check no scan of the whole queue: the pass it finds none of is older
than any limit the check compares it with.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from sqlalchemy import Text, cast, column, func, select, table
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub import jobs

LOOKBACK_JOBS = 50_000  # the newest jobs of every task the newest pass is looked for in: about a day of them

# procrastinate's tables, which the hub reads here and never writes: the columns this check uses
_jobs = table("procrastinate_jobs", column("id"), column("task_name"), column("status"))
_events = table("procrastinate_events", column("job_id"), column("at"))
_periodic = table("procrastinate_periodic_defers", column("task_name"))


async def last_pass(engine: AsyncEngine, timeout: float) -> tuple[datetime | None, bool]:
    """(when the newest pass of the reaper ended, None when none is found; whether the hub's worker ever queued the
    reaper's job), within ``timeout`` seconds for the connection and the queries together."""

    async def query() -> tuple[datetime | None, bool]:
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
        ended = select(func.max(_events.c.at)).where(_events.c.job_id == succeeded)
        queued = select(select(_periodic.c.task_name).where(_periodic.c.task_name == jobs.RECOVER_RUNS).exists())
        async with engine.begin() as conn:
            await conn.execute(select(func.set_config("statement_timeout", f"{int(timeout * 1000)}ms", True)))
            at = (await conn.execute(ended)).scalar_one_or_none()
            ever = bool((await conn.execute(queued)).scalar_one())
        return at, ever

    return await asyncio.wait_for(query(), timeout=timeout + 1)
