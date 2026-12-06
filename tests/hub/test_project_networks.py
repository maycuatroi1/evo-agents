from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_runs import (  # noqa: F401  (fixtures)
    OWNER,
    PROJECT,
    add_worker,
    beat,
    client,
    hub,
)

NETWORKS = f"/v1/projects/{PROJECT}/networks"
VPN = "lumen-vpn"
TARGETS = ["git.northwind.test:443", "10.20.0.5:5432"]


def admin_of_project(client, hub) -> dict:
    grant = {"role": "admin", "max_level": "internal"}
    response = client.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=grant, headers=hub["admin"])
    assert response.status_code == 200, response.text
    return hub["owner"]


def set_vpn(client, headers, targets=TARGETS, default: bool = False):
    return client.put(f"{NETWORKS}/{VPN}", json={"targets": targets, "default": default}, headers=headers)


def labels(client, headers, worker: dict) -> list[str]:
    response = client.get(f"/v1/workers/{worker['id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["auto_labels"]


def report(status: str = "green", at: datetime | None = None, failed: str | None = None, error: str | None = None):
    targets = [
        {"target": t, "status": "red" if t == failed else "green", "error": error if t == failed else None}
        for t in TARGETS
    ]
    return {
        "project": PROJECT,
        "name": VPN,
        "status": "red" if failed else status,
        "error": error,
        "probed_at": (at or datetime.now(UTC)).isoformat(),
        "targets": targets,
    }


def test_admin_sets_lists_deletes_networks(client, hub):
    admin = admin_of_project(client, hub)
    made = set_vpn(client, admin, default=True)
    assert made.status_code == 200, made.text
    network = made.json()
    assert (network["name"], network["targets"], network["default"], network["label"]) == (
        VPN,
        TARGETS,
        True,
        f"net={VPN}",
    )
    assert network["updated_by"] == OWNER
    changed = set_vpn(client, admin, targets=["git.northwind.test:443"])
    assert changed.status_code == 200, changed.text
    assert (changed.json()["targets"], changed.json()["default"]) == (["git.northwind.test:443"], False)

    listed = client.get(NETWORKS, headers=hub["reader"])
    assert listed.status_code == 200, listed.text
    assert [n["name"] for n in listed.json()["networks"]] == [VPN]
    assert listed.json()["can_change"] is False
    assert client.get(NETWORKS, headers=admin).json()["can_change"] is True

    bad = client.put(f"{NETWORKS}/Lumen VPN", json={"targets": TARGETS}, headers=admin)
    assert bad.status_code == 422
    no_port = client.put(f"{NETWORKS}/{VPN}", json={"targets": ["git.northwind.test"]}, headers=admin)
    assert no_port.status_code == 422
    none = client.put(f"{NETWORKS}/{VPN}", json={"targets": []}, headers=admin)
    assert none.status_code == 422

    gone = client.delete(f"{NETWORKS}/{VPN}", headers=admin)
    assert gone.status_code == 200, gone.text
    assert gone.json() == {"project": PROJECT, "deleted": VPN}
    assert client.get(NETWORKS, headers=admin).json()["networks"] == []
    assert client.delete(f"{NETWORKS}/{VPN}", headers=admin).status_code == 404


def test_non_admin_cannot_set_network(client, hub):
    for who in ("other", "reader"):
        refused = set_vpn(client, hub[who])
        assert refused.status_code == 403, refused.text
        assert "needs the admin role" in refused.text
    assert client.get(NETWORKS, headers=hub["stranger"]).status_code in (403, 404)
    assert set_vpn(client, hub["stranger"]).status_code in (403, 404)
    n = tables.project_networks
    assert sql(live.database_of(client), select(n.c.id)) == []

    admin = admin_of_project(client, hub)
    assert set_vpn(client, admin).status_code == 200
    assert client.delete(f"{NETWORKS}/{VPN}", headers=hub["other"]).status_code == 403
    assert [n["name"] for n in client.get(NETWORKS, headers=admin).json()["networks"]] == [VPN]


def test_net_label_follows_fresh_green_probe(client, hub):
    admin = admin_of_project(client, hub)
    worker = add_worker(client, hub["owner"], "mac")
    assert "networks" not in beat(client, worker)
    assert set_vpn(client, admin).status_code == 200

    answer = beat(client, worker)
    assert answer["networks"] == [{"project": PROJECT, "name": VPN, "targets": TARGETS}]
    assert f"net={VPN}" not in labels(client, admin, worker), "no report, no label"

    beat(client, worker, networks=[report()])
    assert f"net={VPN}" in labels(client, admin, worker)

    other = add_worker(client, hub["owner"], "linux", pool=None)
    assert beat(client, other)["networks"] == [{"project": PROJECT, "name": VPN, "targets": TARGETS}]
    beat(client, other, networks=[{**report(), "project": "lumen-ops"}])
    assert f"net={VPN}" not in labels(client, admin, other)


def test_stale_or_red_probe_drops_label(client, hub):
    admin = admin_of_project(client, hub)
    assert set_vpn(client, admin).status_code == 200
    worker = add_worker(client, hub["owner"], "mac")
    beat(client, worker, networks=[report()])
    assert f"net={VPN}" in labels(client, admin, worker)

    beat(client, worker, networks=[report(failed="10.20.0.5:5432", error="timeout")])
    assert f"net={VPN}" not in labels(client, admin, worker), "one red target drops it"
    w = tables.workers
    (kept,) = sql(live.database_of(client), select(w.c.networks).where(w.c.id == worker["id"]))[0]
    assert (kept[0]["green"], kept[0]["error"]) == (False, "timeout")

    stale = datetime.now(UTC) - timedelta(minutes=6)
    beat(client, worker, networks=[report(at=stale)])
    assert f"net={VPN}" not in labels(client, admin, worker), "a probe over 5 minutes old counts as none"

    partial = report()
    partial["targets"] = partial["targets"][:1]
    beat(client, worker, networks=[partial])
    assert f"net={VPN}" not in labels(client, admin, worker)

    beat(client, worker, networks=[report()])
    assert f"net={VPN}" in labels(client, admin, worker)
    beat(client, worker)
    assert f"net={VPN}" not in labels(client, admin, worker)

    beat(client, worker, networks=[report()])
    assert client.delete(f"{NETWORKS}/{VPN}", headers=admin).status_code == 200
    assert "networks" not in beat(client, worker, networks=[report()])
    assert f"net={VPN}" not in labels(client, admin, worker), "a deleted network gives no label"
