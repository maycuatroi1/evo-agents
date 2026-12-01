"""The samples of machines a machines view reads (``tables.machine_samples``): the pressures of the last minutes, which
say whether a machine's CPU is saturated, and the samples of one machine over a range in buckets."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import machines, tables


async def now(conn: AsyncConnection) -> datetime:
    return (await conn.execute(select(func.now()))).scalar_one()


async def pressures(conn: AsyncConnection, keys: list[str], at: datetime) -> dict[str, list[machines.Sample]]:
    """The pressure of each minute of the machines ``keys`` since a minute before CPU_SATURATED_FOR ago."""
    s = tables.machine_samples
    since = at - machines.CPU_SATURATED_FOR - timedelta(minutes=1)
    found: dict[str, list[machines.Sample]] = {key: [] for key in keys}
    if not keys:
        return found
    query = select(s.c.machine, s.c.minute, s.c.pressure_pct).where(s.c.machine.in_(keys), s.c.minute >= since)
    for machine, minute, pressure in await conn.execute(query):
        found[machine].append(machines.Sample(minute, pressure))
    return found


def _bucket(minute, minutes: int):
    seconds = minutes * 60
    return func.to_timestamp(func.floor(func.extract("epoch", minute) / seconds) * seconds)


async def buckets(conn: AsyncConnection, key: str, since: datetime, minutes: int) -> list[dict]:
    """The samples of machine ``key`` since ``since`` in buckets of ``minutes`` minutes, oldest first, each with the
    number of distinct workers that sent a heartbeat in it."""
    s = tables.machine_samples
    at = _bucket(s.c.minute, minutes).label("at")
    mine = (s.c.machine == key, s.c.minute >= since)
    figures = (
        select(
            at,
            func.count().label("minutes"),
            func.sum(s.c.heartbeats).label("heartbeats"),
            func.avg(s.c.cpu_pct).label("cpu_pct"),
            func.max(s.c.cpu_pct).label("cpu_pct_max"),
            func.avg(s.c.pressure_pct).label("pressure_pct"),
            func.avg(s.c.memory_used_pct).label("memory_used_pct"),
            func.max(s.c.memory_used_pct).label("memory_used_pct_max"),
            func.max(s.c.stall_pct).label("stall_pct_max"),
            func.min(s.c.disk_free_gb).label("disk_free_gb_min"),
        )
        .where(*mine)
        .group_by(at)
        .order_by(at)
    )
    ids = func.unnest(s.c.worker_ids).table_valued("id").render_derived(name="ids")
    workers = select(at, func.count(func.distinct(ids.c.id))).select_from(s, ids).where(*mine).group_by(at)
    counts = dict((await conn.execute(workers)).all())
    return [{**row._mapping, "workers": counts.get(row.at, 0)} for row in await conn.execute(figures)]
