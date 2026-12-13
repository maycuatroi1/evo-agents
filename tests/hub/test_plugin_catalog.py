from __future__ import annotations

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import secrets

from fastapi.testclient import TestClient
from sqlalchemy import update

from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES
from evo_agents.hub.tables import core as tables
from tests.hub.test_plugin_projects import ADMIN_GRANT, ASKED, CONFIG, TOKEN, enabled, path, prepare, written
from tests.hub.test_runs import OWNER, PROJECT

ELSEWHERE = "elsewhere"
PAGES = {"pages": [{"name": "board", "title": "Board", "entry": "pages/index.html"}]}


@pytest.fixture
def client(hub_db, tmp_path, github):
    config = live.hub_config(hub_db, tmp_path, github, secrets_key=secrets.token_bytes(KEY_BYTES))
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def hub(client, github, hub_db) -> dict:
    return prepare(client, github, hub_db)


def with_pages(db) -> None:
    v = tables.plugin_versions
    data = {
        "id": "sandbox",
        "version": "1.0.0",
        "name": "Sandbox",
        "permissions": ASKED,
        "config": CONFIG,
        "contributes": PAGES,
    }
    live.sql(db, update(v).where(v.c.version == "1.0.0").values(manifest=v.c.manifest.op("||")(data)))


def second_project(client, hub, db) -> None:
    live.add_project(db, ELSEWHERE)
    url = f"/v1/admin/projects/{ELSEWHERE}/grants/{OWNER}"
    assert client.put(url, json=ADMIN_GRANT, headers=hub["admin"]).status_code == 200


def limit(client, hub, projects):
    return client.put("/v1/plugins/sandbox/projects", json={"projects": projects}, headers=hub["admin"])


def names(client, headers, project: str) -> list[str]:
    response = client.get(f"/v1/projects/{project}/plugins", headers=headers)
    assert response.status_code == 200, response.text
    return [plugin["name"] for plugin in response.json()]


def test_plugin_limited_to_listed_projects(client, hub, hub_db):
    second_project(client, hub, hub_db)
    enabled(client, hub["owner"])
    other = client.post(
        f"/v1/projects/{ELSEWHERE}/plugins/sandbox/enable", json={"permissions": ASKED}, headers=hub["owner"]
    )
    assert other.status_code == 200, other.text

    refused = client.put("/v1/plugins/sandbox/projects", json={"projects": [PROJECT]}, headers=hub["owner"])
    assert refused.status_code == 403
    assert limit(client, hub, ["nowhere"]).status_code == 422
    assert limit(client, hub, []).status_code == 422

    limited = limit(client, hub, [PROJECT])
    assert limited.status_code == 200, limited.text
    assert limited.json()["limited_to"] == [PROJECT]
    assert client.get("/v1/plugins/sandbox", headers=hub["admin"]).json()["limited_to"] == [PROJECT]

    assert "sandbox" in names(client, hub["owner"], PROJECT)
    assert "sandbox" not in names(client, hub["owner"], ELSEWHERE)
    hidden = client.get(f"/v1/projects/{ELSEWHERE}/plugins/sandbox", headers=hub["owner"])
    assert hidden.status_code == 404
    config = client.get(f"/v1/projects/{ELSEWHERE}/plugins/sandbox/config", headers=hub["owner"])
    assert config.status_code == 404
    enable_again = client.post(
        f"/v1/projects/{ELSEWHERE}/plugins/sandbox/enable", json={"permissions": ASKED}, headers=hub["owner"]
    )
    assert enable_again.status_code == 404

    every = limit(client, hub, None)
    assert every.status_code == 200, every.text
    assert every.json()["limited_to"] is None
    back = client.get(f"/v1/projects/{ELSEWHERE}/plugins/sandbox", headers=hub["owner"])
    assert back.status_code == 200 and back.json()["enabled"] is True


def test_unconfigured_plugin_has_no_menu_page(client, hub, hub_db):
    with_pages(hub_db)
    shown = client.get(path("sandbox"), headers=hub["owner"]).json()
    assert shown["missing_config"] == []
    assert [page["menu"] for page in shown["pages"]] == [True]

    enabled(client, hub["owner"])
    unconfigured = client.get(path("sandbox"), headers=hub["owner"]).json()
    assert unconfigured["missing_config"] == ["token"]
    assert [page["menu"] for page in unconfigured["pages"]] == [False]
    listed = next(plugin for plugin in client.get(path(), headers=hub["owner"]).json() if plugin["name"] == "sandbox")
    assert listed["missing_config"] == unconfigured["missing_config"]

    written(client, hub["owner"], {"values": {"token": TOKEN}})
    configured = client.get(path("sandbox"), headers=hub["owner"]).json()
    assert configured["missing_config"] == []
    assert [page["menu"] for page in configured["pages"]] == [True]
