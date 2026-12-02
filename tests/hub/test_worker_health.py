"""The health a worker's heartbeat reports (plan hub-steward, criterion a3): the hub keeps it on the worker, GET
/v1/workers shows it, and a change of its state writes one ``worker.health`` event into each project it serves. A worker
under its disk reserve is given no run (criterion a4)."""

from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import insert, select  # noqa: E402

from evo_agents.hub.server.runs.models.heartbeat import HeartbeatAnswer  # noqa: E402
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql  # noqa: E402
from tests.hub.test_decisions import fit_of  # noqa: E402
from tests.hub.test_plans import registration  # noqa: E402
from tests.hub.test_runs import PROJECT, add_worker, beat, claim, client, dispatched, hub  # noqa: E402, F401 (fixtures)

SECOND = "evo-agents-second"
HEALTHY = {"disk": {"free_gb": 120.5, "free_pct": 41.0}, "logins": {"claude-code": "ok", "codex": "unauthorized"}}


def events(db) -> list[tuple[int, dict]]:
    e, p = tables.hub_events, tables.projects
    query = (
        select(p.c.name, e.c.payload)
        .join(p, p.c.id == e.c.project_id)
        .where(e.c.kind == "worker.health")
        .order_by(e.c.id)
    )
    return sql(db, query)


def shown(client, headers, worker: dict) -> dict | None:  # noqa: F811
    (row,) = [row for row in client.get("/v1/workers", headers=headers).json() if row["id"] == worker["id"]]
    return row["health"]


def test_a_heartbeats_health_is_kept_shown_and_written_to_each_served_project_only_when_it_changes(
    client,  # noqa: F811
    hub,  # noqa: F811
    hub_db,
):
    assert client.put(f"/v1/projects/{SECOND}", json=registration(), headers=hub["admin"]).status_code == 200
    worker = add_worker(client, hub["owner"], "mac-mini")
    assert shown(client, hub["owner"], worker) is None and events(hub_db) == []  # an older daemon says nothing
    p = tables.projects
    second = sql(hub_db, select(p.c.id).where(p.c.name == SECOND))[0][0]
    sql(hub_db, insert(tables.worker_projects).values(worker_id=worker["id"], project_id=second))

    beat(client, worker, health=HEALTHY)
    assert shown(client, hub["owner"], worker) == {**HEALTHY, "disk": {**HEALTHY["disk"], "band": "ok"}}
    payload = {"v": 1, "worker_id": worker["id"], "disk": "ok", "disk_free_pct": 41.0, "logins": HEALTHY["logins"]}
    assert sorted(events(hub_db), key=lambda row: row[0]) == sorted([(PROJECT, payload), (SECOND, payload)])

    beat(client, worker, health={**HEALTHY, "disk": {"free_gb": 118.0, "free_pct": 40.2}})  # the same state
    beat(client, worker)  # a heartbeat without health writes none and keeps none
    assert len(events(hub_db)) == 2 and shown(client, hub["owner"], worker) is None

    beat(client, worker, health={"disk": {"free_gb": 4.0, "free_pct": 1.5}, "logins": {"claude-code": "ok"}})
    written = events(hub_db)[2:]
    assert [name for name, _ in sorted(written, key=lambda row: row[0])] == [PROJECT, SECOND]
    assert all(row["disk"] == "low" and row["logins"] == {"claude-code": "ok"} for _, row in written)
    assert all(set(row) == {"v", "worker_id", "disk", "disk_free_pct", "logins"} for _, row in events(hub_db))


def test_a_heartbeat_with_a_login_of_no_runtime_or_a_bad_disk_is_refused(client, hub):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    for health in (
        {"logins": {"no-such-runtime": "ok"}},
        {"logins": {"claude-code": "signed in as someone\n"}},
        {"disk": {"free_gb": -1, "free_pct": 10}},
        {"disk": {"free_gb": 1, "free_pct": 101}},
    ):
        body = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "free_slots": 1, "health": health}
        refused = client.post("/v1/worker/heartbeat", json=body, headers=worker["headers"])
        assert refused.status_code == 422, health


def test_a_worker_under_its_disk_reserve_is_given_no_run_which_waits_or_goes_to_another(
    client,  # noqa: F811
    hub,  # noqa: F811
    hub_db,
):
    low = add_worker(client, hub["owner"], "mac-mini")
    disk = {"free_gb": 4.0, "free_pct": 1.5, "engine_gb": 265.0, "engine_unused_gb": 143.0}  # under the hub's own 20
    beat(client, low, health={"disk": disk, "logins": {}})
    run = dispatched(client, hub["owner"], [2])[0]
    assert claim(client, low) is None, "the run waits instead of failing at its checkout"
    _, fit, reasons = fit_of(client, hub, run["id"], "mac-mini")
    assert fit is True and any("under its reserve of 20 GB" in reason for reason in reasons), reasons
    assert any("265 GB" in reason and "143 GB" in reason for reason in reasons), "it says what the engine holds"

    beat(client, low, health={"disk": {"free_gb": 30.0, "free_pct": 10.0, "reserve_gb": 50}, "logins": {}})
    other = add_worker(client, hub["owner"], "linux-box")
    beat(client, other, health={"disk": {"free_gb": 30.0, "free_pct": 10.0, "reserve_gb": 10}, "logins": {}})
    assert claim(client, low) is None, "a daemon's own reserve holds over the hub's"
    assert claim(client, other)["id"] == run["id"], "another worker over its reserve takes it"

    later = dispatched(client, hub["owner"], [4])[0]
    beat(client, low, health={"disk": {"free_gb": 60.0, "free_pct": 20.0, "reserve_gb": 50}, "logins": {}})
    assert claim(client, low) is None, "over the reserve, under its headroom of 12.5: still low"
    beat(client, low, health={"disk": {"free_gb": 63.0, "free_pct": 21.0, "reserve_gb": 50}, "logins": {}})
    assert claim(client, low)["id"] == later["id"], "once its daemon made room it takes runs again"


def test_free_disk_that_hovers_at_the_reserve_keeps_its_band_and_writes_no_event(
    client,  # noqa: F811
    hub,  # noqa: F811
    hub_db,
):
    worker = add_worker(client, hub["owner"], "mac-mini")

    def disk(free: float, **more) -> list[str]:
        health = {"disk": {"free_gb": free, "free_pct": 10.0, "reserve_gb": 20, **more}, "logins": {}}
        beat(client, worker, health=health)
        return [row["disk"] for _, row in events(hub_db)]

    assert disk(30.0) == ["ok"]
    assert disk(21.0) == ["ok"], "over the reserve, under its headroom: ok holds"
    assert disk(19.9) == ["ok", "low"]
    for free in (20.0, 21.07, 19.5, 20.5, 24.9):
        assert disk(free) == ["ok", "low"], f"{free} GB hovers at the line: low holds"
    assert shown(client, hub["owner"], worker)["disk"]["band"] == "low"
    assert disk(25.0) == ["ok", "low", "ok"], "ok again over the reserve and the headroom of 5"
    assert disk(19.0) == ["ok", "low", "ok", "low"]
    assert disk(22.0, headroom_gb=2) == ["ok", "low", "ok", "low", "ok"], "the headroom the daemon says wins"


def test_heartbeat_without_machine_figures_is_kept_as_before(client, hub, hub_db):  # noqa: F811
    """A daemon that sends no machine, CPU, memory or total disk (plan worker-machine-health, criterion a2): the hub
    takes its heartbeat, keeps its health as it did, answers with every field it did, and groups its worker by its
    hostname."""
    worker = add_worker(client, hub["owner"], "mac-mini")
    answer = beat(client, worker, health=HEALTHY)
    required = {name for name, field in HeartbeatAnswer.model_fields.items() if field.is_required()}
    assert required <= set(answer), "the answer keeps every field it gave"
    assert shown(client, hub["owner"], worker) == {**HEALTHY, "disk": {**HEALTHY["disk"], "band": "ok"}}
    w = tables.workers
    assert sql(hub_db, select(w.c.machine).where(w.c.id == worker["id"])) == [(None,)]
    (row,) = [row for row in client.get("/v1/workers", headers=hub["owner"]).json() if row["id"] == worker["id"]]
    assert row["machine"] == row["hostname"]


def test_unknown_health_keys_are_ignored(client, hub):  # noqa: F811
    """Keys of health this hub does not know, from a newer daemon, are dropped, not refused; a machine key of another
    form is refused."""
    worker = add_worker(client, hub["owner"], "mac-mini")
    cpu = {"cores": 4, "load1": 1.0, "load5": 1.0, "load15": 1.0, "pressure_pct": 3.0}
    health = {**HEALTHY, "gpu": {"count": 1}, "cpu": {**cpu, "steal_pct": 2.0}, "disk": {**HEALTHY["disk"], "io": 1}}
    beat(client, worker, machine="m-0123456789abcdef", health=health)
    kept = shown(client, hub["owner"], worker)
    assert set(kept) == {"disk", "logins", "cpu"} and kept["cpu"] == cpu and "io" not in kept["disk"]
    body = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "free_slots": 1, "runs": []}
    for machine in ("evo-host-1", "m-0123", "m-0123456789ABCDEF"):
        refused = client.post("/v1/worker/heartbeat", json={**body, "machine": machine}, headers=worker["headers"])
        assert refused.status_code == 422, machine
