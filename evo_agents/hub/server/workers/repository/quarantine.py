"""The quarantine of a worker that loses runs, read off the runs table."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import remote_failures
from evo_agents.hub.tables import core as tables

QUARANTINE_LOSSES = 2
QUARANTINE_WINDOW_SECONDS = 3600
QUARANTINE_SECONDS = 1800
HUB_LOSS_WINDOW_SECONDS = 600
QUARANTINE_SCAN_RUNS = 200
LOST_CAUSE = "lease_lost"
REAPER_ERROR = "stopped extending the lease"
WINDOW = timedelta(seconds=QUARANTINE_WINDOW_SECONDS)
LASTS = timedelta(seconds=QUARANTINE_SECONDS)
HUB_WINDOW = timedelta(seconds=HUB_LOSS_WINDOW_SECONDS)
LOOK_BACK = LASTS + WINDOW + HUB_WINDOW
LEASE = timedelta(seconds=runs.LEASE_SECONDS)


@dataclass(frozen=True)
class Quarantine:
    until: datetime
    lost: int


@dataclass(frozen=True)
class Held:
    start: datetime
    end: datetime | None
    loss: bool


def loss(r):
    reaped = or_(r.c.failure_cause == LOST_CAUSE, r.c.error.contains(REAPER_ERROR, autoescape=True))
    workers = r.c.failure_cause.is_distinct_from(remote_failures.REMOTE_UNAVAILABLE)
    return or_(and_(r.c.state == "lost", workers), and_(r.c.state == "failed", reaped))


def _newest(since: datetime, *, losses_only: bool):
    r, w = tables.runs, tables.workers
    ended = func.coalesce(r.c.finished_at, func.now())
    started = func.coalesce(r.c.leased_at, r.c.started_at, r.c.finished_at)
    newest = (
        select(started.label("start"), r.c.finished_at.label("end"), loss(r).label("loss"), ended.label("ended"))
        .where(r.c.worker_id == w.c.id)
        .order_by(r.c.id.desc())
        .limit(QUARANTINE_SCAN_RUNS)
        .lateral("newest")
    )
    query = (
        select(w.c.id, newest.c.start, newest.c.end, newest.c.loss)
        .select_from(w.join(newest, true()))
        .where(newest.c.ended >= since, newest.c.start.is_not(None))
    )
    return query.where(newest.c.loss) if losses_only else query


async def _held(conn: AsyncConnection, query) -> dict[int, list[Held]]:
    found: dict[int, list[Held]] = {}
    for row in await conn.execute(query):
        found.setdefault(row.id, []).append(Held(row.start, row.end, bool(row.loss)))
    return found


def judge(held: dict[int, list[Held]], targets: Iterable[int], now: datetime) -> dict[int, Quarantine]:
    losses = {wid: sorted(h.end for h in runs_of if h.loss and h.end is not None) for wid, runs_of in held.items()}

    def hubs(t: datetime) -> bool:
        losers = {wid for wid, times in losses.items() if any(abs(x - t) <= HUB_WINDOW for x in times)}
        holders = {
            wid
            for wid, runs_of in held.items()
            if any(h.start <= t + HUB_WINDOW and (h.end or now) >= t - HUB_WINDOW for h in runs_of)
        }
        return len(losers) >= 2 and 2 * len(losers) > len(holders | losers)

    found: dict[int, Quarantine] = {}
    for wid in targets:
        counted = [t for t in losses.get(wid, []) if t >= now - LOOK_BACK + HUB_WINDOW and not hubs(t)]
        for i, t in enumerate(counted):
            within = [x for x in counted[: i + 1] if t - x <= WINDOW]
            if len(within) >= QUARANTINE_LOSSES and t + LASTS > now:
                found[wid] = Quarantine(t + LASTS, len(within))
    return found


async def quarantines(conn: AsyncConnection, worker_ids: Iterable[int]) -> dict[int, Quarantine]:
    ids = sorted(set(worker_ids))
    if not ids:
        return {}
    w = tables.workers
    now = (await conn.execute(select(func.now()))).scalar_one()
    since = now - LOOK_BACK
    own = await _held(conn, _newest(since, losses_only=True).where(w.c.id.in_(ids)))
    suspects = [wid for wid, found in own.items() if len(found) >= QUARANTINE_LOSSES]
    if not suspects:
        return {}
    lately = _newest(since, losses_only=False).where(w.c.last_heartbeat_at >= since - LEASE)
    return judge(await _held(conn, lately), suspects, now)


async def quarantine_of(conn: AsyncConnection, worker_id: int) -> Quarantine | None:
    return (await quarantines(conn, [worker_id])).get(worker_id)


async def lost_in_a_row(conn: AsyncConnection, run_id: int, worker_id: int) -> int:
    r = tables.runs
    count, current = 0, run_id
    while current is not None and count < runs.MAX_ATTEMPTS:
        row = (
            await conn.execute(select(r.c.parent_run_id, r.c.worker_id, loss(r).label("loss")).where(r.c.id == current))
        ).first()
        if row is None or row.worker_id != worker_id or not row.loss:
            break
        count, current = count + 1, row.parent_run_id
    return count
