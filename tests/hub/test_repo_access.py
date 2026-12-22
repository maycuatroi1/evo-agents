import json

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient

from evo_agents.hub.server.app import create_app
from tests.hub.fake_github import Account
from tests.hub.live import bearer
from tests.hub.test_credentials_api import (  # noqa: F401 (app_key, client, config and hub are fixtures)
    MINE,
    OWNER,
    OWNER_ID,
    PROJECT,
    THEIRS,
    app_key,
    client,
    config,
    hub,
    hub_config,
    install,
    members,
    revoked_at_github,
)

GITLAB = "the GitHub App plays no part"


def check(client, headers) -> dict:
    response = client.get(f"/v1/projects/{PROJECT}/repo-access", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def states(answer: dict) -> dict:
    return {repo["repo"]: (repo["state"], repo["reason"]) for repo in answer["repos"]}


def test_each_repo_reads_covered_missing_permission_or_not_github_and_a_recheck_sees_the_fix(client, hub, github):
    first = check(client, hub["owner"])
    assert first["project"] == PROJECT and first["login"] == OWNER
    assert states(first) == {
        "evo-agents": ("missing", f"the GitHub App is not installed on {MINE}/evo-agents"),
        "lumen-identity": ("missing", f"the GitHub App is not installed on {THEIRS}/lumen-identity"),
        "lumen-kb-docs": ("not_github", states(first)["lumen-kb-docs"][1]),
        "notes": ("not_github", states(first)["notes"][1]),
    }
    assert GITLAB in states(first)["lumen-kb-docs"][1]
    assert github.app_tokens == {}

    install(github, "evo-agents")
    github.install(THEIRS, "lumen-identity")
    github.accounts[OWNER] = OWNER_ID
    again = check(client, hub["owner"])
    assert states(again)["evo-agents"] == ("covered", None)
    assert states(again)["lumen-identity"] == (
        "permission",
        f"{OWNER} cannot push to {THEIRS}/lumen-identity on GitHub: their role there is none, and pushing needs write",
    )
    made = list(github.app_tokens)
    assert made and sorted(revoked_at_github(github)) == sorted(made)
    assert not any(token in json.dumps(again) for token in made)

    github.collaborate(THEIRS, "lumen-identity", Account(OWNER, OWNER_ID), "write")
    assert states(check(client, hub["owner"]))["lumen-identity"] == ("covered", None)


def test_an_installation_without_contents_write_reads_permission(client, hub, github):
    install(github, "evo-agents", permissions={"contents": "read", "metadata": "read"})
    state, reason = states(check(client, hub["owner"]))["evo-agents"]
    assert state == "permission" and "contents: write" in reason


def test_github_not_answering_reads_unknown_never_missing(client, hub, github):
    install(github, "evo-agents")
    github.status = 502
    found = states(check(client, hub["owner"]))
    assert found["evo-agents"][0] == "unknown" and found["lumen-identity"][0] == "unknown"
    assert "502" in found["evo-agents"][1]
    github.status = None
    assert states(check(client, hub["owner"]))["evo-agents"] == ("covered", None)


def test_a_hub_without_an_app_says_so_and_asks_github_nothing(hub_db, tmp_path, github, app_key):  # noqa: F811
    with TestClient(
        create_app(hub_config(hub_db, tmp_path, github, app_key, app=False)), base_url="https://hub.test"
    ) as bare:
        headers = members(bare, github)
        asked = len(github.requests)
        found = states(check(bare, headers["owner"]))
    assert found["evo-agents"][0] == "no_app" and "EVO_HUB_GITHUB_APP_ID" in found["evo-agents"][1]
    assert found["notes"][0] == "not_github"
    assert len(github.requests) == asked


def test_someone_who_cannot_see_the_project_gets_not_found(client, hub, github):
    outsider = bearer(live.sign_in(client, github, "outsider", 777)["token"])
    response = client.get(f"/v1/projects/{PROJECT}/repo-access", headers=outsider)
    assert response.status_code == 404
    assert "lumen-identity" not in response.text
