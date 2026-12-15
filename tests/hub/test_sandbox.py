from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient

from evo_agents.hub.server.app import create_app
from evo_agents.hub.system import spec as system_spec
from tests.hub import live, test_docs
from tests.hub.live import ADMIN, bearer
from tests.hub.test_chats import OPEN_SINKS
from tests.hub.test_docs import BASE, GUIDE, saved
from tests.hub.test_plans import registration
from tests.hub.test_runs import OTHER, PROJECT, audit_rows, client, dispatched, hub  # noqa: F401

AGENTS = f"/v1/projects/{PROJECT}/agents"
SYSTEMS = f"/v1/projects/{PROJECT}/systems"
SPEC = {
    "schema": system_spec.SCHEMA,
    "name": "Lumen desk",
    "purpose": "Answer the questions of the project.",
    "nodes": [{"id": "in", "kind": "entry"}, {"id": "answer", "kind": "agent", "profile": PROJECT}],
    "edges": [{"from": "in", "to": "answer", "kind": "interacts", "description": "every question"}],
}
PLAIN = "# Guide\n\nRead the board first.\n"


def ok(response, status: int = 200) -> dict | list:
    assert response.status_code == status, response.text
    return response.json()


def names(client, path: str, headers, key: str, **params) -> list[str]:
    return [item[key] for item in ok(client.get(path, params=params, headers=headers))]


def seat_logins(client, headers, **params) -> list[str]:
    return [seat["login"] for seat in ok(client.get("/v1/org", params=params, headers=headers))["seats"]]


def test_sandboxed_items_leave_default_lists_and_keep_running(client, hub, hub_db):
    grant = {"role": "admin", "max_level": "internal"}
    ok(client.put(f"/v1/admin/projects/{PROJECT}/grants/{OTHER}", json=grant, headers=hub["admin"]))
    lead = hub["other"]

    refused = client.put(f"/v1/projects/{PROJECT}/sandbox", json={"sandboxed": True}, headers=lead)
    assert refused.status_code == 403
    flagged = ok(client.put(f"/v1/projects/{PROJECT}/sandbox", json={"sandboxed": True}, headers=hub["admin"]))
    assert flagged["sandboxed_at"] is not None and flagged["sandboxed_by"] == "octo-admin"
    assert PROJECT not in names(client, "/v1/projects", hub["owner"], "name")
    assert PROJECT in names(client, "/v1/projects", hub["owner"], "name", sandbox=True)
    me = ok(client.get("/v1/auth/whoami", headers=hub["owner"]))
    assert me["show_sandbox"] is False and [g["sandboxed"] for g in me["grants"]] == [True]
    assert PROJECT not in [a["project"] for a in ok(client.get("/v1/me/chat-agents", headers=hub["owner"]))]
    assert len(dispatched(client, hub["owner"], ["2"])) == 1

    assert ok(client.put("/v1/me/sandbox", json={"show": True}, headers=hub["owner"])) == {"show": True}
    assert PROJECT in names(client, "/v1/projects", hub["owner"], "name")
    assert ok(client.get("/v1/auth/whoami", headers=hub["owner"]))["show_sandbox"] is True
    ok(client.put("/v1/me/sandbox", json={"show": False}, headers=hub["owner"]))
    ok(client.put(f"/v1/projects/{PROJECT}/sandbox", json={"sandboxed": False}, headers=hub["admin"]))
    assert PROJECT in names(client, "/v1/projects", hub["owner"], "name")

    agent = f"{AGENTS}/{PROJECT}/sandbox"
    assert client.put(agent, json={"sandboxed": True}, headers=hub["owner"]).status_code == 403
    assert ok(client.put(agent, json={"sandboxed": True}, headers=lead))["sandboxed_by"] == OTHER
    assert names(client, AGENTS, hub["owner"], "handle") == []
    assert names(client, AGENTS, hub["owner"], "handle", sandbox=True) == [PROJECT]
    assert ok(client.get(f"{AGENTS}/{PROJECT}", headers=hub["owner"]))["sandboxed_at"] is not None
    assert ok(client.get("/v1/me/chat-agents", headers=hub["owner"])) == []
    assert len(dispatched(client, hub["owner"], ["4"])) == 1
    ok(client.put(agent, json={"sandboxed": False}, headers=lead))
    assert names(client, AGENTS, hub["owner"], "handle") == [PROJECT]

    ok(client.put(f"{SYSTEMS}/lumen", json={"spec": SPEC}, headers=lead))
    assert ok(client.put(f"{SYSTEMS}/lumen/sandbox", json={"sandboxed": True}, headers=lead))["sandboxed_at"]
    assert names(client, SYSTEMS, hub["owner"], "slug") == []
    assert names(client, SYSTEMS, hub["owner"], "slug", sandbox=True) == ["lumen"]

    seat = next(s for s in ok(client.get("/v1/org", headers=hub["admin"]))["seats"] if s["login"] == "owner")
    path = f"/v1/org/seats/{seat['id']}/sandbox"
    assert client.put(path, json={"sandboxed": True}, headers=lead).status_code == 403
    assert ok(client.put(path, json={"sandboxed": True}, headers=hub["admin"]))["sandboxed_at"] is not None
    assert "owner" not in seat_logins(client, hub["reader"])
    assert "owner" in seat_logins(client, hub["reader"], sandbox=True)

    assert [(action, target) for action, target, *_ in audit_rows(hub_db, "sandbox")] == [
        ("sandbox.set", PROJECT),
        ("sandbox.clear", PROJECT),
        ("sandbox.set", f"{PROJECT}/@{PROJECT} v1"),
        ("sandbox.clear", f"{PROJECT}/@{PROJECT} v1"),
        ("sandbox.set", f"{PROJECT} system=lumen"),
        ("sandbox.set", f"seat:{seat['id']}"),
    ]


@pytest.fixture
def docs_client(hub_db, tmp_path, github, s3):
    config = live.hub_config(hub_db, tmp_path, github, public_url="https://hub.test", **s3.config())
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


def test_docs_archive_and_restore(docs_client, hub_db, github):
    client = docs_client
    people = {"admin": bearer(live.sign_in(client, github, ADMIN, 302)["token"])}
    ok(client.put(f"/v1/projects/{PROJECT}", json=registration(OPEN_SINKS), headers=people["admin"]))
    for login, (github_id, role, level) in test_docs.MEMBERS.items():
        people[login] = bearer(live.sign_in(client, github, login, github_id)["token"])
        grant = {"role": role, "max_level": level}
        ok(client.put(f"/v1/admin/projects/{PROJECT}/grants/{login}", json=grant, headers=people["admin"]))
    test_docs.enable(client, people["owner"])
    saved(client, people["alice"], body=PLAIN, summary="first draft")
    archive, unarchive = f"{GUIDE}/archive", f"{GUIDE}/unarchive"

    assert client.post(archive, headers=people["alice"]).status_code == 403
    done = ok(client.post(archive, headers=people["owner"]))
    assert done["archived_at"] is not None and done["archived_by"] == "owner"
    assert client.post(archive, headers=people["owner"]).status_code == 409
    assert names(client, f"{BASE}/documents", people["eve"], "slug") == []
    assert names(client, f"{BASE}/documents", people["eve"], "slug", all=True) == ["guide"]
    assert ok(client.get(GUIDE, headers=people["eve"]))["archived_by"] == "owner"
    blocked = client.put(GUIDE, json={"title": "Guide", "body": PLAIN + "More.\n"}, headers=people["alice"])
    assert blocked.status_code == 409 and "unarchive" in blocked.json()["message"]

    restored = ok(client.post(unarchive, headers=people["owner"]))
    assert restored["archived_at"] is None and restored["archived_by"] is None
    assert client.post(unarchive, headers=people["owner"]).status_code == 409
    assert names(client, f"{BASE}/documents", people["eve"], "slug") == ["guide"]
    assert saved(client, people["alice"], body=PLAIN + "More.\n")["version"] == 2

    sandbox = f"{GUIDE}/sandbox"
    assert client.put(sandbox, json={"sandboxed": True}, headers=people["alice"]).status_code == 403
    assert ok(client.put(sandbox, json={"sandboxed": True}, headers=people["owner"]))["sandboxed_by"] == "owner"
    assert names(client, f"{BASE}/documents", people["eve"], "slug") == []
    assert names(client, f"{BASE}/documents", people["eve"], "slug", sandbox=True) == ["guide"]

    assert [(action, target) for action, target, *_ in audit_rows(hub_db, "docs")] == [
        ("docs.archive", f"{PROJECT} docs=guide"),
        ("docs.unarchive", f"{PROJECT} docs=guide"),
    ]


def test_archived_projects_carry_a_flag_in_the_grants_of_whoami(client, hub, hub_db):
    me = ok(client.get("/v1/auth/whoami", headers=hub["owner"]))
    assert [grant["archived"] for grant in me["grants"]] == [False]
    assert [item["name"] for item in ok(client.get("/v1/me/overview", headers=hub["owner"]))["projects"]] == [PROJECT]
    ok(client.post(f"/v1/projects/{PROJECT}/archive", headers=hub["admin"]))
    assert ok(client.get("/v1/me/overview", headers=hub["owner"]))["projects"] == []
    me = ok(client.get("/v1/auth/whoami", headers=hub["owner"]))
    assert [grant["archived"] for grant in me["grants"]] == [True]
    assert PROJECT not in names(client, "/v1/projects", hub["owner"], "name")
