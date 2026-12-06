import json
import secrets
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select, update

from evo_agents.hub.server.accounts.models.choice import RELOGIN_REASON
from evo_agents.hub.server.accounts.repository.oauth import open_tokens
from evo_agents.hub.server.accounts.service import refresh as account_refresh
from evo_agents.hub.server.credentials.models.sealing import Sealed, Sealer, secret_aad
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_credentials_api import (  # noqa: F401 (fixtures of this module)
    PLAN,
    account_pool,
    app_key,
    ask,
    client,
    config,
    hub,
    leased,
    plan_run,
    pooled,
    step_run,
    worker_of,
)
from tests.hub.test_runs import PROJECT, claim

VAR = "CLAUDE_CODE_OAUTH_TOKEN"
LIFETIME = 28800


def sample(prefix: str) -> str:
    return prefix + secrets.token_hex(24)


class FakeAnthropic(ThreadingMixIn, HTTPServer):
    daemon_threads = True

    def __init__(self):
        outer = self
        self.asked: list[dict] = []
        self.valid: dict[str, bool] = {}
        self.down = False
        self.delay = 0.0

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.asked.append(body)
                threading.Event().wait(outer.delay)
                ok = body.get("grant_type") == "refresh_token" and outer.valid.pop(body.get("refresh_token"), False)
                answer = (
                    {
                        "access_token": sample("sk-ant-oat01-"),
                        "refresh_token": sample("sk-ant-ort01-"),
                        "expires_in": LIFETIME,
                    }
                    if ok
                    else {"error": "invalid_grant"}
                )
                data = json.dumps(answer).encode()
                self.send_response(503 if outer.down else 200 if ok else 400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                outer.last = answer

            def log_message(self, *args):
                return

        super().__init__(("127.0.0.1", 0), Handler)
        self.last: dict = {}
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1/oauth/token"


@pytest.fixture
def anthropic(monkeypatch):
    server = FakeAnthropic()
    monkeypatch.setenv("EVO_CLAUDE_OAUTH_TOKEN_URL", server.url)
    yield server
    server.shutdown()
    server.server_close()


def add_account(client, hub, anthropic, left: timedelta, name: str = "claude-oauth") -> tuple[str, str]:
    access, refresh = sample("sk-ant-oat01-"), sample("sk-ant-ort01-")
    anthropic.valid[refresh] = True
    body = {
        "kind": "env",
        "env_var": VAR,
        "value": access,
        "projects": [PROJECT],
        "oauth": {
            "refresh_token": refresh,
            "access_expires_at": (datetime.now(UTC) + left).isoformat(),
            "account_uuid": "acc-1",
        },
    }
    put = client.put(f"/v1/secrets/{name}", json=body, headers=hub["owner"])
    assert put.status_code == 200, put.text
    account_pool(client, name)
    return access, refresh


def by_name(answer: dict) -> dict:
    return {item["name"].removeprefix(pooled("")): item for item in answer["leases"]}


def stored(hub_db, client, name: str = "claude-oauth") -> tuple[dict, str, datetime]:
    sealer: Sealer = client.app.state.sealer
    s, a = tables.secrets, tables.accounts
    ((secret_id, sealed, nonce, key_id, expires_at, oauth, oauth_nonce, oauth_key),) = sql(
        hub_db,
        select(
            s.c.id,
            s.c.sealed,
            s.c.nonce,
            s.c.key_id,
            s.c.expires_at,
            a.c.oauth_sealed,
            a.c.oauth_nonce,
            a.c.oauth_key_id,
        )
        .join(a, a.c.secret_id == s.c.id)
        .where(s.c.name == name, s.c.deleted_at.is_(None)),
    )
    held = open_tokens(sealer, secret_id, Sealed(bytes(oauth), bytes(oauth_nonce), oauth_key))
    owner_id = sql(hub_db, select(s.c.owner_id).where(s.c.id == secret_id))[0][0]
    value = sealer.open(Sealed(bytes(sealed), bytes(nonce), key_id), secret_aad(owner_id, name, "env"))
    return held, value, expires_at


def run_of(client, hub):
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    return worker, plan_run(client, hub["owner"], worker)


def test_an_access_token_with_time_left_is_leased_as_it_is_and_the_endpoint_is_not_called(
    client, hub, hub_db, anthropic
):
    access, _ = add_account(client, hub, anthropic, timedelta(hours=6))
    worker, run_id = run_of(client, hub)
    lease = by_name(leased(client, worker, run_id))["claude-oauth"]
    assert (lease["env_var"], lease["value"]) == (VAR, access)
    assert anthropic.asked == []


@pytest.mark.parametrize("left", [timedelta(minutes=1), timedelta(seconds=30)], ids=["near its end", "about to end"])
def test_an_access_token_near_its_end_is_refreshed_and_the_rotated_set_is_stored_and_leased(
    client, hub, hub_db, anthropic, left
):
    access, refresh = add_account(client, hub, anthropic, left)
    worker, run_id = run_of(client, hub)
    answer = leased(client, worker, run_id)
    lease = by_name(answer)["claude-oauth"]

    assert len(anthropic.asked) == 1
    assert anthropic.asked[0]["refresh_token"] == refresh and anthropic.asked[0]["grant_type"] == "refresh_token"
    new_access, new_refresh = anthropic.last["access_token"], anthropic.last["refresh_token"]
    assert lease["value"] == new_access != access and lease["env_var"] == VAR
    held, value, ends = stored(hub_db, client)
    assert held["refresh_token"] == new_refresh != refresh
    assert held["access_token"] == value == new_access
    assert held["account_uuid"] == "acc-1"
    assert datetime.fromisoformat(held["expires_at"]) == ends
    assert ends > datetime.now(UTC) + timedelta(hours=7)
    assert datetime.fromisoformat(lease["expires_at"]) == ends

    again = by_name(leased(client, worker, run_id))["claude-oauth"]
    assert again["value"] == new_access and again["id"] == lease["id"] and len(anthropic.asked) == 1


def test_an_account_whose_access_token_ended_still_takes_a_run_and_its_lease_refreshes_it(
    client, hub, hub_db, anthropic
):
    access, refresh = add_account(client, hub, anthropic, timedelta(minutes=1))
    sql(hub_db, update(tables.secrets).values(expires_at=func.now() - timedelta(hours=1)))
    worker, run_id = run_of(client, hub)
    lease = by_name(leased(client, worker, run_id))["claude-oauth"]
    assert [asked["refresh_token"] for asked in anthropic.asked] == [refresh]
    assert lease["value"] == anthropic.last["access_token"] != access


def test_runs_of_one_account_that_lease_together_refresh_once(client, hub, hub_db, anthropic):
    add_account(client, hub, anthropic, timedelta(minutes=1))
    anthropic.delay = 0.5
    worker = worker_of(client, hub["owner"], "mac-mini", slots=2)
    runs = [step_run(client, hub["owner"], repo, worker) for repo in ("evo-agents", "lumen-kb-docs")]
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda run_id: leased(client, worker, run_id), runs))
    values = {by_name(answer)["claude-oauth"]["value"] for answer in answers}
    assert len(anthropic.asked) == 1
    assert values == {anthropic.last["access_token"]}


def test_a_refresh_the_endpoint_refuses_leaves_the_set_and_leases_no_token_that_has_ended(
    client, hub, hub_db, anthropic, caplog
):
    access, refresh = add_account(client, hub, anthropic, timedelta(minutes=1))
    anthropic.valid.clear()
    worker, run_id = run_of(client, hub)
    first = by_name(leased(client, worker, run_id))["claude-oauth"]
    assert first["value"] == access and len(anthropic.asked) == 1
    held_before = stored(hub_db, client)[0]
    assert held_before["refresh_token"] == refresh

    sql(hub_db, update(tables.secrets).values(expires_at=func.now() - timedelta(minutes=1)))
    answer = leased(client, worker, run_id)
    assert "claude-oauth" not in by_name(answer)
    assert len(anthropic.asked) == 2
    assert stored(hub_db, client)[0] == held_before
    assert access not in caplog.text and refresh not in caplog.text


def test_an_endpoint_that_is_down_is_no_reason_to_lose_the_set(client, hub, hub_db, anthropic):
    access, refresh = add_account(client, hub, anthropic, timedelta(minutes=1))
    anthropic.down = True
    worker, run_id = run_of(client, hub)
    lease = by_name(leased(client, worker, run_id))["claude-oauth"]
    assert lease["value"] == access and stored(hub_db, client)[0]["refresh_token"] == refresh


def cooling(hub_db, name: str) -> tuple[bool, str | None]:
    s, a = tables.secrets, tables.accounts
    ((until, reason),) = sql(
        hub_db,
        select(a.c.cooldown_until > func.now(), a.c.cooldown_reason)
        .join(s, s.c.id == a.c.secret_id)
        .where(s.c.name == name, s.c.deleted_at.is_(None)),
    )
    return bool(until), reason


def taken_by(hub_db, run_id: int) -> list[tuple[str, int]]:
    s, ra = tables.secrets, tables.run_accounts
    return [
        tuple(row)
        for row in sql(
            hub_db,
            select(s.c.name, ra.c.failovers).join(ra, ra.c.secret_id == s.c.id).where(ra.c.run_id == run_id),
        )
    ]


def expire(monkeypatch) -> None:
    monkeypatch.setattr(account_refresh, "REFRESH_WINDOW", timedelta(hours=1))


def test_a_revoked_refresh_token_marks_the_account_relogin_and_the_run_fails_over_to_another(
    client, hub, hub_db, anthropic, caplog, monkeypatch
):
    first, dead = add_account(client, hub, anthropic, timedelta(minutes=10), "oauth-a")
    anthropic.valid.clear()
    worker, run_id = run_of(client, hub)
    assert by_name(leased(client, worker, run_id)).keys() == {"oauth-a"}
    second, _ = add_account(client, hub, anthropic, timedelta(hours=2), "oauth-b")
    assert cooling(hub_db, "oauth-a") == (False, None)
    expire(monkeypatch)

    answer = by_name(leased(client, worker, run_id))
    assert answer.keys() == {"oauth-b"} and answer["oauth-b"]["value"] == second
    assert cooling(hub_db, "oauth-a") == (True, RELOGIN_REASON)
    assert taken_by(hub_db, run_id) == [("oauth-b", 1)]
    assert first not in caplog.text and dead not in caplog.text
    cl = tables.credential_leases
    assert (
        sql(
            hub_db,
            select(cl.c.revoked_at)
            .join(tables.secrets, tables.secrets.c.id == cl.c.secret_id)
            .where(cl.c.run_id == run_id, tables.secrets.c.name == "oauth-a"),
        )[0][0]
        is not None
    )

    again = by_name(leased(client, worker, run_id))
    assert again.keys() == {"oauth-b"} and len(anthropic.asked) == 2


def test_a_new_oauth_login_ends_the_relogin_cooldown_and_keeps_the_account(client, hub, hub_db, anthropic, monkeypatch):
    add_account(client, hub, anthropic, timedelta(minutes=10), "oauth-a")
    anthropic.valid.clear()
    worker, run_id = run_of(client, hub)
    expire(monkeypatch)
    leased(client, worker, run_id)
    assert cooling(hub_db, "oauth-a") == (True, RELOGIN_REASON)
    assert client.patch("/v1/accounts/oauth-a", json={"paused": False}, headers=hub["owner"]).status_code == 200
    assert cooling(hub_db, "oauth-a") == (True, RELOGIN_REASON)

    access, _ = add_account(client, hub, anthropic, timedelta(hours=2), "oauth-a")
    assert cooling(hub_db, "oauth-a") == (False, None)
    assert by_name(leased(client, worker, run_id))["oauth-a"]["value"] == access


def test_an_account_picked_by_hand_whose_refresh_token_is_refused_is_marked_and_the_run_keeps_it(
    client, hub, hub_db, anthropic, monkeypatch
):
    access, _ = add_account(client, hub, anthropic, timedelta(minutes=10), "oauth-a")
    add_account(client, hub, anthropic, timedelta(hours=2), "oauth-b")
    anthropic.valid.clear()
    worker = worker_of(client, hub["owner"], "mac-mini", slots=3)
    body = {"plan_id": PLAN, "account": "oauth-a"}
    assert client.post(f"/v1/projects/{PROJECT}/plan-runs", json=body, headers=hub["owner"]).status_code == 201
    run_id = claim(client, worker)["id"]
    expire(monkeypatch)
    answer = by_name(leased(client, worker, run_id))
    assert answer.keys() == {"oauth-a"} and answer["oauth-a"]["value"] == access
    assert taken_by(hub_db, run_id) == [("oauth-a", 0)]
    assert cooling(hub_db, "oauth-a") == (True, RELOGIN_REASON)
