from datetime import UTC, datetime, timedelta

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from tests.hub.test_secrets_api import (  # noqa: F401  (fixtures)
    OTHER,
    OWNER,
    audit_rows,
    client,
    config,
    env_secret,
    git_secret,
    hub,
    sample,
    written,
)

INVENTORY = "/v1/admin/credentials"


def inventory(client, headers, **params) -> list[dict]:
    response = client.get(INVENTORY, params=params, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_admin_lists_every_members_credential_metadata_without_a_value(client, hub, hub_db):
    values = [sample(), sample(), sample()]
    soon = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    written(client, hub["owner"], "notes-key", env_secret(values[0], env_var="NOTES_API_KEY", expires_at=soon))
    written(client, hub["owner"], "gitlab-ops", git_secret(values[1], projects=["docs"]))
    written(client, hub["other"], "notes-key", env_secret(values[2], env_var="NOTES_API_KEY"))
    shared = {"grantee_kind": "all", "projects": ["demo"]}
    assert client.post("/v1/secrets/notes-key/shares", json=shared, headers=hub["owner"]).status_code == 201

    for who in ("owner", "other"):
        assert client.get(INVENTORY, headers=hub[who]).status_code == 403
    assert client.get(INVENTORY).status_code == 401
    assert audit_rows(hub_db, "credential.%") == []

    response = client.get(INVENTORY, headers=hub["admin"])
    assert response.status_code == 200, response.text
    assert not any(value in response.text for value in values)
    assert "sealed" not in response.text and "nonce" not in response.text
    listed = {(row["owner"], row["name"]): row for row in response.json()}
    assert set(listed) == {(OTHER, "notes-key"), (OWNER, "gitlab-ops"), (OWNER, "notes-key")}
    mine = listed[(OWNER, "notes-key")]
    assert (mine["kind"], mine["env_var"], mine["projects"], mine["state"], mine["shares"]) == (
        "env",
        "NOTES_API_KEY",
        ["demo"],
        "ends-soon",
        1,
    )
    assert mine["agent"] is None and mine["last_leased_at"] is None and mine["updated_at"]
    git = listed[(OWNER, "gitlab-ops")]
    assert (git["kind"], git["url_prefix"], git["state"], git["shares"]) == (
        "git",
        "https://gitlab.example.org/ops",
        "ready",
        0,
    )

    assert {row["owner"] for row in inventory(client, hub["admin"], owner=OWNER.upper())} == {OWNER}
    assert [row["name"] for row in inventory(client, hub["admin"], project="docs")] == ["gitlab-ops"]
    assert [row["name"] for row in inventory(client, hub["admin"], kind="git")] == ["gitlab-ops"]
    assert [row["owner"] for row in inventory(client, hub["admin"], state="ends-soon")] == [OWNER]
    assert client.get(INVENTORY, params={"state": "lost"}, headers=hub["admin"]).status_code == 422

    actions = [(action, target, login) for action, target, login, _ in audit_rows(hub_db, "credential.%")]
    assert actions == [
        ("credential.admin_list", "all", "octo-admin"),
        ("credential.admin_list", f"owner={OWNER.upper()}", "octo-admin"),
        ("credential.admin_list", "project=docs", "octo-admin"),
        ("credential.admin_list", "kind=git", "octo-admin"),
        ("credential.admin_list", "state=ends-soon", "octo-admin"),
    ]


def test_admin_still_reaches_no_other_members_secret_through_the_secret_routes(client, hub):
    written(client, hub["owner"], "notes-key", env_secret(sample(), env_var="NOTES_API_KEY"))
    assert client.get("/v1/secrets", headers=hub["admin"]).json() == []
    rebind = client.patch("/v1/secrets/notes-key", json={"workers": []}, headers=hub["admin"])
    assert rebind.status_code == 404
    assert client.delete("/v1/secrets/notes-key", headers=hub["admin"]).status_code == 404
    assert [row["name"] for row in client.get("/v1/secrets", headers=hub["owner"]).json()] == ["notes-key"]
