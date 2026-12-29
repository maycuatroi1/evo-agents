import base64
import hashlib

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient

from evo_agents.hub.blobs.core import BlobStoreUnavailable
from evo_agents.hub.mcp.proxy import routing_headers
from evo_agents.hub.server.app import create_app
from evo_agents.hub.skills import pack
from tests.hub.live import bearer
from tests.hub.s3 import put_presigned
from tests.hub.test_mcp_oauth import HUB, MCP_HEADERS, MEMBER, fetched, tokens_of  # noqa: F401 (fixture)

EXTENSION = "io.modelcontextprotocol/skills"
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
HELLO = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
WRITER = "alice"
REGISTRATION = {
    "levels": ["public", "internal"],
    "locations": ["any"],
    "default_label": {"level": "internal"},
    "sinks": [
        {"id": "hub", "kind": "hub", "clearance": {"level": "internal"}},
        {"id": "claude-ai@anthropic", "kind": "agent-session", "clearance": {"level": "internal"}},
    ],
    "repos": [],
}
HOUSE = "skill://global/house-style/"
NOTES = "skill://project/lumen-docs/team-notes/"
HIDDEN = ("skill://global/admin-notes/SKILL.md", "skill://project/lumen-ops/ops-notes/SKILL.md")


@pytest.fixture
def client(hub_db, tmp_path, github, fetched, s3):  # noqa: F811
    config = live.hub_config(hub_db, tmp_path, github, **live.web_changes(github), **s3.config())
    with TestClient(create_app(config), base_url=HUB) as client:
        yield client


def message(id_: int, method: str, params: dict | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "method": method, **({"params": params} if params is not None else {})}


def rpc(client, token: str, sent: dict, headers: dict | None = None) -> dict:
    response = client.post("/mcp", json=sent, headers={**MCP_HEADERS, **bearer(token), **(headers or {})})
    assert response.status_code == 200, response.text
    return response.json()


def write_skill(base, name: str, extra: dict[str, bytes]):
    directory = base / name
    directory.mkdir(parents=True)
    text = f"---\nname: {name}\ndescription: Use when testing {name}\nmetadata:\n  owner: lumen\n---\n# {name}\n"
    (directory / "SKILL.md").write_text(text, encoding="utf-8", newline="\n")
    for path, data in extra.items():
        (directory / path).parent.mkdir(parents=True, exist_ok=True)
        (directory / path).write_bytes(data)
    return pack(directory)


def publish(client, token: str, bundle, name: str, project: str | None, audience: str | None = None) -> str:
    holder = {"project": project} if project else {}
    item = {"sha256": bundle.sha256, "size": bundle.size, "kind": "skill-bundle"}
    asked = client.post("/v1/blobs/uploads", json={**holder, "items": [item]}, headers=bearer(token))
    assert asked.status_code == 200, asked.text
    for ticket in asked.json()["uploads"]:
        assert put_presigned(ticket["url"], bundle.data) == 200
        committed = {**holder, "upload_ids": [ticket["upload_id"]]}
        assert client.post("/v1/blobs/commit", json=committed, headers=bearer(token)).status_code == 200
    body = {"sha256": bundle.sha256, "size": bundle.size, **({"audience": audience} if audience else {})}
    path = f"/v1/skills/projects/{project}/{name}/versions" if project else f"/v1/skills/global/{name}/versions"
    response = client.post(path, json=body, headers=bearer(token))
    assert response.status_code == 200, response.text
    return bundle.sha256


def register(client, admin: str, project: str, grants: dict[str, str]) -> None:
    body = {**REGISTRATION, "harness": {"name": project, "workspace": "~/ws", "path": f"{project}-harness"}}
    assert client.put(f"/v1/projects/{project}", json=body, headers=bearer(admin)).status_code == 200
    for login, role in grants.items():
        grant = {"role": role, "max_level": "internal"}
        response = client.put(f"/v1/admin/projects/{project}/grants/{login}", json=grant, headers=bearer(admin))
        assert response.status_code == 200, response.text


@pytest.fixture
def hub(client, hub_db, tmp_path):
    admin, writer = live.insert_token(hub_db, live.ADMIN), live.insert_token(hub_db, WRITER)
    register(client, admin, "lumen-docs", {WRITER: "writer", MEMBER: "reader"})
    register(client, admin, "lumen-ops", {WRITER: "writer"})
    files = {
        "references/checklist.md": "Prüfen\r\nund lesen\r\n".encode(),
        "assets/logo.bin": bytes(range(256)),
        "scripts/run me.sh": b"#!/bin/sh\necho ok\n",
    }
    publish(client, admin, write_skill(tmp_path / "g1", "house-style", files), "house-style", None)
    publish(client, admin, write_skill(tmp_path / "g2", "admin-notes", {}), "admin-notes", None, "admins")
    notes = publish(client, writer, write_skill(tmp_path / "p1", "team-notes", {}), "team-notes", "lumen-docs")
    publish(client, writer, write_skill(tmp_path / "p2", "ops-notes", {}), "ops-notes", "lumen-ops")
    session = live.web_session(hub_db, MEMBER)[0]
    return {
        "admin": admin,
        "oauth": tokens_of(client, session)["access_token"],
        "machine": live.insert_token(hub_db, MEMBER),
        "notes": notes,
    }


def listing(client, token: str) -> dict:
    return rpc(client, token, message(1, "skills/list"))


def test_an_oauth_session_declares_the_extension_and_lists_the_skills_it_may_read(client, hub):
    hello = rpc(client, hub["oauth"], message(1, "initialize", HELLO))["result"]
    assert hello["capabilities"]["experimental"] == {EXTENSION: {}} and "resources" in hello["capabilities"]
    discover = message(2, "server/discover", {"_meta": MODERN})
    found = rpc(client, hub["oauth"], discover, routing_headers(discover))["result"]
    assert found["capabilities"]["extensions"] == {EXTENSION: {}}

    listed = listing(client, hub["oauth"])["result"]
    assert listed["resultType"] == "complete" and listed["cacheScope"] == "private" and listed["ttlMs"] > 0
    skills = {skill["uri"]: skill for skill in listed["skills"]}
    assert set(skills) == {HOUSE + "SKILL.md", NOTES + "SKILL.md"}
    house = skills[HOUSE + "SKILL.md"]
    assert house["frontmatter"] == {
        "name": "house-style",
        "description": "Use when testing house-style",
        "metadata": {"owner": "lumen"},
    }
    assert {entry["uri"] for entry in house["resources"]} == {
        HOUSE + "SKILL.md",
        HOUSE + "assets/logo.bin",
        HOUSE + "references/checklist.md",
        HOUSE + "scripts/run%20me.sh",
    }

    got = rpc(client, hub["oauth"], message(3, "skills/get", {"uri": HOUSE + "SKILL.md"}))["result"]
    assert got["skill"] == house and got["resultType"] == "complete" and got["cacheScope"] == "private"


def test_every_file_of_a_manifest_reads_back_with_its_digest_and_size(client, hub):
    for skill in listing(client, hub["oauth"])["result"]["skills"]:
        for entry in skill["resources"]:
            read = rpc(client, hub["oauth"], message(2, "resources/read", {"uri": entry["uri"]}))["result"]
            [content] = read["contents"]
            assert content["uri"] == entry["uri"]
            data = content["text"].encode() if "text" in content else base64.b64decode(content["blob"])
            assert "sha256:" + hashlib.sha256(data).hexdigest() == entry["digest"] and len(data) == entry["size"]
    logo = rpc(client, hub["oauth"], message(3, "resources/read", {"uri": HOUSE + "assets/logo.bin"}))["result"]
    assert "blob" in logo["contents"][0]


def test_a_hidden_or_missing_skill_answers_the_same_invalid_params(client, hub):
    unknown = [
        *HIDDEN,
        "skill://global/nothing/SKILL.md",
        HOUSE + "missing.md",
        "skill://project/lumen-docs/x/SKILL.md",
    ]
    errors = set()
    for uri in unknown:
        for method in ("skills/get", "resources/read"):
            if method == "skills/get" and not uri.endswith("SKILL.md"):
                continue
            error = rpc(client, hub["oauth"], message(1, method, {"uri": uri}))["error"]
            errors.add((error["code"], error["message"]))
    assert errors == {(-32602, "no skill you can read on this hub has this URI")}
    supporting = rpc(client, hub["oauth"], message(2, "skills/get", {"uri": HOUSE + "references/checklist.md"}))
    assert supporting["error"]["code"] == -32602


def test_a_new_version_changes_the_digest_on_the_next_list(client, hub, tmp_path):
    def digest() -> str:
        skills = listing(client, hub["oauth"])["result"]["skills"]
        house = next(skill for skill in skills if skill["uri"] == HOUSE + "SKILL.md")
        return next(entry["digest"] for entry in house["resources"] if entry["uri"] == HOUSE + "SKILL.md")

    before = digest()
    changed = {"references/checklist.md": b"new\n"}
    publish(client, hub["admin"], write_skill(tmp_path / "g3", "house-style", changed), "house-style", None)
    (tmp_path / "g3" / "house-style" / "SKILL.md").write_text(
        "---\nname: house-style\ndescription: v3\n---\n", encoding="utf-8", newline="\n"
    )
    publish(client, hub["admin"], pack(tmp_path / "g3" / "house-style"), "house-style", None)
    after = digest()
    assert after != before
    read = rpc(client, hub["oauth"], message(2, "resources/read", {"uri": HOUSE + "SKILL.md"}))["result"]
    assert "sha256:" + hashlib.sha256(read["contents"][0]["text"].encode()).hexdigest() == after


def test_a_machine_token_of_the_same_member_sees_no_extension_and_the_same_tools(client, hub):
    hello = rpc(client, hub["machine"], message(1, "initialize", HELLO))["result"]
    assert "extensions" not in hello["capabilities"] and "experimental" not in hello["capabilities"]
    assert listing(client, hub["machine"])["error"]["code"] == -32601
    got = rpc(client, hub["machine"], message(2, "skills/get", {"uri": HOUSE + "SKILL.md"}))
    assert got["error"]["code"] == -32601
    read = rpc(client, hub["machine"], message(3, "resources/read", {"uri": HOUSE + "SKILL.md"}))
    assert read["error"]["code"] == -32602
    tools = [rpc(client, hub[who], message(4, "tools/list"))["result"]["tools"] for who in ("machine", "oauth")]
    assert [t["name"] for t in tools[0]] == [t["name"] for t in tools[1]]


def test_a_blob_store_that_does_not_answer_fails_the_skill_calls_alone(client, hub, monkeypatch):
    def down(*args, **kwargs):
        raise BlobStoreUnavailable("down")

    monkeypatch.setattr(client.app.state.blobs, "fetch", down)
    assert listing(client, hub["oauth"])["error"]["code"] == -32603
    read = rpc(client, hub["oauth"], message(2, "resources/read", {"uri": HOUSE + "SKILL.md"}))
    assert read["error"]["code"] == -32603 and "blob store" in read["error"]["message"]
    call = message(3, "tools/call", {"name": "hub_projects", "arguments": {}})
    answered = rpc(client, hub["oauth"], call)["result"]
    assert not answered.get("isError") and "lumen-docs" in answered["content"][0]["text"]
    assert rpc(client, hub["oauth"], message(4, "tools/list"))["result"]["tools"]


def test_a_damaged_bundle_drops_its_skill_from_the_list_alone(client, hub, monkeypatch):
    blobs = client.app.state.blobs
    fetch = blobs.fetch

    def damaged(key, sink, limit):
        if key.endswith(hub["notes"]):
            sink.write(b"not a bundle")
            return hub["notes"], len(b"not a bundle")
        return fetch(key, sink, limit)

    monkeypatch.setattr(blobs, "fetch", damaged)
    listed = listing(client, hub["oauth"])["result"]
    assert [skill["uri"] for skill in listed["skills"]] == [HOUSE + "SKILL.md"]
    read = rpc(client, hub["oauth"], message(2, "resources/read", {"uri": NOTES + "SKILL.md"}))
    assert read["error"]["code"] == -32603
