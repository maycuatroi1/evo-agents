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
from evo_agents.hub.server.workers.service import machine_notices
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

    sql(hub_db, insert(tables.notification_mutes).values(user_id=user_id(hub_db, OWNER), notice_kind="machine_stopped"))
    for worker in (first, second):
        beat(client, worker, health=FINE)
    assert sweep(client)["ended"] == 0
    stable(hub_db)
    assert sweep(client) == {"opened": 0, "sent": 0, "ended": 1}, "a member who turned the kind off gets none"
    assert len(notices(hub_db)) == 1


def stable(db) -> None:
    t = tables.machine_stops
    sql(db, update(t).where(t.c.healthy_since.is_not(None)).values(healthy_since=func.now() - timedelta(hours=2)))


def stops(db) -> list:
    s = tables.machine_stops
    return sql(db, select(s.c.machine, s.c.healthy_since).order_by(s.c.machine))


def test_flapping_machine_sends_one_notice_per_incident(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "flaps")
    beat(client, worker, machine=FIRST, health=LOW)
    assert sweep(client)["sent"] == 1

    for _ in range(3):
        beat(client, worker, health=FINE)
        assert sweep(client) == {"opened": 0, "sent": 0, "ended": 0}, "recovery not held long enough"
        ((_, since),) = stops(hub_db)
        assert since is not None
        beat(client, worker, health=LOW)
        assert sweep(client) == {"opened": 0, "sent": 0, "ended": 0}, "the same incident, no new notice"
        assert stops(hub_db)[0][1] is None

    assert len(notices(hub_db)) == 1


def test_recovery_sends_one_notice(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mends")
    beat(client, worker, machine=FIRST, health=LOW)
    sweep(client)

    beat(client, worker, health=FINE)
    sweep(client)
    stable(hub_db)
    assert sweep(client) == {"opened": 0, "sent": 1, "ended": 1}
    assert stops(hub_db) == []
    assert sweep(client)["sent"] == 0
    first, second = notices(hub_db)
    assert second[2]["state"] == "recovered" and second[2]["machine"] == FIRST
    assert "stop closed" in second[1] and first[1] != second[1]

    beat(client, worker, health=LOW)
    assert sweep(client)["sent"] == 1 and len(notices(hub_db)) == 3, "a new incident is told again"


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
    ((now,),) = sql(hub_db, select(func.now()))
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


def disk(free, reserve=20.0, **more) -> dict:
    return {"disk": {"free_gb": free, "free_pct": 10.0, "reserve_gb": reserve, **more}}


def notice_body(db) -> str:
    n = tables.notifications
    return sql(db, select(n.c.body).where(n.c.notice_kind == "machine_stopped").order_by(n.c.id))[0][0]


def member(id, health):
    return SimpleNamespace(id=id, status="idle", health=health, last_heartbeat_at=None, hostname="h")


@pytest.mark.parametrize(
    ("free", "blocked_by"), [(18.0, "reserve"), (20.0, "resume"), (23.0, "resume"), (24.9, "resume"), (25.0, None)]
)
def test_worker_held_by_its_resume_threshold_says_so(free, blocked_by):
    found = machine_notices.details(FIRST, [member(1, disk(free, 20.0, band="low", headroom_gb=5.0))], "no_runs_disk")
    assert found.get("blocked_by") == blocked_by
    if blocked_by:
        assert (found["free_gb"], found["reserve_gb"], found["resume_gb"]) == (free, 20.0, 25.0)
        assert found["blocked_workers"] == 1
    else:
        assert "free_gb" not in found and "blocked_workers" not in found


def test_defaults_give_the_resume_threshold_of_reserve_plus_headroom():
    bare = {"disk": {"free_gb": 22.0, "band": "low"}}
    found = machine_notices.details(FIRST, [member(1, bare)], "no_runs_disk")
    assert (found["reserve_gb"], found["resume_gb"], found["blocked_by"]) == (20.0, 25.0, "resume")
    share = machine_notices.details(FIRST, [member(1, disk(70.0, 100.0, band="low"))], "no_runs_disk")
    assert (share["resume_gb"], share["blocked_by"]) == (125.0, "reserve")


def test_headroom_zero_has_no_resume_zone():
    low = disk(20.0, 20.0, band="low", headroom_gb=0)
    assert "blocked_by" not in machine_notices.details(FIRST, [member(1, low)], "no_runs_disk")
    found = machine_notices.details(FIRST, [member(1, disk(19.0, 20.0, headroom_gb=0))], "no_runs_disk")
    assert (found["blocked_by"], found["resume_gb"]) == ("reserve", 20.0)


def test_hysteresis_worker_is_named_whatever_the_order_of_the_group():
    held = member(9, disk(23.0, 20.0, band="low", headroom_gb=5.0))
    free = member(4, disk(75.0, 10.0))
    for group in ([held, free], [free, held]):
        found = machine_notices.details(FIRST, group, "no_runs_disk")
        assert (found["blocked_worker_id"], found["blocked_workers"], found["free_gb"]) == (9, 1, 23.0)
        assert found["blocked_by"] == "resume"


def test_words_never_say_the_machine_takes_no_run_while_a_worker_is_free():
    held = member(9, disk(23.0, 20.0, band="low", headroom_gb=5.0))
    free = member(4, disk(75.0, 10.0))
    title, body = machine_notices.words(machine_notices.details(FIRST, [held, free], "no_runs_disk"))
    assert title == "1 of 2 live workers on machine h stopped taking runs"
    assert body.startswith("1 of the 2 live workers on machine h take no run") and "resume threshold" in body
    assert "Machine h takes no run" not in body
    title, body = machine_notices.words(machine_notices.details(FIRST, [held], "no_runs_disk"))
    assert title == "Machine h stopped taking runs" and body.startswith("Machine h takes no run")


def test_offline_peer_is_not_a_worker_that_takes_runs():
    held = member(9, disk(18.0, 20.0, band="low"))
    gone = SimpleNamespace(id=4, status="offline", health=disk(75.0, 10.0), last_heartbeat_at=None, hostname="h")
    found = machine_notices.details(FIRST, [held, gone], "no_runs_disk")
    assert (found["blocked_workers"], found["live_workers"]) == (1, 1)
    title, body = machine_notices.words(found)
    assert title == "Machine h stopped taking runs"
    assert body.startswith("Machine h takes no run") and "others" not in body


def test_offline_peer_does_not_join_the_count_of_live_workers():
    held = member(9, disk(18.0, 20.0, band="low"))
    free = member(4, disk(75.0, 10.0))
    gone = SimpleNamespace(id=7, status="offline", health=disk(75.0, 10.0), last_heartbeat_at=None, hostname="h")
    found = machine_notices.details(FIRST, [held, free, gone], "no_runs_disk")
    assert (found["blocked_workers"], found["live_workers"], len(found["worker_ids"])) == (1, 2, 3)
    title, _ = machine_notices.words(found)
    assert title == "1 of 2 live workers on machine h stopped taking runs"


def test_sweep_notice_for_a_worker_held_by_headroom(client, hub, hub_db):  # noqa: F811
    held = add_worker(client, hub["owner"], "held")
    free = add_worker(client, hub["owner"], "free")
    beat(client, held, machine=FIRST, health=disk(18.0, 20.0, headroom_gb=5.0))
    beat(client, held, health=disk(23.0, 20.0, headroom_gb=5.0))
    beat(client, free, machine=FIRST, health=disk(75.0, 10.0))
    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(hub_db)
    assert (details["free_gb"], details["reserve_gb"], details["resume_gb"]) == (23.0, 20.0, 25.0)
    assert (details["blocked_by"], details["blocked_workers"], details["blocked_worker_id"]) == (
        "resume",
        1,
        held["id"],
    )


def two_workers(client, hub, a_first: bool):
    names = ("a", "b") if a_first else ("b", "a")
    made = {name: add_worker(client, hub["owner"], name) for name in names}
    return made["a"], made["b"]


@pytest.mark.parametrize(("a_first", "key"), [(True, FIRST), (False, SECOND)])
def test_notice_names_the_figures_of_one_blocked_worker_in_either_order(client, hub, hub_db, a_first, key):  # noqa: F811
    a, b = two_workers(client, hub, a_first)
    beat(client, a, machine=key, health=disk(18.0, 20.0))
    beat(client, b, machine=key, health=disk(75.0, 10.0))
    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(hub_db)
    assert (details["free_gb"], details["reserve_gb"]) == (18.0, 20.0)
    assert (details["blocked_worker_id"], details["blocked_workers"]) == (a["id"], 1)
    assert (details["blocked_by"], details["resume_gb"]) == ("reserve", 25.0)
    assert details["worker_ids"] == sorted([a["id"], b["id"]])
    ((_, title, _, _), body) = notices(hub_db)[0], notice_body(hub_db)
    assert title == f"1 of 2 live workers on machine {details['hostname']} stopped taking runs"
    assert "1 of the 2 live workers" in body and "others may take runs" in body and "takes no run: " not in body


def test_least_headroom_then_lowest_id_among_blocked_workers(client, hub, hub_db):  # noqa: F811
    a, b, c = (add_worker(client, hub["owner"], name) for name in "abc")
    beat(client, a, machine=FIRST, health=disk(15.0, 20.0))
    beat(client, b, machine=FIRST, health=disk(2.0, 10.0))
    beat(client, c, machine=FIRST, health=disk(12.0, 20.0, headroom_gb=0))
    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(hub_db)
    assert (details["free_gb"], details["reserve_gb"], details["blocked_worker_id"]) == (2.0, 10.0, b["id"])
    assert details["blocked_workers"] == 3

    group = [
        SimpleNamespace(id=i, status="idle", health=disk(10.0, 20.0), last_heartbeat_at=None, hostname="h")
        for i in (9, 4)
    ]
    assert machine_notices.details(FIRST, group, "no_runs_disk")["blocked_worker_id"] == 4


def test_offline_worker_is_not_named(client, hub, hub_db):  # noqa: F811
    gone = add_worker(client, hub["owner"], "gone")
    live = add_worker(client, hub["owner"], "live")
    beat(client, gone, machine=FIRST, health=disk(1.0, 20.0))
    beat(client, live, machine=FIRST, health=disk(15.0, 20.0))
    silent_for(hub_db, gone, timedelta(minutes=20))
    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(hub_db)
    assert (details["free_gb"], details["blocked_worker_id"], details["blocked_workers"]) == (15.0, live["id"], 1)
    assert details["live_workers"] == 1


def test_one_blocked_worker_and_an_offline_peer_say_no_other_takes_runs(client, hub, hub_db):  # noqa: F811
    held = add_worker(client, hub["owner"], "held")
    gone = add_worker(client, hub["owner"], "gone")
    beat(client, held, machine=FIRST, health=disk(18.0, 20.0))
    beat(client, gone, machine=FIRST, health=disk(75.0, 10.0))
    silent_for(hub_db, gone, timedelta(minutes=31))
    assert sweep(client)["sent"] == 1
    ((_, title, details, _),) = notices(hub_db)
    host = details["hostname"]
    assert title == f"Machine {host} stopped taking runs"
    body = notice_body(hub_db)
    assert body.startswith(f"Machine {host} takes no run") and "others may take runs" not in body


def test_missing_reserve_uses_the_default_and_never_zero(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "bare")
    beat(client, worker, machine=FIRST, health={"disk": {"free_gb": 0.0, "free_pct": 0.0}})
    assert sweep(client)["sent"] == 1
    ((_, _, details, _),) = notices(hub_db)
    assert (details["free_gb"], details["reserve_gb"]) == (0.0, 20.0)


def test_worker_without_a_free_figure_is_not_blocked(client, hub, hub_db):  # noqa: F811
    group = [
        SimpleNamespace(
            id=1, status="idle", health={"disk": {"reserve_gb": 10.0}}, last_heartbeat_at=None, hostname="h"
        )
    ]
    found = machine_notices.details(FIRST, group, "no_runs_disk")
    assert "free_gb" not in found and "reserve_gb" not in found


def test_two_owners_on_one_machine_get_their_own_figures(client, hub, hub_db):  # noqa: F811
    mine = add_worker(client, hub["owner"], "mine")
    theirs = add_worker(client, hub["other"], "theirs")
    beat(client, mine, machine=FIRST, health=disk(18.0, 20.0))
    beat(client, theirs, machine=FIRST, health=disk(3.0, 20.0))
    assert sweep(client)["sent"] == 2
    by_owner = {owner: details for owner, _, details, _ in notices(hub_db)}
    assert by_owner[user_id(hub_db, OWNER)]["free_gb"] == 18.0
    assert by_owner[user_id(hub_db, "someone-else")]["free_gb"] == 3.0
    assert by_owner[user_id(hub_db, OWNER)]["worker_ids"] == [mine["id"]]


def test_recovered_notice_claims_no_runs_were_taken(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mends")
    beat(client, worker, machine=FIRST, health=LOW)
    sweep(client)
    beat(client, worker, health=FINE)
    sweep(client)
    stable(hub_db)
    sweep(client)
    n = tables.notifications
    (body,) = [
        r[0]
        for r in sql(
            hub_db, select(n.c.body).where(n.c.notice_kind == "machine_stopped").order_by(n.c.id.desc()).limit(1)
        )
    ]
    assert "closed the stop" in body and "60 minutes" in body and "no state that blocks runs" in body
    assert "taken" not in body and "takes runs" not in body
