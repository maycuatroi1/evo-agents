"""A run whose worker loses a network waits for it, and moves to another node when the wait lasts (plan
workers-know-their-networks, criterion a5).

`evo-agents worker wait --network NAME` opens a wait that parks the run; the reaper wakes it once the run's worker
reaches NAME again in a probe made after the wait, and the run resumes on that worker. Past an hour with its run
parked, another ready node of the pool that reaches NAME takes the work over: the run is cancelled with
network_unreachable and its next attempt queued unpinned with the same selector; with no such node the run keeps
waiting and its dispatcher hears of it once (``runs.service.run_waits.wake_network_waits``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select, update

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_decisions import SESSION
from tests.hub.test_network_placement import VPN, declare, network_plan, plan_run, put_plan
from tests.hub.test_project_networks import admin_of_project
from tests.hub.test_runs import (  # noqa: F401  (fixtures)
    add_worker,
    claim,
    client,
    hub,
    moved,
    recover,
)

REASON = "git.northwind.test:443 of lumen-vpn times out from this worker"


def probe(client, worker: dict, green: bool, at: datetime | None = None) -> None:
    """What the hub keeps of ``worker``'s latest probe of lumen-vpn, as its heartbeat would leave it."""
    at = at or datetime.now(UTC)
    kept = [{"name": VPN, "green": green, "probed_at": at.isoformat(), "error": None if green else "timeout"}]
    w = tables.workers
    sql(live.database_of(client), update(w).values(networks=kept).where(w.c.id == worker["id"]))


def run_row(client, run_id: int):
    r = tables.runs
    columns = (r.c.state, r.c.cancel_reason, r.c.pinned_worker_id, r.c.selector)
    found = sql(live.database_of(client), select(*columns).where(r.c.id == run_id))[0]
    return SimpleNamespace(**{column.name: value for column, value in zip(columns, found, strict=True)})


def wait_row(client, decision_id: int):
    d = tables.decisions
    state, text = sql(live.database_of(client), select(d.c.state, d.c.answer_text).where(d.c.id == decision_id))[0]
    return SimpleNamespace(state=state, text=text)


def waiting_on_network(client, hub, *names: str) -> tuple[dict, dict, list[dict]]:
    """A plan run whose step 4 needs lumen-vpn, claimed by the first node of ``names``, which then lost lumen-vpn and
    waits for it: the plan run, the wait and the nodes."""
    admin = admin_of_project(client, hub)
    declare(client, admin, VPN)
    assert put_plan(client, admin, network_plan({4: [VPN]})).status_code == 200
    nodes = [add_worker(client, admin, name) for name in names]
    for index, node in enumerate(nodes):
        probe(client, node, green=index == 0)
    made = plan_run(client, admin)
    assert made.status_code == 201, made.text
    run = made.json()
    assert claim(client, nodes[0])["id"] == run["id"]
    moved(client, nodes[0], run["id"], "running", session_id=SESSION)
    url = f"/v1/worker/runs/{run['id']}/waits"
    unknown = client.post(url, json={"reason": REASON, "network": "lumen-lan"}, headers=nodes[0]["headers"])
    assert unknown.status_code == 422, "a network the project lacks"
    response = client.post(url, json={"reason": REASON, "network": VPN}, headers=nodes[0]["headers"])
    assert response.status_code == 201, response.text
    wait = response.json()
    assert wait["waiting_on"]["kind"] == "event"
    assert wait["waiting_on"]["event"]["contains"] == [{"key": "network", "value": VPN}]
    probe(client, nodes[0], green=False)
    moved(client, nodes[0], run["id"], "waiting")
    recover(client)
    assert run_row(client, run["id"]).state == "parked", "it holds no slot while it waits"
    return run, wait, nodes


def test_network_wait_parks_and_wakes_on_green(client, hub):
    run, wait, (node,) = waiting_on_network(client, hub, "lumen-a")
    recover(client)
    assert wait_row(client, wait["id"]).state == "open", "still red"
    probe(client, node, green=True, at=datetime.now(UTC) - timedelta(minutes=10))
    recover(client)
    assert wait_row(client, wait["id"]).state == "open", "a green probe made before the wait wakes nothing"

    probe(client, node, green=True)
    recover(client)
    woke = wait_row(client, wait["id"])
    assert woke.state == "answered" and f"reaches network {VPN} again" in woke.text
    resumed = claim(client, node)
    assert resumed is not None and resumed["id"] != run["id"]
    r = tables.runs
    query = select(r.c.resume_of_run_id, r.c.pinned_worker_id).where(r.c.id == resumed["id"])
    assert sql(live.database_of(client), query)[0] == (run["id"], node["id"]), "on the same worker, in its session"


def test_network_wait_hands_over_after_60_minutes(client, hub):
    run, wait, (first, other) = waiting_on_network(client, hub, "lumen-a", "lumen-b")
    d, n = tables.decisions, tables.notifications
    db = live.database_of(client)
    sql(db, update(d).values(asked_at=d.c.asked_at - timedelta(minutes=61)).where(d.c.id == wait["id"]))

    def notices() -> int:
        query = select(n.c.id).where(n.c.run_id == run["id"], n.c.notice_kind == "network_unreached")
        return len(sql(db, query))

    recover(client)
    recover(client)
    assert run_row(client, run["id"]).state == "parked", "no node reaches it: the run keeps waiting"
    assert wait_row(client, wait["id"]).state == "open"
    assert notices() == 1, "its dispatcher hears of it once"

    probe(client, other, green=True)
    recover(client)
    old = run_row(client, run["id"])
    assert (old.state, old.cancel_reason) == ("cancelled", "network_unreachable")
    ended = wait_row(client, wait["id"])
    assert ended.state == "answered" and "lumen-b" in ended.text
    taken = claim(client, other)
    assert taken is not None and taken["kind"] == "plan"
    new = run_row(client, taken["id"])
    assert new.pinned_worker_id is None and f"net={VPN}" in new.selector, "the same selector, unpinned"
    assert claim(client, first) is None
