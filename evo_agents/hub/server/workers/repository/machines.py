"""The SQL of machine samples: recent pressures and one machine's samples over a range."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import BigInteger, any_, delete, func, literal, select, true, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import machines
from evo_agents.hub.tables import core as tables


async def now(conn: AsyncConnection) -> datetime:
    return (await conn.execute(select(func.now()))).scalar_one()


def _of(logins) -> object:
    s, users = tables.machine_samples, tables.users
    return s.c.owner_id.in_(select(users.c.id).where(users.c.login.in_(sorted(logins))))


async def pressures(
    conn: AsyncConnection, owners: dict[str, set[str]], at: datetime
) -> dict[str, list[machines.Sample]]:
    s = tables.machine_samples
    since = at - machines.CPU_SATURATED_FOR - timedelta(minutes=1)
    found: dict[str, list[machines.Sample]] = {key: [] for key in owners}
    for key, logins in owners.items():
        query = (
            select(s.c.minute, func.max(s.c.pressure_pct))
            .where(s.c.machine == key, _of(logins), s.c.minute >= since)
            .group_by(s.c.minute)
        )
        found[key] = [machines.Sample(minute, pressure) for minute, pressure in await conn.execute(query)]
    return found


def _bucket(minute, minutes: int):
    seconds = minutes * 60
    return func.to_timestamp(func.floor(func.extract("epoch", minute) / seconds) * seconds)


async def buckets(conn: AsyncConnection, key: str, logins: set[str], since: datetime, minutes: int) -> list[dict]:
    s = tables.machine_samples
    at = _bucket(s.c.minute, minutes).label("at")
    mine = (s.c.machine == key, _of(logins), s.c.minute >= since)
    figures = (
        select(
            at,
            func.count(func.distinct(s.c.minute)).label("minutes"),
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
    workers = select(at, func.count(func.distinct(ids.c.id))).select_from(s.join(ids, true())).where(*mine).group_by(at)
    counts = dict((await conn.execute(workers)).all())
    return [{**row._mapping, "workers": counts.get(row.at, 0)} for row in await conn.execute(figures)]


async def heartbeat_minutes(
    conn: AsyncConnection, key: str, logins: set[str], since: datetime, worker: int | None = None
) -> tuple[list[datetime], datetime | None]:
    s = tables.machine_samples
    mine = [s.c.machine == key, _of(logins)]
    if worker is not None:
        mine.append(literal(worker, BigInteger) == any_(s.c.worker_ids))
    first = (await conn.execute(select(func.min(s.c.minute)).where(*mine))).scalar_one()
    found = await conn.execute(select(s.c.minute).where(*mine, s.c.minute >= since).distinct())
    return list(found.scalars()), first


async def owner_ids(conn: AsyncConnection, logins: set[str]) -> dict[str, int]:
    users = tables.users
    found = select(users.c.login, users.c.id).where(users.c.login.in_(sorted(logins)))
    return dict((await conn.execute(found)).all())


async def settle_stops(
    conn: AsyncConnection,
    present: set[tuple[str, int]],
    stopping: set[tuple[str, int]],
    now: datetime,
    stable: timedelta,
) -> list[tuple[str, int, str]]:
    stops = tables.machine_stops
    pair = tuple_(stops.c.machine, stops.c.owner_id)
    if not present:
        await conn.execute(delete(stops))
        return []
    await conn.execute(delete(stops).where(pair.not_in(sorted(present))))
    if stopping:
        await conn.execute(update(stops).where(pair.in_(sorted(stopping))).values(healthy_since=None))
    healthy = pair.not_in(sorted(stopping)) if stopping else true()
    await conn.execute(update(stops).where(healthy, stops.c.healthy_since.is_(None)).values(healthy_since=now))
    closed = delete(stops).where(healthy, stops.c.healthy_since <= now - stable)
    found = await conn.execute(closed.returning(stops.c.machine, stops.c.owner_id, stops.c.state))
    return [(machine, owner_id, state) for machine, owner_id, state in found]


async def open_stops(conn: AsyncConnection, opening: list[dict], at: datetime) -> set[tuple[str, int]]:
    if not opening:
        return set()
    stops = tables.machine_stops
    rows = [{**row, "opened_at": at} for row in opening]
    opened = pg_insert(stops).values(rows).on_conflict_do_nothing().returning(stops.c.machine, stops.c.owner_id)
    return {(machine, owner_id) for machine, owner_id in await conn.execute(opened)}


async def muted(conn: AsyncConnection, user_ids: set[int], notice_kind: str) -> set[int]:
    m = tables.notification_mutes
    found = select(m.c.user_id).where(m.c.user_id.in_(sorted(user_ids)), m.c.notice_kind == notice_kind)
    return set((await conn.execute(found)).scalars())
