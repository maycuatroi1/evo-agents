"""What the live view of a run's browser reads: whether the viewer's web session is fresh, the run viewed with who
dispatched it, whether it waits on a login, and the worker of a token with the run it would attach to."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.browser.models import view as models
from evo_agents.hub.tables import core as tables


async def fresh(conn: AsyncConnection, token_id: int, max_age: timedelta) -> bool:
    tokens = tables.tokens
    query = select(tokens.c.created_at > func.now() - max_age).where(tokens.c.id == token_id)
    return bool((await conn.execute(query)).scalar_one_or_none())


async def viewed_run(conn: AsyncConnection, run_id: int, project_id: int):
    runs_, users = tables.runs, tables.users
    query = (
        select(
            runs_.c.dispatched_by,
            users.c.login.label("owner"),
            runs_.c.state,
            runs_.c.browser,
            runs_.c.worker_id,
            runs_.c.plan_id,
            runs_.c.step_key,
        )
        .select_from(runs_.join(users, users.c.id == runs_.c.dispatched_by))
        .where(runs_.c.id == run_id, runs_.c.project_id == project_id)
    )
    return (await conn.execute(query)).one()


async def login_open(conn: AsyncConnection, run_id: int) -> bool:
    decisions = tables.decisions
    query = select(
        exists().where(
            decisions.c.run_id == run_id, decisions.c.state == "open", decisions.c.category == models.LOGIN_CATEGORY
        )
    )
    return bool((await conn.execute(query)).scalar())


async def worker_and_run(conn: AsyncConnection, token_id: int, run_id: int):
    runs_ = tables.runs
    workers = tables.workers
    holding = select(workers.c.id, workers.c.name, workers.c.revoked_at).where(workers.c.token_id == token_id)
    worker = (await conn.execute(holding)).one_or_none()
    held = select(runs_.c.worker_id, runs_.c.state, runs_.c.browser).where(runs_.c.id == run_id)
    return worker, (await conn.execute(held)).one_or_none()
