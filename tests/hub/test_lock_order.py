"""Heartbeats, records of spend and new runs never deadlock: the deadlocks the hub's log showed (``UPDATE runs SET
spend_at``, the lease extend of a heartbeat, ``INSERT INTO runs``, waiting on a tuple of ``workers`` or of ``runs``),
replayed with two transactions at once on the statements the hub runs. Every path locks ``workers`` before ``runs``,
runs in the order of their ids, FOR NO KEY UPDATE (which an INSERT that points at the row does not wait for), and a
record of spend holds one run at a time."""

import asyncio
from datetime import timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import column, func, select, table
from sqlalchemy.ext.asyncio import create_async_engine

from evo_agents.hub import spend_store
from evo_agents.hub.server.runs.repository.retry import next_attempt
from evo_agents.hub.server.runs.service import claims, reports
from evo_agents.hub.server.security import Principal
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_runs import add_worker, claim, client, dispatched, hub, moved, set_run  # noqa: F401 (fixtures)

LEASE = timedelta(minutes=5)
ACTIVITY = table("pg_stat_activity", column("wait_event_type"), column("datname"))
WAITING = (
    select(func.count())
    .select_from(ACTIVITY)
    .where(ACTIVITY.c.wait_event_type == "Lock", ACTIVITY.c.datname == func.current_database())
)


@pytest.fixture
def held(client, hub, hub_db):  # noqa: F811
    """A worker of two slots running steps 2 and 4 (in this order of ids), and step 5's run, pinned to the worker and
    cancelled, whose next attempt a retry would insert: (worker, its token id, [first, second], cancelled)."""
    worker = add_worker(client, hub["owner"], "lock-mac", slots=2)
    first, second = (run["id"] for run in dispatched(client, hub["owner"], [2, 4]))
    for run_id, session in (
        (first, "0199a3c1-0000-7000-8000-0000000000d1"),
        (second, "0199a3c1-0000-7000-8000-0000000000d2"),
    ):
        assert claim(client, worker)["id"] == run_id
        moved(client, worker, run_id, "running", session_id=session)
    cancelled = dispatched(client, hub["owner"], [5])[0]["id"]
    set_run(hub_db, cancelled, state="cancelled", pinned_worker_id=worker["id"], finished_at=func.now())
    return worker, [first, second], cancelled


async def _engine(db):
    return create_async_engine(db.dsn.replace("postgresql://", "postgresql+psycopg://", 1), pool_size=4)


async def _until_one_waits(engine) -> None:
    """Until a transaction of this database waits on a lock, for at most 10 seconds."""
    for _ in range(200):
        async with engine.connect() as conn:
            if (await conn.execute(WAITING)).scalar_one():
                return
        await asyncio.sleep(0.05)
    raise AssertionError("no transaction came to wait on a lock")


async def _timeouts(conn) -> None:
    # a lock never granted fails the test, not hangs it
    await conn.execute(select(func.set_config("lock_timeout", "20s", True)))


async def _heartbeat(engine, token_id: int, run_ids: list[int]) -> list[int]:
    """What a heartbeat locks, in its order: the worker's row (``worker_of`` and its health), then its runs' leases."""
    user = Principal(user_id=0, login="lock-mac", admin=False, token_id=token_id, kind="WORKER", token_hash="")
    async with engine.begin() as conn:
        await _timeouts(conn)
        worker_id = (await claims.worker_of(conn, user)).id
        w = tables.workers
        await conn.execute(select(w.c.health).where(w.c.id == worker_id).with_for_update(key_share=True))
        return sorted(row.id for row in await conn.execute(reports._extend(worker_id, run_ids, LEASE)))


def test_a_retry_inserted_by_a_holder_of_a_run_does_not_deadlock_with_the_heartbeat_of_the_worker_it_pins(
    held,
    client,
    hub_db,  # noqa: F811
):
    """INSERT INTO runs, waiting on a tuple of ``workers``: a transaction that holds run ``first`` (a state report)
    inserts a run pinned to the worker while the worker's heartbeat, its row locked, waits on ``first``."""
    worker, (first, second), cancelled = held

    async def go():
        engine = await _engine(hub_db)
        try:
            holds = asyncio.Event()

            async def report_then_retry():
                async with engine.begin() as conn:
                    await _timeouts(conn)
                    await reports._reported_run(conn, first, worker["id"])
                    holds.set()
                    await _until_one_waits(engine)  # the heartbeat, on ``first``
                    return (await conn.execute(next_attempt(cancelled))).scalar_one()

            async def heartbeat():
                await holds.wait()
                return await _heartbeat(engine, worker["token_id"], [second, first])

            return await asyncio.gather(report_then_retry(), heartbeat())
        finally:
            await engine.dispose()

    retry, extended = client.portal.call(go)
    assert extended == [first, second]
    r = tables.runs
    assert sql(hub_db, select(r.c.parent_run_id, r.c.pinned_worker_id).where(r.c.id == retry)) == [
        (cancelled, worker["id"])
    ]


def test_a_record_of_spend_holds_one_run_at_a_time_so_a_heartbeat_extends_the_others(
    held,
    client,
    hub_db,
    monkeypatch,  # noqa: F811
):
    """UPDATE runs SET spend_at against the lease extend: while the record of pending spend is on run ``first``, the
    heartbeat waits on ``first`` alone, holds no run the record needs next, and ends before the record reaches
    ``second``."""
    worker, (first, second), _ = held
    for run_id in (first, second):
        set_run(hub_db, run_id, spend_at=None)  # as a run no record reached yet
    record, record_one, order = spend_store.record, spend_store._record_pending, []

    async def go():
        engine = await _engine(hub_db)
        try:
            on_first, beaten = asyncio.Event(), asyncio.Event()

            async def slow_record(conn, run_id):
                if run_id == first:
                    on_first.set()
                    await _until_one_waits(engine)  # the heartbeat, on ``first``
                order.append(run_id)
                return await record(conn, run_id)

            async def later_record_one(conn, run_id):
                # Before its transaction locks ``second``, which the heartbeat extends after ``first``: the heartbeat
                # holds no lock this one needs, and ends while the job holds no run at all.
                if run_id == second:
                    await asyncio.wait_for(beaten.wait(), 20)
                return await record_one(conn, run_id)

            monkeypatch.setattr(spend_store, "record", slow_record)
            monkeypatch.setattr(spend_store, "_record_pending", later_record_one)

            async def heartbeat():
                await asyncio.wait_for(on_first.wait(), 20)
                extended = await _heartbeat(engine, worker["token_id"], [second, first])
                order.append("heartbeat")
                beaten.set()
                return extended

            return await asyncio.gather(spend_store.record_pending(engine), heartbeat())
        finally:
            await engine.dispose()

    pending, extended = client.portal.call(go)
    assert extended == [first, second]
    assert order.index(first) < order.index("heartbeat") < order.index(second)
    r = tables.runs
    assert sql(hub_db, select(r.c.id).where(r.c.id.in_([first, second]), r.c.spend_at.is_(None))) == []
    assert pending["recorded"] >= 2
