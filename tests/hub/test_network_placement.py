from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from evo_agents.hub.server.runs.service import networks as run_networks
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_project_networks import admin_of_project
from tests.hub.test_runs import (  # noqa: F401  (fixtures)
    PROJECT,
    add_worker,
    beat,
    claim,
    client,
    control,
    dispatch,
    hub,
    plan_body,
)

VPN, LAN, DC = "lumen-vpn", "northwind-lan", "northwind-dc"
TARGETS = {VPN: ["git.northwind.test:443"], LAN: ["10.20.0.5:5432"], DC: ["dc.northwind.test:22"]}
REACH = "reach"


def declare(client, headers, *names: str, default=()) -> None:
    for name in names:
        body = {"targets": TARGETS[name], "default": name in default}
        response = client.put(f"/v1/projects/{PROJECT}/networks/{name}", json=body, headers=headers)
        assert response.status_code == 200, response.text


def reaches(client, worker: dict, *names: str) -> dict:
    asked = beat(client, worker).get("networks") or []
    now = datetime.now(UTC).isoformat()
    reports = []
    for network in asked:
        status = "green" if network["name"] in names else "red"
        targets = [
            {"target": t, "status": status, "error": None if status == "green" else "timeout"}
            for t in network["targets"]
        ]
        error = None if status == "green" else "timeout"
        reports.append({**network, "status": status, "error": error, "probed_at": now, "targets": targets})
    return beat(client, worker, networks=reports)


def put_plan(client, headers, body: dict, plan_id: str = REACH):
    return client.put(
        f"/v1/projects/{PROJECT}/plans/{plan_id}", json={"body": {**body, "id": plan_id}}, headers=headers
    )


def network_plan(steps: dict[int, list[str]], **extra) -> dict:
    body = plan_body()
    for step in body["steps"]:
        if step["id"] in steps:
            step["networks"] = steps[step["id"]]
    return {**body, **extra}


def selector(client, run_id: int) -> list[str]:
    r = tables.runs
    return sql(live.database_of(client), select(r.c.selector).where(r.c.id == run_id))[0][0]


def nets(client, run_id: int) -> list[str]:
    return [label for label in selector(client, run_id) if label.startswith("net=")]


def plan_run(client, headers, plan_id: str = REACH):
    return client.post(f"/v1/projects/{PROJECT}/plan-runs", json={"plan_id": plan_id}, headers=headers)


def step_runs(client, headers, steps, plan_id: str = REACH) -> list[dict]:
    response = dispatch(client, headers, steps, plan_id=plan_id)
    assert response.status_code == 201, response.text
    return response.json()


def test_plan_run_asks_networks_of_pending_steps(client, hub):
    admin = admin_of_project(client, hub)
    refused = put_plan(client, admin, network_plan({2: [LAN]}, networks=[VPN]))
    assert refused.status_code == 422, "a network the project lacks"
    assert LAN in refused.text and VPN in refused.text and "nothing was written" in refused.text.lower()

    declare(client, admin, VPN, LAN, DC)
    assert put_plan(client, admin, network_plan({1: [DC], 2: [LAN]}, networks=[VPN])).status_code == 200
    made = plan_run(client, admin)
    assert made.status_code == 201, made.text
    assert made.json()["kind"] == "plan"
    assert nets(client, made.json()["id"]) == [f"net={VPN}", f"net={LAN}"], "step 1 is done: not its network"


def test_step_run_asks_its_step_networks(client, hub):
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN, LAN)
    assert put_plan(client, admin, network_plan({2: [LAN]}, networks=[VPN])).status_code == 200
    second, fourth = step_runs(client, admin, [2, 4])
    assert nets(client, second["id"]) == [f"net={LAN}"]
    assert nets(client, fourth["id"]) == [], "a step that names none asks none"
    assert selector(client, fourth["id"]) == [f"pool=agent-{PROJECT}"], "placed as before"


def test_default_network_applies_to_every_run_kind(client, hub, hub_db):
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN, LAN, default=[VPN])
    (step,) = step_runs(client, admin, [4], plan_id="rollout")
    assert nets(client, step["id"]) == [f"net={VPN}"]

    project_id = sql(hub_db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0][0]
    url = make_url(live.database_of(client).dsn).set(drivername="postgresql+psycopg")

    async def ask(kind: str) -> list[str]:
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                values = await run_networks.asked(conn, {"project_id": project_id, "kind": kind, "selector": ["gpu"]})
        finally:
            await engine.dispose()
        return values["selector"]

    for kind in ("chat", "task", "author", "triage", "curator", "kg"):
        assert asyncio.run(ask(kind)) == ["gpu", f"net={VPN}"], kind


def test_worker_labels_apply_outside_loop(client, hub):
    admin = admin_of_project(client, hub)
    assert put_plan(client, admin, network_plan({}, worker_labels=["prod-ssh"])).status_code == 200
    (step,) = step_runs(client, admin, [4])
    assert "prod-ssh" in selector(client, step["id"])
    assert control(client, admin, step["id"], "cancel").status_code == 200
    made = plan_run(client, admin)
    assert made.status_code == 201, made.text
    assert "prod-ssh" in selector(client, made.json()["id"])


def test_a_run_of_the_pool_waits_for_a_node_with_its_worker_labels(client, hub, hub_db):
    admin = admin_of_project(client, hub)
    assert put_plan(client, admin, network_plan({}, worker_labels=["prod-ssh"])).status_code == 200
    plain = add_worker(client, admin, "lumen-plain")
    (run,) = step_runs(client, admin, [4])
    assert claim(client, plain) is None, "a node of the pool without prod-ssh never takes it"
    labelled = add_worker(client, admin, "lumen-ssh")
    w = tables.workers
    sql(hub_db, update(w).values(labels=["prod-ssh"]).where(w.c.id == labelled["id"]))
    assert claim(client, labelled)["id"] == run["id"]


def test_run_waits_queued_without_reaching_node(client, hub):
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN)
    assert put_plan(client, admin, network_plan({4: [VPN]})).status_code == 200
    node = add_worker(client, admin, "lumen-a")
    reaches(client, node)
    (run,) = step_runs(client, admin, [4])
    assert claim(client, node) is None, "a worker without net=lumen-vpn never takes it"
    assert client.get(f"/v1/projects/{PROJECT}/runs/{run['id']}", headers=admin).json()["state"] == "queued"

    reaches(client, node, VPN)
    assert claim(client, node)["id"] == run["id"]


def test_queue_reason_names_network(client, hub):
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN, LAN)
    assert put_plan(client, admin, network_plan({4: [VPN, LAN]})).status_code == 200
    node = add_worker(client, admin, "lumen-a")
    reaches(client, node, LAN)
    (run,) = step_runs(client, admin, [4])
    assert VPN in run["warning"] and "no ready node" in run["warning"]
    assert f"network {LAN} (net={LAN}) is reached by lumen-a" in run["warning"]

    shown = client.get(f"/v1/projects/{PROJECT}/runs/{run['id']}", headers=admin).json()
    assert shown["network_wait"] == [{"network": VPN, "nodes": []}, {"network": LAN, "nodes": ["lumen-a"]}]
    found = client.get(f"/v1/projects/{PROJECT}/runs/{run['id']}/rerun-candidates", headers=admin).json()
    assert VPN in found["diagnosis"]

    from evo_agents.hub.cli.run.describe import _network_wait

    assert _network_wait(shown["network_wait"]).splitlines() == [
        f"net={VPN}: no ready node reaches it",
        f"net={LAN}: reached by lumen-a",
    ]


def test_one_notice_per_network_outage(client, hub, hub_db):
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN)
    assert put_plan(client, admin, network_plan({4: [VPN], 5: [VPN]})).status_code == 200
    node = add_worker(client, admin, "lumen-a")
    n = tables.notifications

    def notices() -> list[dict]:
        query = select(n.c.details).where(n.c.notice_kind == run_networks.NETWORK_NOTICE).order_by(n.c.id)
        return [row[0] for row in sql(hub_db, query)]

    first, second = step_runs(client, admin, [4, 5])
    assert [d["network"] for d in notices()] == [VPN], "one notice for the outage, not one a run"
    assert notices()[0]["pool"] == f"agent-{PROJECT}"

    reaches(client, node, VPN)
    assert claim(client, node)["id"] == first["id"]
    assert control(client, admin, second["id"], "cancel").status_code == 200
    (third,) = step_runs(client, admin, [5])
    assert len(notices()) == 1

    reaches(client, node)
    assert control(client, admin, third["id"], "cancel").status_code == 200
    step_runs(client, admin, [5])
    assert len(notices()) == 2


def test_plan_splits_into_step_runs_when_no_node_covers_all(client, hub):
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN, LAN)
    assert put_plan(client, admin, network_plan({4: [VPN], 5: [LAN]})).status_code == 200
    vpn_node, lan_node = add_worker(client, admin, "lumen-a"), add_worker(client, admin, "lumen-b")
    reaches(client, vpn_node, VPN)
    reaches(client, lan_node, VPN, LAN)
    whole = plan_run(client, admin)
    assert whole.status_code == 201, whole.text
    assert whole.json()["kind"] == "plan"
    assert control(client, admin, whole.json()["id"], "cancel").status_code == 200

    reaches(client, lan_node, LAN)
    split = plan_run(client, admin)
    assert split.status_code == 201, split.text
    assert split.json()["kind"] == "step" and "queued a run of each step ready" in split.json()["warning"]
    r = tables.runs
    query = select(r.c.id, r.c.step_key, r.c.kind).where(r.c.plan_id == REACH, r.c.state == "queued").order_by(r.c.id)
    queued = sql(live.database_of(client), query)
    assert [(key, kind) for _, key, kind in queued] == [("2", "step"), ("4", "step"), ("5", "step")]
    by_step = {key: nets(client, run_id) for run_id, key, _ in queued}
    assert by_step == {"2": [], "4": [f"net={VPN}"], "5": [f"net={LAN}"]}
    assert claim(client, vpn_node)["step_key"] in ("2", "4")


def split_reach(client, hub, body: dict) -> dict:
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN, LAN)
    assert put_plan(client, admin, body).status_code == 200
    vpn_node, lan_node = add_worker(client, admin, "lumen-a"), add_worker(client, admin, "lumen-b")
    reaches(client, vpn_node, VPN)
    reaches(client, lan_node, LAN)
    return admin


MERGE_STEP = "merge the pull request via `evo-agents worker merge-check`"


def test_a_split_plan_holds_back_a_step_that_uses_merge_check(client, hub):
    body = network_plan({4: [VPN], 5: [LAN]})
    body["steps"][1]["what"] = MERGE_STEP
    admin = split_reach(client, hub, body)
    split = plan_run(client, admin)
    assert split.status_code == 201, split.text
    db = live.database_of(client)
    r, e = tables.runs, tables.run_events
    query = select(r.c.id, r.c.step_key, r.c.kind).where(r.c.plan_id == REACH, r.c.state == "queued").order_by(r.c.id)
    queued = sql(db, query)
    assert [(key, kind) for _, key, kind in queued] == [("4", "step"), ("5", "step")]
    texts = [row[0].get("text", "") for row in sql(db, select(e.c.body).where(e.c.run_id == queued[0][0]))]
    assert any("Step 2 uses `evo-agents worker merge-check`" in text for text in texts)


def test_a_split_plan_whose_ready_steps_all_use_merge_check_is_refused(client, hub):
    body = network_plan({4: [VPN], 5: [LAN]})
    for step in body["steps"]:
        step["what"] = MERGE_STEP
    admin = split_reach(client, hub, body)
    refused = plan_run(client, admin)
    assert refused.status_code == 409, refused.text
    message = refused.json()["message"]
    assert "use `evo-agents worker merge-check`" in message and message.endswith("nothing was dispatched")
    r = tables.runs
    assert sql(live.database_of(client), select(r.c.id).where(r.c.plan_id == REACH)) == []
