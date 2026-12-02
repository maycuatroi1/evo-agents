"""The notice machine_stopped (plan worker-machine-health, criterion a5): the job hub.machine_notices tells the owner of
a machine's workers once a stop, when the machine takes no run (``evo_agents.hub.server.workers.service.machine_notices``)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update  # noqa: E402
from sqlalchemy.dialects.postgresql import insert as pg_insert  # noqa: E402

from evo_agents.hub import jobs
from evo_agents.hub.tables import core as tables
from evo_agents.hub.worker import queue  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_machines import FIRST, SECOND, user_id  # noqa: E402
from tests.hub.test_runs import OWNER, add_worker, beat, client, hub  # noqa: E402, F401 (fixtures)

LOW = {"disk": {"free_gb": 2.0, "free_pct": 1.0, "reserve_gb": 10.0}}
FINE = {"disk": {"free_gb": 200.0, "free_pct": 60.0, "reserve_gb": 10.0}}


def sweep(client) -> dict:  # noqa: F811
    found = SimpleNamespace(engine=client.app.state.engine, config=client.app.state.config)
    context = SimpleNamespace(additional_context={"hub": found})
    return client.portal.call(queue.tasks[jobs.MACHINE_NOTICES].func, context)


def notices(db) -> list:
    n = tables.notifications
    query = select(n.c.user_id, n.c.title, n.c.details, n.c.link).where(n.c.notice_kind == "machine_stopped")
    return sql(db, query.order_by(n.c.id))


def silent_for(db, worker: dict, ago: timedelta) -> None:
    w = tables.workers
    sql(db, update(w).where(w.c.id == worker["id"]).values(last_heartbeat_at=func.now() - ago))


def test_disk_low_sends_one_notice_per_machine(client, hub, hub_db):  # noqa: F811
    first = add_worker(client, hub["owner"], "first")
    second = add_worker(client, hub["owner"], "second")
    fine = add_worker(client, hub["owner"], "fine")
    beat(client, first, machine=FIRST, health=LOW)
    beat(client, second, machine=FIRST, health=LOW)
    beat(client, fine, machine=SECOND, health=FINE)

    assert sweep(client)["sent"] == 1
    ((owner, title, details, link),) = notices(hub_db)
    assert owner == user_id(hub_db, OWNER) and title
    assert (details["machine"], details["state"]) == (FIRST, "no_runs_disk")
    assert details["worker_ids"] == sorted([first["id"], second["id"]])
    assert (details["free_gb"], details["reserve_gb"]) == (2.0, 10.0)
    assert link == f"/workers/machines/{FIRST}"

    assert sweep(client)["sent"] == 0 and len(notices(hub_db)) == 1, "once a stop, however many passes"

    for worker in (first, second):
        beat(client, worker, health=FINE)
    assert sweep(client)["ended"] == 1 and len(notices(hub_db)) == 1, "no notice when the stop ends"
    beat(client, first, health=LOW)
    assert sweep(client)["sent"] == 1 and len(notices(hub_db)) == 2, "the next stop is told again"

    beat(client, first, health=FINE)
    sweep(client)
    sql(hub_db, insert(tables.notification_mutes).values(user_id=user_id(hub_db, OWNER), notice_kind="machine_stopped"))
    beat(client, first, health=LOW)
    assert sweep(client) == {"opened": 1, "sent": 0, "ended": 0}, "a member who turned the kind off gets none"


def test_offline_past_15_minutes_sends_notice(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "away")
    beat(client, worker, machine=FIRST, health=FINE)

    silent_for(hub_db, worker, timedelta(minutes=6))
    assert sweep(client)["sent"] == 0, "offline, not yet for 15 minutes"
    silent_for(hub_db, worker, timedelta(minutes=16))
    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(hub_db)
    assert (details["machine"], details["state"], details["worker_ids"]) == (FIRST, "offline", [worker["id"]])
    assert details["last_heartbeat_at"]

    silent_for(hub_db, worker, timedelta(days=8))
    assert sweep(client) == {"opened": 0, "sent": 0, "ended": 0}, "offline_long goes on with the same stop"


def test_low_soon_and_cpu_send_none(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "busy")
    soon = {"disk": {"free_gb": 14.0, "free_pct": 5.0, "reserve_gb": 10.0}}
    ((now,),) = sql(hub_db, select(func.now()))  # the hub's clock, which the hold of memory is read against
    memory = {
        "total_mb": 8000,
        "available_mb": 500,
        "held": True,
        "held_since": (now - timedelta(minutes=9)).isoformat(),
    }
    beat(client, worker, machine=FIRST, health={**soon, "memory": memory})
    s = tables.machine_samples
    for minute in range(17):
        at = func.date_trunc("minute", func.now() - timedelta(minutes=minute))
        row = {
            "machine": FIRST,
            "owner_id": user_id(hub_db, OWNER),
            "minute": at,
            "heartbeats": 1,
            "pressure_pct": 90.0,
        }
        added = pg_insert(s).values(**row, worker_ids=[worker["id"]])
        sql(hub_db, added.on_conflict_do_update(constraint="machine_samples_pkey", set_={"pressure_pct": 90.0}))
    (machine,) = client.get("/v1/machines", headers=hub["owner"]).json()["machines"]
    assert machine["states"] == ["disk_low_soon", "cpu_saturated"]

    assert sweep(client)["sent"] == 0 and notices(hub_db) == []

    memory["held_since"] = (now - timedelta(minutes=11)).isoformat()
    beat(client, worker, health={**soon, "memory": memory})
    assert sweep(client)["sent"] == 1, "held back for want of memory for 10 minutes stops the machine"
    assert notices(hub_db)[0][2]["state"] == "held_memory"
