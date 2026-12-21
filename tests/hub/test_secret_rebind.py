import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub.live import add_project, sql, table_dump
from tests.hub.test_credentials_api import (  # noqa: F401  (app_key, client, config and hub are fixtures)
    OWNER,
    WRITER,
    app_key,
    audit_rows,
    by_name,
    claimable,
    client,
    config,
    env_secret,
    hub,
    leased,
    sample,
    step_run,
    worker_of,
)
from tests.hub.test_pool_bindings import secret_id_of
from tests.hub.test_pool_scheduling import pool
from tests.hub.test_profile_runs import beat
from tests.hub.test_runs import PROJECT, join_pool
from tests.hub.test_secrets_api import SECRET_FIELDS

OPS = "lumen-ops"
ADMIN_GRANT = {"role": "admin", "max_level": "internal"}


def rebind(client, headers, name: str, **body) -> dict:
    response = client.patch(f"/v1/secrets/{name}", json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == SECRET_FIELDS
    return response.json()


def bindings_of(db, name: str) -> list[tuple]:
    b, p, w, wp = tables.secret_bindings, tables.projects, tables.workers, tables.worker_pools
    joined = b.join(p, p.c.id == b.c.project_id).outerjoin(w, w.c.id == b.c.worker_id)
    query = (
        select(p.c.name, w.c.name, wp.c.name)
        .select_from(joined.outerjoin(wp, wp.c.id == b.c.pool_id))
        .where(b.c.secret_id == secret_id_of(db, name))
        .order_by(p.c.name, w.c.name, wp.c.name)
    )
    return sql(db, query)


def sealed_of(db, name: str) -> tuple:
    s = tables.secrets
    columns = (s.c.sealed, s.c.nonce, s.c.key_id, s.c.created_at, s.c.updated_at)
    return sql(db, select(*columns).where(s.c.name == name, s.c.deleted_at.is_(None)))[0]


def revoke(client, headers, worker: dict) -> None:
    response = client.post(f"/v1/workers/{worker['id']}/revoke", headers=headers)
    assert response.status_code == 200, response.text


def test_a_secret_of_a_revoked_worker_moves_to_a_pool_and_back_its_value_untouched(client, hub, hub_db):
    add_project(hub_db, OPS)
    granted = client.put(f"/v1/admin/projects/{OPS}/grants/{OWNER}", json=WRITER, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    admin = client.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=ADMIN_GRANT, headers=hub["admin"])
    assert admin.status_code == 200, admin.text
    made = client.post(f"/v1/projects/{PROJECT}/agents", json={"handle": "ci", "name": "CI"}, headers=hub["owner"])
    assert made.status_code == 201, made.text
    claimable(client, "ci")
    claimable(client)
    value = sample("api-")
    old = worker_of(client, hub["owner"], "old-box")
    env_secret(client, hub["owner"], "api", "API_TOKEN", value, projects=[PROJECT, OPS], workers=["old-box"])
    revoke(client, hub["owner"], old)
    before = sealed_of(hub_db, "api")
    lab = worker_of(client, hub["owner"], "lab")
    beat(client, lab, features=[runs.AGENT_HOME])
    join_pool(client, lab, "ci")

    moved = rebind(client, hub["owner"], "api", pools=["AGENT-CI"])
    assert (moved["projects"], moved["workers"], moved["pools"]) == ([PROJECT, OPS], [], ["agent-ci"])
    assert (moved["kind"], moved["env_var"], moved["expires_at"]) == ("env", "API_TOKEN", None)
    assert bindings_of(hub_db, "api") == [(PROJECT, None, "agent-ci"), (OPS, None, "agent-ci")]
    assert sealed_of(hub_db, "api") == before
    on_lab = step_run(client, hub["owner"], "notes", lab, profile="ci")
    assert by_name(leased(client, lab, on_lab))["api"]["value"] == value

    desk = worker_of(client, hub["owner"], "desk")
    back = rebind(client, hub["owner"], "api", workers=["desk", "DESK"])
    assert (back["workers"], back["pools"]) == (["desk"], [])
    assert bindings_of(hub_db, "api") == [(PROJECT, "desk", None), (OPS, "desk", None)]
    on_desk = step_run(client, hub["owner"], "lumen-kb-docs", desk)
    assert by_name(leased(client, desk, on_desk))["api"]["value"] == value

    anywhere = rebind(client, hub["owner"], "api", pools=[])
    assert (anywhere["workers"], anywhere["pools"]) == ([], [])
    assert bindings_of(hub_db, "api") == [(PROJECT, None, None), (OPS, None, None)]
    assert sealed_of(hub_db, "api") == before
    assert client.get("/v1/secrets", headers=hub["owner"]).json() == [anywhere]

    target = f"secret:{secret_id_of(hub_db, 'api')}"
    assert audit_rows(hub_db, "secret.rebind") == [
        (f"{target} projects={PROJECT},{OPS} pools=agent-ci", OWNER, None, True),
        (f"{target} projects={PROJECT},{OPS} workers=desk", OWNER, None, True),
        (f"{target} projects={PROJECT},{OPS} anywhere", OWNER, None, True),
    ]
    assert value not in table_dump(hub_db)


def test_a_patch_of_projects_moves_an_account_off_a_project_its_value_and_workers_kept(client, hub, hub_db):
    add_project(hub_db, OPS)
    add_project(hub_db, "lumen-closed")
    granted = client.put(f"/v1/admin/projects/{OPS}/grants/{OWNER}", json=WRITER, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    worker_of(client, hub["owner"], "desk")
    value = sample("tok-")
    env_secret(client, hub["owner"], "api", "API_TOKEN", value, projects=[PROJECT, OPS], workers=["desk"])
    before = sealed_of(hub_db, "api")

    kept = rebind(client, hub["owner"], "api", projects=[OPS, OPS])
    assert (kept["projects"], kept["workers"], kept["pools"]) == ([OPS], ["desk"], [])
    assert bindings_of(hub_db, "api") == [(OPS, "desk", None)]
    assert sealed_of(hub_db, "api") == before

    both = rebind(client, hub["owner"], "api", projects=[PROJECT], workers=[])
    assert (both["projects"], both["workers"]) == ([PROJECT], [])
    assert bindings_of(hub_db, "api") == [(PROJECT, None, None)]

    closed = client.patch("/v1/secrets/api", json={"projects": ["lumen-closed"]}, headers=hub["owner"])
    assert closed.status_code == 404 and "no project lumen-closed" in closed.text, closed.text
    assert bindings_of(hub_db, "api") == [(PROJECT, None, None)]
    assert sealed_of(hub_db, "api") == before

    target = f"secret:{secret_id_of(hub_db, 'api')}"
    assert audit_rows(hub_db, "secret.rebind") == [
        (f"{target} projects={OPS} workers=desk", OWNER, None, True),
        (f"{target} projects={PROJECT} anywhere", OWNER, None, True),
    ]
    assert value not in table_dump(hub_db)


def test_a_patch_names_workers_or_pools_exactly_one_and_nothing_else(client, hub, hub_db):
    worker_of(client, hub["owner"], "desk")
    pool(client, hub["owner"])
    env_secret(client, hub["owner"], "api", "API_TOKEN", sample(), workers=["desk"])
    value = sample("never-")
    refused = (
        ({}, "give projects, workers or pools:"),
        ({"workers": None}, "give projects, workers or pools:"),
        ({"workers": ["desk"], "pools": ["ci"]}, "not both"),
        ({"workers": [], "pools": []}, "not both"),
        ({"pools": ["ci"], "value": value}, "does not match the API"),
        ({"projects": []}, "does not match the API"),
        ({"projects": ["No Caps"]}, "does not match the API"),
        ({"workers": ["no spaces"]}, "does not match the API"),
    )
    for body, problem in refused:
        response = client.patch("/v1/secrets/api", json=body, headers=hub["owner"])
        assert response.status_code == 422 and problem in response.text, (body, response.text)
        assert value not in response.text
    assert bindings_of(hub_db, "api") == [(PROJECT, "desk", None)]
    assert audit_rows(hub_db, "secret.rebind") == []


def test_only_the_owner_rebinds_and_only_to_their_own_live_workers_and_pools(client, hub, hub_db):
    worker_of(client, hub["owner"], "desk")
    pool(client, hub["owner"])
    revoke(client, hub["owner"], worker_of(client, hub["owner"], "gone-box"))
    worker_of(client, hub["other"], "their-box")
    pool(client, hub["other"], "their-ci")
    env_secret(client, hub["owner"], "api", "API_TOKEN", sample(), workers=["desk"])

    theirs = client.patch("/v1/secrets/api", json={"pools": []}, headers=hub["other"])
    assert theirs.status_code == 404 and "you have no secret named api" in theirs.text
    for body, problem in (
        ({"workers": ["their-box"]}, "their-box is not a worker of yours"),
        ({"workers": ["gone-box"]}, "gone-box is not a worker of yours"),
        ({"workers": ["desk", "nowhere"]}, "nowhere is not a worker of yours"),
        ({"pools": ["their-ci"]}, "their-ci is not a worker pool of yours"),
    ):
        response = client.patch("/v1/secrets/api", json=body, headers=hub["owner"])
        assert response.status_code == 403 and problem in response.text, (body, response.text)
    assert client.patch("/v1/secrets/none-such", json={"pools": []}, headers=hub["owner"]).status_code == 404
    assert bindings_of(hub_db, "api") == [(PROJECT, "desk", None)]

    admin = {"role": "admin", "max_level": "internal"}
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=admin, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    forge = {"kind": "forge", "url_prefix": "https://gitlab.lumenops.example/fir-gb-lumen", "value": sample("glpat-")}
    written = client.put(
        "/v1/secrets/merge",
        json={**forge, "projects": [PROJECT], "expires_at": "2099-01-31T00:00:00Z"},
        headers=hub["owner"],
    )
    assert written.status_code == 200, written.text
    for body in ({"pools": ["ci"]}, {"workers": ["desk"]}):
        response = client.patch("/v1/secrets/merge", json=body, headers=hub["owner"])
        assert response.status_code == 422 and "binds to no worker or pool" in response.text, response.text
    assert bindings_of(hub_db, "merge") == [(PROJECT, None, None)]
    assert audit_rows(hub_db, "secret.rebind") == []
