"""The queries of the merge checks (merge_checks, schema 0187), and of the runs and the waits they read."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.merge.models.check import FAILED, JUDGING, PASSED
from evo_agents.hub.tables import core as tables


async def row_of(conn: AsyncConnection, check_id: int, *, lock: bool = False):
    m = tables.merge_checks
    query = select(m).where(m.c.id == check_id)
    return (await conn.execute(query.with_for_update() if lock else query)).one_or_none()


async def fresh_row(conn: AsyncConnection, check_id: int):
    m = tables.merge_checks
    return (await conn.execute(select(m).where(m.c.id == check_id))).one()


async def judged_check(conn: AsyncConnection, run_id: int, *, lock: bool = False):
    m = tables.merge_checks
    query = select(m).where(m.c.judge_run_id == run_id)
    return (await conn.execute(query.with_for_update() if lock else query)).one_or_none()


async def set_row(conn: AsyncConnection, check_id: int, **values) -> None:
    m = tables.merge_checks
    await conn.execute(update(m).values(**values, updated_at=func.now()).where(m.c.id == check_id))


async def of_pull(conn: AsyncConnection, project_id: int, repo: str, number: int, *, lock: bool = False):
    m = tables.merge_checks
    query = select(m).where(m.c.project_id == project_id, m.c.repo == repo, m.c.number == number)
    return (await conn.execute(query.with_for_update() if lock else query)).one_or_none()


async def insert_check(conn: AsyncConnection, values: dict) -> int:
    m = tables.merge_checks
    return (await conn.execute(insert(m).values(values).returning(m.c.id))).scalar_one()


async def judging_ids(conn: AsyncConnection) -> list[int]:
    m = tables.merge_checks
    return list((await conn.execute(select(m.c.id).where(m.c.state == JUDGING).order_by(m.c.id))).scalars().all())


async def passed_since(conn: AsyncConnection, since: datetime) -> list:
    m = tables.merge_checks
    query = select(m).where(m.c.state == PASSED, m.c.created_at >= since).order_by(m.c.id)
    return [row for row in await conn.execute(query) if "merged" not in (row.verdict or {})]


async def settled_since(conn: AsyncConnection, since: datetime) -> list:
    m = tables.merge_checks
    query = select(m).where(m.c.state.in_((PASSED, FAILED)), m.c.updated_at >= since).order_by(m.c.id)
    return list(await conn.execute(query))


async def run_model(conn: AsyncConnection, run_id: int):
    r = tables.runs
    return (await conn.execute(select(r.c.model).where(r.c.id == run_id))).scalar_one_or_none()


async def run_project(conn: AsyncConnection, run_id: int) -> int:
    r = tables.runs
    return (await conn.execute(select(r.c.project_id).where(r.c.id == run_id))).scalar_one()


async def run_end(conn: AsyncConnection, run_id: int):
    r = tables.runs
    query = select(r.c.state, r.c.failure_cause, r.c.error).where(r.c.id == run_id)
    return (await conn.execute(query)).one_or_none()


async def wait_of(conn: AsyncConnection, decision_id: int):
    d = tables.decisions
    query = select(d.c.run_id, d.c.state, d.c.wake_at).where(d.c.id == decision_id)
    return (await conn.execute(query)).one_or_none()


async def decision_plan(conn: AsyncConnection, decision_id: int):
    d = tables.decisions
    return (await conn.execute(select(d.c.plan_id).where(d.c.id == decision_id))).scalar_one_or_none()
