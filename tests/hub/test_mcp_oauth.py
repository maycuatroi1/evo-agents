import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from evo_agents.hub.config.core import ConfigError, load_config
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.identity.service import oauth_clients
from evo_agents.hub.server.security import SESSION_COOKIE
from evo_agents.hub.tables import core as tables
from tests.hub.live import bearer, sql

HUB = "https://hub.test"
RESOURCE = HUB + "/mcp"
CLAUDE = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
MEMBER = "octo"
MCP_HEADERS = {"Accept": "application/json", "Content-Type": "application/json", "MCP-Protocol-Version": "2025-11-25"}
TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
DOCUMENTS = {
    CLAUDE: {
        "client_id": CLAUDE,
        "client_name": "Claude",
        "redirect_uris": [CLAUDE_CALLBACK],
        "token_endpoint_auth_method": "none",
    },
    CLAUDE_CODE: {
        "client_id": CLAUDE_CODE,
        "client_name": "Claude Code",
        "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
        "token_endpoint_auth_method": "none",
    },
}


@pytest.fixture
def fetched(monkeypatch):
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        document = DOCUMENTS.get(str(request.url))
        return httpx.Response(200, json=document) if document else httpx.Response(404)

    oauth_clients.forget()
    monkeypatch.setattr(oauth_clients, "TRANSPORT", httpx.MockTransport(answer))
    yield seen
    oauth_clients.forget()


@pytest.fixture
def client(hub_db, tmp_path, github, fetched):
    config = live.hub_config(hub_db, tmp_path, github, **live.web_changes(github))
    with TestClient(create_app(config), base_url=HUB) as client:
        yield client


@pytest.fixture
def session(hub_db):
    return live.web_session(hub_db, MEMBER)[0]


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_query(challenge: str, **changes) -> dict:
    query = {
        "response_type": "code",
        "client_id": CLAUDE,
        "redirect_uri": CLAUDE_CALLBACK,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": RESOURCE,
        "state": "st-1",
        "scope": "mcp offline_access",
    }
    query.update(changes)
    return {name: value for name, value in query.items() if value is not None}


def query_of(location: str) -> dict:
    return dict(parse_qsl(urlsplit(location).query))


def cookie(session: str) -> dict:
    return {"Cookie": f"{SESSION_COOKIE}={session}"}


def csrf(client, session: str) -> str:
    return client.get("/v1/auth/web/csrf", headers=cookie(session)).json()["csrf"]


def consent_request(client, session: str, challenge: str, **changes) -> str:
    response = client.get(
        "/v1/oauth/authorize",
        params=authorize_query(challenge, **changes),
        headers=cookie(session),
        follow_redirects=False,
    )
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("/oauth/consent?"), location
    return query_of(location)["request"]


def approve(client, session: str, request: str, approve: bool = True) -> dict:
    headers = {**cookie(session), "X-Evo-CSRF": csrf(client, session)}
    response = client.post("/v1/oauth/consent", json={"request": request, "approve": approve}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def code_for(client, session: str, **changes) -> tuple[str, str, dict]:
    verifier, challenge = pkce()
    request = consent_request(client, session, challenge, **changes)
    redirect_to = approve(client, session, request)["redirect_to"]
    return query_of(redirect_to)["code"], verifier, query_of(redirect_to)


def token_call(client, **form):
    return client.post(
        "/v1/oauth/token", content=urlencode(form), headers={"Content-Type": "application/x-www-form-urlencoded"}
    )


def exchange(client, code: str, verifier: str, **changes):
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "client_id": CLAUDE,
        "redirect_uri": CLAUDE_CALLBACK,
        "resource": RESOURCE,
    }
    form.update(changes)
    return token_call(client, **{name: value for name, value in form.items() if value is not None})


def refresh(client, refresh_token: str, client_id: str = CLAUDE):
    return token_call(client, grant_type="refresh_token", refresh_token=refresh_token, client_id=client_id)


def tokens_of(client, session: str) -> dict:
    code, verifier, _ = code_for(client, session)
    response = exchange(client, code, verifier)
    assert response.status_code == 200, response.text
    return response.json()


def mcp(client, access: str):
    return client.post("/mcp", json=TOOLS_LIST, headers={**MCP_HEADERS, **bearer(access)})


def audit_rows(db) -> list[tuple]:
    a = tables.audit
    return sql(db, select(a.c.action, a.c.target).where(a.c.action.like("oauth.%") | (a.c.action == "token.revoke")))


def test_without_a_token_mcp_answers_401_naming_its_resource_metadata(client):
    response = client.post("/mcp", json=TOOLS_LIST, headers=MCP_HEADERS)
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{HUB}/.well-known/oauth-protected-resource/mcp"' in challenge
    rejected = client.post("/mcp", json=TOOLS_LIST, headers={**MCP_HEADERS, **bearer("evc_" + "x" * 43)})
    assert rejected.status_code == 401 and 'error="invalid_token"' in rejected.headers["www-authenticate"]


def test_discovery_names_the_mcp_resource_the_hub_as_issuer_and_cimd_with_pkce_s256(client):
    for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
        found = client.get(path)
        assert found.status_code == 200, path
        assert found.json()["resource"] == RESOURCE
        assert found.json()["authorization_servers"][0] == HUB
    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == HUB
    assert server["authorization_endpoint"] == HUB + "/v1/oauth/authorize"
    assert server["token_endpoint"] == HUB + "/v1/oauth/token"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["client_id_metadata_document_supported"] is True
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert set(server["grant_types_supported"]) == {"authorization_code", "refresh_token"}


def test_discovery_answers_404_on_a_hub_without_a_public_url(hub_db, tmp_path, github):
    config = live.hub_config(hub_db, tmp_path, github)
    with TestClient(create_app(config), base_url=HUB) as bare:
        assert bare.get("/.well-known/oauth-authorization-server").status_code == 404
        assert bare.get("/.well-known/oauth-protected-resource/mcp").status_code == 404


def test_a_member_not_signed_in_goes_through_the_github_sign_in_and_back_to_consent(client):
    _, challenge = pkce()
    response = client.get("/v1/oauth/authorize", params=authorize_query(challenge), follow_redirects=False)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("/v1/auth/web/login?")
    back = query_of(location)["next"]
    assert back.startswith("/oauth/consent?request=")
    login = client.get(location, follow_redirects=False)
    assert login.status_code == 302 and login.headers["location"].startswith(client.app.state.config.github_url)


def test_a_trusted_cimd_client_gets_a_code_after_consent_and_tokens_that_open_mcp_only(client, session, fetched):
    verifier, challenge = pkce()
    request = consent_request(client, session, challenge)
    view = client.get("/v1/oauth/consent", params={"request": request}, headers=cookie(session))
    assert view.status_code == 200, view.text
    shown = view.json()
    assert (shown["client_host"], shown["client_name"], shown["login"]) == ("claude.ai", "Claude", MEMBER)
    assert (shown["redirect_uri"], shown["resource"], shown["sink"]) == (
        CLAUDE_CALLBACK,
        RESOURCE,
        "claude-ai@anthropic",
    )
    redirect_to = approve(client, session, request)["redirect_to"]
    assert redirect_to.startswith(CLAUDE_CALLBACK + "?")
    answer = query_of(redirect_to)
    assert (answer["state"], answer["iss"]) == ("st-1", HUB)
    response = exchange(client, answer["code"], verifier)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    issued = response.json()
    assert issued["token_type"] == "Bearer" and issued["expires_in"] == 3600
    assert issued["access_token"].startswith("evc_") and issued["refresh_token"].startswith("evn_")
    assert mcp(client, issued["access_token"]).status_code == 200
    whoami = client.get("/v1/auth/whoami", headers=bearer(issued["access_token"]))
    assert whoami.status_code == 403
    assert fetched == [CLAUDE]


def test_a_denied_consent_sends_access_denied_back_and_stores_no_grant(client, session, hub_db):
    _, challenge = pkce()
    request = consent_request(client, session, challenge)
    answer = query_of(approve(client, session, request, approve=False)["redirect_to"])
    assert (answer["error"], answer["state"]) == ("access_denied", "st-1")
    assert sql(hub_db, select(tables.oauth_grants.c.token_id)) == []


def test_consent_takes_a_web_session_only(client, hub_db, session):
    _, challenge = pkce()
    request = consent_request(client, session, challenge)
    machine = live.insert_token(hub_db, MEMBER)
    response = client.get("/v1/oauth/consent", params={"request": request}, headers=bearer(machine))
    assert response.status_code == 403
    forged = client.get("/v1/oauth/consent", params={"request": request + "x"}, headers=cookie(session))
    assert forged.status_code == 400 and forged.json()["error"] == "invalid_request"


def test_a_code_works_once_and_a_second_use_revokes_its_grant(client, session):
    code, verifier, _ = code_for(client, session)
    first = exchange(client, code, verifier)
    assert first.status_code == 200, first.text
    again = exchange(client, code, verifier)
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert mcp(client, first.json()["access_token"]).status_code == 401
    assert refresh(client, first.json()["refresh_token"]).json()["error"] == "invalid_grant"


def test_a_code_needs_its_verifier_client_and_redirect_uri(client, session):
    for changes in (
        {"code_verifier": secrets.token_urlsafe(48)},
        {"client_id": CLAUDE_CODE},
        {"redirect_uri": "https://claude.ai/api/other"},
    ):
        code, verifier, _ = code_for(client, session)
        response = exchange(client, code, verifier, **{"code_verifier": verifier, **changes})
        assert response.status_code == 400 and response.json()["error"] == "invalid_grant", changes
        assert exchange(client, code, verifier).json()["error"] == "invalid_grant"
    code, verifier, _ = code_for(client, session)
    assert exchange(client, code, None).json()["error"] == "invalid_request"
    code, verifier, _ = code_for(client, session)
    assert exchange(client, code, verifier, resource=HUB + "/other").json()["error"] == "invalid_target"


def test_refresh_rotates_and_an_old_refresh_token_coming_back_revokes_the_grant(client, session):
    issued = tokens_of(client, session)
    renewed = refresh(client, issued["refresh_token"])
    assert renewed.status_code == 200, renewed.text
    second = renewed.json()
    assert second["refresh_token"] != issued["refresh_token"] and second["access_token"] != issued["access_token"]
    assert mcp(client, second["access_token"]).status_code == 200
    reused = refresh(client, issued["refresh_token"])
    assert reused.status_code == 400 and reused.json()["error"] == "invalid_grant"
    assert mcp(client, second["access_token"]).status_code == 401
    assert mcp(client, issued["access_token"]).status_code == 401
    assert refresh(client, second["refresh_token"]).json()["error"] == "invalid_grant"


def test_a_refresh_token_works_for_its_own_client_only(client, session):
    issued = tokens_of(client, session)
    assert refresh(client, issued["refresh_token"], client_id=CLAUDE_CODE).json()["error"] == "invalid_grant"
    assert refresh(client, issued["refresh_token"]).status_code == 200


def test_authorize_refuses_an_untrusted_host_without_fetching_it(client, session, fetched):
    _, challenge = pkce()
    for client_id in (
        "https://evil.example/oauth/metadata",
        "http://claude.ai/oauth/mcp-oauth-client-metadata",
        "https://claude.ai:8443/oauth/mcp-oauth-client-metadata",
        "https://user@claude.ai/oauth/mcp-oauth-client-metadata",
        "https://claude.ai/oauth/../admin",
        "https://claude.ai/",
        "https://claude.ai.evil.example/oauth/mcp-oauth-client-metadata",
        "claude.ai",
    ):
        response = client.get(
            "/v1/oauth/authorize",
            params=authorize_query(challenge, client_id=client_id),
            headers=cookie(session),
            follow_redirects=False,
        )
        assert response.status_code == 400, client_id
        assert response.json()["error"] == "invalid_client", client_id
    assert fetched == []


def test_authorize_refuses_a_client_whose_document_is_missing_or_not_its_own(client, session, monkeypatch):
    _, challenge = pkce()
    unknown = "https://claude.ai/oauth/unknown"
    params = authorize_query(challenge, client_id=unknown)
    assert client.get("/v1/oauth/authorize", params=params, follow_redirects=False).json()["error"] == "invalid_client"
    monkeypatch.setitem(DOCUMENTS, unknown, {**DOCUMENTS[CLAUDE], "client_id": CLAUDE})
    assert client.get("/v1/oauth/authorize", params=params, follow_redirects=False).json()["error"] == "invalid_client"
    monkeypatch.setitem(DOCUMENTS, unknown, {**DOCUMENTS[CLAUDE], "client_id": unknown, "client_name": "x" * 6000})
    assert client.get("/v1/oauth/authorize", params=params, follow_redirects=False).json()["error"] == "invalid_client"


def test_authorize_refuses_a_redirect_uri_the_document_does_not_list(client, session):
    _, challenge = pkce()
    for redirect_uri in ("https://evil.example/callback", CLAUDE_CALLBACK + "/x", CLAUDE_CALLBACK + "#f", None):
        response = client.get(
            "/v1/oauth/authorize",
            params=authorize_query(challenge, redirect_uri=redirect_uri),
            headers=cookie(session),
            follow_redirects=False,
        )
        assert response.status_code == 400, redirect_uri
        assert response.json()["error"] == "invalid_request", redirect_uri


def test_authorize_sends_missing_pkce_and_a_wrong_resource_back_to_the_client(client, session):
    _, challenge = pkce()
    for changes, error in (
        ({"code_challenge": None}, "invalid_request"),
        ({"code_challenge_method": None}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"resource": None}, "invalid_target"),
        ({"resource": "https://other.example/mcp"}, "invalid_target"),
        ({"response_type": "token"}, "unsupported_response_type"),
    ):
        response = client.get(
            "/v1/oauth/authorize",
            params=authorize_query(challenge, **changes),
            headers=cookie(session),
            follow_redirects=False,
        )
        assert response.status_code == 302, changes
        location = response.headers["location"]
        assert location.startswith(CLAUDE_CALLBACK + "?"), changes
        assert (query_of(location)["error"], query_of(location)["state"]) == (error, "st-1")


def test_a_loopback_redirect_of_claude_code_matches_on_any_port(client, session):
    verifier, challenge = pkce()
    redirect_uri = "http://localhost:53682/callback"
    request = consent_request(client, session, challenge, client_id=CLAUDE_CODE, redirect_uri=redirect_uri)
    shown = client.get("/v1/oauth/consent", params={"request": request}, headers=cookie(session)).json()
    assert shown["loopback_only"] is True and shown["client_name"] == "Claude Code"
    answer = query_of(approve(client, session, request)["redirect_to"])
    response = exchange(client, answer["code"], verifier, client_id=CLAUDE_CODE, redirect_uri=redirect_uri)
    assert response.status_code == 200, response.text
    elsewhere = authorize_query(challenge, client_id=CLAUDE_CODE, redirect_uri="http://localhost:53682/other")
    refused = client.get("/v1/oauth/authorize", params=elsewhere, follow_redirects=False)
    assert refused.status_code == 400


def test_the_token_endpoint_takes_a_form_body_only(client):
    as_json = client.post("/v1/oauth/token", json={"grant_type": "refresh_token", "refresh_token": "evn_x"})
    assert as_json.status_code == 400 and as_json.json()["error"] == "invalid_request"
    assert token_call(client, grant_type="password").json()["error"] == "unsupported_grant_type"
    assert refresh(client, "evn_unknown").json()["error"] == "invalid_grant"


def test_token_list_shows_the_grant_with_its_client_and_revoke_ends_access_and_refresh(client, session, hub_db):
    issued = tokens_of(client, session)
    machine = bearer(live.insert_token(hub_db, MEMBER))
    listed = client.get("/v1/tokens", headers=machine).json()
    grant = next(token for token in listed if token["kind"] == "oauth")
    assert (grant["client"], grant["host"], grant["state"]) == ("Claude", "claude.ai", "active")
    revoked = client.delete(f"/v1/tokens/{grant['id']}", headers=machine)
    assert revoked.status_code == 204, revoked.text
    assert mcp(client, issued["access_token"]).status_code == 401
    after = refresh(client, issued["refresh_token"])
    assert after.status_code == 400 and after.json()["error"] == "invalid_grant"


def test_the_audit_records_grant_refresh_reuse_and_revoke_without_token_values(client, session, hub_db):
    code, verifier, _ = code_for(client, session)
    issued = exchange(client, code, verifier).json()
    renewed = refresh(client, issued["refresh_token"]).json()
    refresh(client, issued["refresh_token"])
    second = tokens_of(client, session)
    machine = bearer(live.insert_token(hub_db, MEMBER))
    grants = sorted(row[0] for row in sql(hub_db, select(tables.oauth_grants.c.token_id)))
    client.delete(f"/v1/tokens/{grants[-1]}", headers=machine)
    rows = audit_rows(hub_db)
    actions = sorted(action for action, _ in rows)
    assert actions == ["oauth.grant", "oauth.grant", "oauth.refresh_reuse", "token.revoke"]
    assert {target for _, target in rows} == {f"token:{grants[0]}", f"token:{grants[1]}"}
    every = json.dumps(sql(hub_db, select(tables.audit)), default=str)
    values = (code, issued["access_token"], issued["refresh_token"], renewed["refresh_token"], second["refresh_token"])
    assert not any(value in every for value in values)
    stored = json.dumps(sql(hub_db, select(tables.oauth_secrets.c.token_hash)), default=str)
    assert not any(value in stored for value in values)


def lumen(client, hub_db, sinks: list[str]) -> None:
    admin = bearer(live.insert_token(hub_db, live.ADMIN))
    registration = {
        "levels": ["public", "internal"],
        "locations": ["any"],
        "default_label": {"level": "internal"},
        "sinks": [{"id": sink, "kind": "agent-session", "clearance": {"level": "internal"}} for sink in sinks],
        "repos": [],
        "harness": {"name": "lumen", "workspace": "~/ws", "path": "lumen-harness"},
    }
    response = client.put("/v1/projects/lumen", json=registration, headers=admin)
    assert response.status_code == 200, response.text
    grant = {"role": "reader", "max_level": "internal"}
    response = client.put(f"/v1/admin/projects/lumen/grants/{MEMBER}", json=grant, headers=admin)
    assert response.status_code == 200, response.text


def call_tool(client, access: str, name: str, arguments: dict, **headers) -> dict:
    message = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    response = client.post("/mcp", json=message, headers={**MCP_HEADERS, **bearer(access), **headers})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_an_oauth_session_reads_through_the_sink_of_its_grant_and_x_evo_sink_cannot_change_it(client, session, hub_db):
    access = tokens_of(client, session)["access_token"]
    lumen(client, hub_db, ["claude-code@anthropic"])
    asked = {"query": "anything", "project": "lumen"}
    for name in ("memory_search", "kg_search"):
        refused = call_tool(client, access, name, asked, **{"X-Evo-Sink": "claude-code@anthropic"})
        text = refused["content"][0]["text"]
        assert refused["isError"] and "'claude-ai@anthropic'" in text, text
        assert "knowledge.yaml" in text and "`evo-agents hub project register`" in text
    lumen(client, hub_db, ["claude-code@anthropic", "claude-ai@anthropic"])
    found = call_tool(client, access, "memory_search", asked)
    assert not found.get("isError"), found
    listed = call_tool(client, access, "hub_projects", {})
    assert "lumen" in listed["content"][0]["text"]


def test_an_expired_oauth_access_token_answers_401_invalid_token_so_the_client_refreshes(client, session, hub_db):
    issued = tokens_of(client, session)
    secrets_ = tables.oauth_secrets
    sql(
        hub_db, secrets_.update().where(secrets_.c.use == "access").values(expires_at=func.now() - timedelta(seconds=1))
    )
    expired = mcp(client, issued["access_token"])
    assert expired.status_code == 401 and 'error="invalid_token"' in expired.headers["www-authenticate"]
    renewed = refresh(client, issued["refresh_token"])
    assert renewed.status_code == 200 and mcp(client, renewed.json()["access_token"]).status_code == 200


def test_a_bearer_request_from_a_claude_surface_passes_the_origin_check_and_a_foreign_origin_does_not(client, session):
    access = tokens_of(client, session)["access_token"]
    sent = {**MCP_HEADERS, **bearer(access)}
    for origin in ("https://claude.ai", "https://hub.test"):
        response = client.post("/mcp", json=TOOLS_LIST, headers={**sent, "Origin": origin})
        assert response.status_code == 200, (origin, response.text)
    for origin in ("https://evil.test", "http://claude.ai", "https://claude.ai.evil.test", "https://claude.ai:8443"):
        response = client.post("/mcp", json=TOOLS_LIST, headers={**sent, "Origin": origin})
        assert response.status_code == 403, origin
    bare = client.post("/mcp", json=TOOLS_LIST, headers={**MCP_HEADERS, "Origin": "https://claude.ai"})
    assert bare.status_code == 401 and "resource_metadata" in bare.headers["www-authenticate"]


def test_evo_hub_oauth_clients_adds_trusted_hosts_with_their_sink():
    env = {"EVO_HUB_DSN": "postgresql://hub@db/hub"}
    assert load_config(env).oauth_sink("claude.ai") == "claude-ai@anthropic"
    extended = load_config({**env, "EVO_HUB_OAUTH_CLIENTS": "lumen.example=lumen-agent, Claude.ai=northwind"})
    assert extended.oauth_sink("lumen.example") == "lumen-agent"
    assert extended.oauth_sink("claude.ai") == "northwind"
    assert extended.oauth_sink("evil.example") is None
    for wrong in ("lumen.example", "https://lumen.example=x", "lumen.example="):
        with pytest.raises(ConfigError):
            load_config({**env, "EVO_HUB_OAUTH_CLIENTS": wrong})
