from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from evo_agents.hub import machines
from evo_agents.hub.machines import Sample, WorkerFacts
from tests.hub import pg

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
FIRST = "m-0123456789abcdef"
SECOND = "m-fedcba9876543210"
FIGURES = {
    "cpu": {"cores": 8, "load1": 2.0, "load5": 4.0, "load15": 3.0, "pressure_pct": 12.5},
    "memory": {"total_mb": 16000, "available_mb": 4000, "room_mb": 3000, "stall_pct": 1.5, "held": False},
    "disk": {"free_gb": 120.0, "free_pct": 40.0, "total_gb": 300.0},
}


def facts(id: int = 1, status: str = "online", ago=timedelta(seconds=30), **changes) -> WorkerFacts:  # noqa: A002
    fields = {"drained": status == "draining", "ready": True, "held_runs": 0, "health": None, **changes}
    return WorkerFacts(id=id, status=status, last_heartbeat_at=None if ago is None else NOW - ago, **fields)


def pressures(pct: float, minutes: int = 16) -> list[Sample]:
    start = NOW.replace(second=0) - timedelta(minutes=minutes)
    return [Sample(start + timedelta(minutes=n), pct) for n in range(minutes + 1)]


def disk(free_gb: float, reserve_gb: float = 10.0) -> dict:
    return {"disk": {"free_gb": free_gb, "free_pct": 5.0, "reserve_gb": reserve_gb}}


def held(since) -> dict:
    return {"memory": {"total_mb": 8000, "available_mb": 500, "held": True, "held_since": (NOW - since).isoformat()}}


def test_states_follow_thresholds_and_order():
    states = machines.states
    assert states([facts(ago=None)], [], NOW).states == ["never_connected"]
    assert states([facts()], [], NOW).states == []
    assert states([facts(held_runs=1)], [], NOW).states == ["busy"]

    long = states([facts(status="offline", ago=timedelta(days=7))], [], NOW)
    assert (long.states, long.needs_you) == (["offline_long"], ["offline_long"])
    fresh = states([facts(status="offline", ago=timedelta(minutes=6))], [], NOW)
    assert (fresh.states, fresh.needs_you) == (["offline"], [])
    stale = states([facts(status="offline", ago=timedelta(minutes=15)), facts(2, "offline", None)], [], NOW)
    assert (stale.states, stale.needs_you) == (["offline"], ["offline"])
    one_up = states([facts(status="offline", ago=timedelta(hours=1)), facts(2)], [], NOW)
    assert one_up.states == []

    assert states([facts(health=disk(5.0))], [], NOW).states == ["no_runs_disk"]
    assert states([facts(health=disk(14.0))], [], NOW).states == ["disk_low_soon"]
    assert states([facts(health=disk(15.0))], [], NOW).states == []
    assert states([facts(health=held(timedelta(minutes=10)))], [], NOW).states == ["held_memory"]
    assert states([facts(health=held(timedelta(minutes=9)))], [], NOW).states == []
    assert states([facts(ready=False)], [], NOW).states == ["not_ready"]
    assert states([facts(status="draining", ready=False)], [], NOW).states == ["draining"]

    assert states([facts()], pressures(50.0), NOW).states == ["cpu_saturated"]
    assert states([facts()], pressures(50.0, minutes=10), NOW).states == []
    dipped = pressures(80.0)
    dipped[5] = Sample(dipped[5].minute, 30.0)
    assert states([facts()], dipped, NOW).states == []

    every = states(
        [facts(health={**disk(5.0), **held(timedelta(hours=1))}, ready=False, held_runs=1), facts(2, "draining")],
        pressures(90.0),
        NOW,
    )
    assert every.states == ["no_runs_disk", "held_memory", "not_ready", "cpu_saturated", "busy"]
    assert every.needs_you == ["no_runs_disk", "held_memory", "not_ready"]
    assert every.states == [state for state in machines.STATES if state in every.states]
    drained = states([facts(status="draining"), facts(2, "draining", held_runs=1)], [], NOW)
    assert (drained.states, drained.needs_you) == (["draining", "busy"], [])


def test_stuck_names_workers_whose_daemon_cannot_update_itself():
    assert (
        machines.stuck(facts(self_update={"state": "unsupported", "reason": "editable"})) == "self_update_unsupported"
    )
    assert machines.stuck(facts(self_update={"state": "waiting", "error": "no tag"})) == "self_update_failed"
    assert machines.stuck(facts(self_update={"state": "current", "error": "an old one"})) is None
    assert machines.stuck(facts()) is None


def test_figures_of_a_sample():
    assert machines.sample_figures(FIGURES) == {
        "cpu_pct": 50.0,
        "load1": 2.0,
        "pressure_pct": 12.5,
        "memory_used_pct": 75.0,
        "stall_pct": 1.5,
        "disk_free_gb": 120.0,
    }
    assert set(machines.sample_figures(None).values()) == {None}
    assert machines.cpu_pct({"cores": 2, "load5": 9.0}) == 100.0


def test_heartbeat_counts_minutes_bars_and_gaps():
    until = NOW.replace(second=0)
    first = until - timedelta(hours=2)
    seen = [first + timedelta(minutes=n) for n in range(120) if n not in (30, 31, 32, 90)]
    beat = machines.heartbeat(seen, first, NOW + timedelta(seconds=40))
    end = until + timedelta(minutes=1)
    assert (beat.since, beat.until) == (end - timedelta(hours=24), end)
    assert (beat.received, beat.missed, beat.gap_count) == (116, 4, 2)
    assert machines.heartbeat([*seen, until], first, NOW).received == 117
    assert len(beat.bars) == 96 and all(bar["received"] + bar["missed"] <= 15 for bar in beat.bars)
    assert beat.bars[0] == {"at": beat.since, "received": 0, "missed": 0}
    assert beat.gaps == [
        {"start": first + timedelta(minutes=30), "minutes": 3},
        {"start": first + timedelta(minutes=90), "minutes": 1},
    ]
    never = machines.heartbeat([], None, NOW)
    assert (never.received, never.missed, never.gaps) == (0, 0, [])
    silent = machines.heartbeat([], NOW - timedelta(days=3), NOW)
    assert (silent.missed, silent.gap_count, silent.gaps[0]["minutes"]) == (1439, 1, 1439)


if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update  # noqa: E402

from evo_agents.hub import jobs  # noqa: E402
from evo_agents.hub.tables import core as tables  # noqa: E402
from evo_agents.hub.worker import queue  # noqa: E402
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_runs import HOST, OTHER, OWNER, add_worker, beat, client, hub  # noqa: E402, F401 (fixtures)


def user_id(db, login: str) -> int:
    ((found,),) = sql(db, select(tables.users.c.id).where(tables.users.c.login == login))
    return found


def samples(db, key: str, owner: str = OWNER) -> list:
    s = tables.machine_samples
    query = select(s.c.minute, s.c.heartbeats, s.c.worker_ids, s.c.cpu_pct, s.c.disk_free_gb).where(
        s.c.machine == key, s.c.owner_id == user_id(db, owner)
    )
    return sql(db, query.order_by(s.c.minute))


def listed(client, headers) -> dict:  # noqa: F811
    response = client.get("/v1/machines", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def put_samples(db, key: str, *ago: timedelta, worker_ids=(1,), cpu_pct: float = 40.0, owner: str = OWNER) -> None:
    s = tables.machine_samples
    owner_id = user_id(db, owner)
    for each in ago:
        minute = func.date_trunc("minute", func.now() - each)
        row = {"machine": key, "owner_id": owner_id, "minute": minute, "heartbeats": 2, "worker_ids": list(worker_ids)}
        row["cpu_pct"] = cpu_pct
        sql(db, insert(s).values(**row, disk_free_gb=100.0))


def test_one_sample_per_machine_minute(client, hub, hub_db):  # noqa: F811
    first = add_worker(client, hub["owner"], "first")
    second = add_worker(client, hub["owner"], "second")
    assert samples(hub_db, HOST["hostname"]), "a daemon that sends no machine is sampled by its hostname"

    for _ in range(2):
        beat(client, first, machine=FIRST, health=FIGURES)
        beat(client, second, machine=FIRST)
    rows = samples(hub_db, FIRST)
    assert 1 <= len(rows) <= 2, "one row a minute, however many heartbeats (two when a minute turned)"
    assert sum(beats for _, beats, *_ in rows) == 4
    assert {worker for _, _, ids, *_ in rows for worker in ids} == {first["id"], second["id"]}
    assert all(len(ids) == len(set(ids)) for _, _, ids, *_ in rows)
    assert tuple(rows[-1][3:]) == (50.0, 120.0), "a heartbeat without figures keeps them"

    beat(client, first, health=FIGURES)
    (machine,) = listed(client, hub["owner"])["machines"]
    assert (machine["key"], machine["hostname"], machine["worker_counts"]["total"]) == (FIRST, HOST["hostname"], 2)
    assert machine["cpu"]["pct"] == 50.0 and machine["memory"]["used_pct"] == 75.0
    assert machine["disk"]["total_gb"] == 300.0 and machine["disk"]["band"] == "ok"
    w = tables.workers
    assert sql(hub_db, select(w.c.machine).order_by(w.c.id)) == [(FIRST,), (FIRST,)]


def test_visitor_sees_only_machines_of_listed_workers(client, hub, hub_db):  # noqa: F811
    mine = add_worker(client, hub["owner"], "mine")
    theirs = add_worker(client, hub["other"], "theirs")
    beat(client, mine, machine=FIRST)
    beat(client, theirs, machine=SECOND)

    assert [m["key"] for m in listed(client, hub["owner"])["machines"]] == [FIRST]
    assert [m["key"] for m in listed(client, hub["other"])["machines"]] == [SECOND]
    assert sorted(m["key"] for m in listed(client, hub["admin"])["machines"]) == [FIRST, SECOND]
    assert listed(client, hub["stranger"]) == {"machines": [], "needs_you": {"machines": [], "workers": []}}

    assert client.get(f"/v1/machines/{FIRST}", headers=hub["other"]).status_code == 404
    assert client.get(f"/v1/machines/{FIRST}", headers=hub["admin"]).status_code == 200
    shown = client.get(f"/v1/machines/{FIRST}", headers=hub["owner"]).json()
    assert [w["id"] for w in shown["workers"]] == [mine["id"]]
    assert client.get("/v1/machines").status_code == 401

    assert client.post(f"/v1/workers/{theirs['id']}/revoke", headers=hub["other"]).status_code == 200
    assert listed(client, hub["other"])["machines"] == [], "a revoked worker is no machine's"


def detail(client, key: str, headers) -> dict:  # noqa: F811
    response = client.get(f"/v1/machines/{key}", params={"range": "7d"}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_members_on_one_hostname_see_only_their_own_samples(client, hub, hub_db):  # noqa: F811
    mine = add_worker(client, hub["owner"], "mine")
    theirs = add_worker(client, hub["other"], "theirs")
    key = HOST["hostname"]
    assert {w for _, _, ids, *_ in samples(hub_db, key) for w in ids} == {mine["id"]}
    assert {w for _, _, ids, *_ in samples(hub_db, key, OTHER) for w in ids} == {theirs["id"]}
    put_samples(hub_db, key, timedelta(hours=2), cpu_pct=90.0, owner=OTHER)

    for headers, worker in ((hub["owner"], mine), (hub["other"], theirs)):
        (machine,) = listed(client, headers)["machines"]
        assert (machine["key"], machine["worker_counts"]["total"]) == (key, 1)
        shown = detail(client, key, headers)
        assert [w["id"] for w in shown["workers"]] == [worker["id"]]
        assert sum(b["workers"] for b in shown["samples"]) >= 1
    assert all(b["cpu_pct_max"] != 90.0 for b in detail(client, key, hub["owner"])["samples"])
    assert any(b["cpu_pct_max"] == 90.0 for b in detail(client, key, hub["other"])["samples"])
    assert sorted(m["owners"] for m in listed(client, hub["admin"])["machines"]) == [[OWNER, OTHER]]


def test_forged_machine_key_neither_reads_nor_pollutes_samples(client, hub, hub_db):  # noqa: F811
    mine = add_worker(client, hub["owner"], "mine")
    forger = add_worker(client, hub["other"], "forger")
    beat(client, mine, machine=FIRST, health=FIGURES)
    put_samples(hub_db, FIRST, timedelta(hours=1), cpu_pct=77.0)
    beat(client, forger, machine=FIRST, health={"cpu": {"cores": 1, "load5": 1.0}})

    assert all(forger["id"] not in ids for _, _, ids, *_ in samples(hub_db, FIRST))
    assert all(cpu != 100.0 for *_, cpu, _ in samples(hub_db, FIRST)), "the forger's figures stay out of mine"
    forged = detail(client, FIRST, hub["other"])
    assert [w["id"] for w in forged["workers"]] == [forger["id"]]
    assert all(b["cpu_pct_max"] not in (50.0, 77.0) for b in forged["samples"]), "nor read mine"
    assert any(b["cpu_pct_max"] == 77.0 for b in detail(client, FIRST, hub["owner"])["samples"])


def test_prune_drops_samples_past_retention(client, hub, hub_db):  # noqa: F811
    put_samples(hub_db, FIRST, timedelta(days=8), timedelta(days=7, minutes=5), timedelta(days=6), timedelta(0))
    state = client.app.state
    assert state.config.worker_sample_days == 7
    found = SimpleNamespace(engine=state.engine, config=state.config)
    context = SimpleNamespace(additional_context={"hub": found})
    done = client.portal.call(queue.tasks[jobs.PRUNE_MACHINE_SAMPLES].func, context)
    assert done == {"deleted": 2, "days": 7}
    assert len(samples(hub_db, FIRST)) == 2


def test_machine_range_returns_samples(client, hub, hub_db):  # noqa: F811
    worker = add_worker(client, hub["owner"], "sampled")
    beat(client, worker, machine=FIRST)
    put_samples(hub_db, FIRST, timedelta(hours=3), timedelta(minutes=30), worker_ids=(worker["id"], 99))
    put_samples(hub_db, FIRST, timedelta(days=2), cpu_pct=90.0)

    def shown(span: str | None) -> dict:
        params = {} if span is None else {"range": span}
        response = client.get(f"/v1/machines/{FIRST}", params=params, headers=hub["owner"])
        assert response.status_code == 200, response.text
        return response.json()

    hour = shown("1h")
    assert (hour["range"], hour["bucket_minutes"]) == ("1h", 1)
    old = [bucket for bucket in hour["samples"] if bucket["cpu_pct"] == 40.0]
    assert len(old) == 1 and (old[0]["minutes"], old[0]["heartbeats"], old[0]["workers"]) == (1, 2, 2)
    assert all(datetime.fromisoformat(b["at"]).minute % 1 == 0 for b in hour["samples"])

    day = shown(None)
    assert (day["range"], day["bucket_minutes"]) == ("24h", 5)
    assert len([b for b in day["samples"] if b["cpu_pct"] == 40.0]) == 2
    assert all(datetime.fromisoformat(b["at"]).minute % 5 == 0 for b in day["samples"])

    week = shown("7d")
    assert week["bucket_minutes"] == 30 and max(b["cpu_pct_max"] or 0 for b in week["samples"]) == 90.0
    assert [d["workers"] for d in week["daemons"]] == [1]
    assert client.get(f"/v1/machines/{FIRST}?range=2d", headers=hub["owner"]).status_code == 422


def test_machine_heartbeat_comes_from_recorded_minutes(client, hub, hub_db):  # noqa: F811
    one = add_worker(client, hub["owner"], "one")
    two = add_worker(client, hub["owner"], "two")
    disk = {"free_gb": 28.0, "free_pct": 5.8, "reserve_gb": 20.0, "engine_gb": 81.4, "engine_unused_gb": 47.1}
    beat(client, one, machine=FIRST, health={"disk": disk})
    beat(client, two, machine=FIRST)
    put_samples(hub_db, FIRST, timedelta(minutes=10), timedelta(minutes=8), worker_ids=(one["id"],))
    put_samples(hub_db, FIRST, timedelta(minutes=5), worker_ids=(two["id"],))

    def heartbeat(**query) -> dict:
        response = client.get(f"/v1/machines/{FIRST}", params={"range": "1h", **query}, headers=hub["owner"])
        assert response.status_code == 200, response.text
        return response.json()

    found = heartbeat()
    assert found["disk"]["engine_unused_gb"] == 47.1 and found["disk"]["engine_gb"] == 81.4
    beat_of = found["heartbeat"]
    assert len(beat_of["bars"]) == 96 and beat_of["received"] == 4
    assert beat_of["missed"] >= 6 and beat_of["gaps"][0]["minutes"] == 1
    assert heartbeat(worker=two["id"])["heartbeat"]["received"] == 2
    other = add_worker(client, hub["owner"], "elsewhere")
    beat(client, other, machine=SECOND)
    missing = client.get(f"/v1/machines/{FIRST}", params={"worker": other["id"]}, headers=hub["owner"])
    assert missing.status_code == 404


def test_needs_you_lists_machines_and_stuck_workers(client, hub, hub_db):  # noqa: F811
    full = add_worker(client, hub["owner"], "full")
    stuck = add_worker(client, hub["owner"], "stuck")
    fine = add_worker(client, hub["owner"], "fine")
    beat(client, full, machine=FIRST, health={"disk": {"free_gb": 2.0, "free_pct": 1.0, "reserve_gb": 10.0}})
    beat(client, stuck, machine=SECOND, self_update={"state": "unsupported", "reason": "an editable install"})
    beat(client, fine, machine="m-00000000000000ff", runs_held=())

    found = listed(client, hub["owner"])
    assert found["machines"][0]["key"] == FIRST and found["machines"][0]["needs_you"] is True
    assert found["machines"][0]["states"] == ["no_runs_disk"]
    assert found["needs_you"]["machines"] == [{"key": FIRST, "states": ["no_runs_disk"]}]
    assert found["needs_you"]["workers"] == [
        {"id": stuck["id"], "name": "stuck", "machine": SECOND, "reason": "self_update_unsupported"}
    ]
    assert {m["key"]: m["states"] for m in found["machines"]}[SECOND] == []


def silent(db, worker: dict, ago: timedelta) -> None:
    w = tables.workers
    sql(db, update(w).where(w.c.id == worker["id"]).values(last_heartbeat_at=func.now() - ago))


@pytest.mark.parametrize(("minutes", "listed_as_needing"), [(6, False), (16, True)])
def test_offline_machine_is_listed_as_needing_you_from_its_verdict(
    client,
    hub,
    hub_db,
    minutes,
    listed_as_needing,  # noqa: F811
):
    gone = add_worker(client, hub["owner"], "gone")
    beat(client, gone, machine=FIRST)
    silent(hub_db, gone, timedelta(minutes=minutes))

    found = listed(client, hub["owner"])
    (machine,) = found["machines"]
    assert machine["states"] == ["offline"] and machine["needs_you"] is listed_as_needing
    expected = [{"key": FIRST, "states": ["offline"]}] if listed_as_needing else []
    assert found["needs_you"]["machines"] == expected
