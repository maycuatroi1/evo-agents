"""``evo-agents hub secret copy``: a secret goes from one hub to another sealed from hub to hub (plan
customer-hub-ops-from-cli, step 3, acceptance a3).

Two hubs under uvicorn, each on a database of its own, and one machine signed in to both. The value is in no output of
the CLI, no body it sends or receives, no log line of either hub and no table in clear; the hub it reaches keeps it
sealed under its own key, with the same kind and target, bound to the project given; each hub writes its audit row; a
request is used once, refused once past its end, and only the secret's owner can have it sealed."""

import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from sqlalchemy import select, update  # noqa: E402

from evo_agents.hub import client as hub_client
from evo_agents.hub.tables import core as tables
from tests.hub import live, pg
from tests.hub.test_run_cli import write_credentials
from tests.hub.test_secrets_cli import run_cli

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)

if pg.DSN:
    import httpx

    from evo_agents.hub.server.app import create_app
    from evo_agents.hub.server.credentials.models.sealing import Sealed, secret_aad
    from tests.hub import test_credentials_api as leases_api
    from tests.hub.test_credentials_api import GITLAB_KB, OWNER
    from tests.hub.test_run_stream import serving
    from tests.hub.test_runs import PROJECT
    from tests.hub.test_secrets_cli import app_key  # noqa: F401 - the fixture of the GitHub App's key pair

NAME = "gitlab-kb"


async def direct_fetch(url: str, token: str) -> dict:
    """GET the request's key of the hub at ``url`` as ``transfers.fetch_key`` does, without its check that the host is
    public: both test hubs listen on 127.0.0.1."""
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        answer = await client.get(f"{url}/v1/secret-transfers/{token}/key")
        answer.raise_for_status()
        return answer.json()


@pytest.fixture
def hubs(hub_db, hub_template, tmp_path, github, app_key):  # noqa: F811
    """The hub a secret comes from and the hub it goes to, each with project evo-agents, and a home signed in to both
    as the owner: ~/.evo/hub for the first, ~/.evo/hub-target for the second."""
    other_db = pg.clone_database(hub_template)
    try:
        source_app = create_app(leases_api.hub_config(hub_db, tmp_path / "source", github, app_key))
        target_app = create_app(leases_api.hub_config(other_db, tmp_path / "target", github, app_key))
        source_app.state.secret_transfer_fetch = direct_fetch
        with (
            serving(source_app) as source_url,
            serving(target_app) as target_url,
            httpx.Client(base_url=source_url, timeout=10) as source,
            httpx.Client(base_url=target_url, timeout=10) as target,
        ):
            source_headers, target_headers = leases_api.members(source, github), leases_api.members(target, github)
            home = tmp_path / "home"
            token = source_headers["owner"]["Authorization"].removeprefix("Bearer ")
            write_credentials(home, source_url, OWNER, token)
            second = home / ".evo" / "hub-target"
            second.mkdir(mode=0o700)
            saved = {"url": target_url, "login": OWNER, "token": target_headers["owner"]["Authorization"][7:]}
            (second / "config.json").write_text(json.dumps(saved), encoding="utf-8")
            yield SimpleNamespace(
                source=SimpleNamespace(
                    url=source_url, client=source, headers=source_headers, db=hub_db, app=source_app
                ),
                target=SimpleNamespace(
                    url=target_url, client=target, headers=target_headers, db=other_db, app=target_app
                ),
                home=home,
            )
    finally:
        pg.wait_no_backends(other_db.name)
        pg.drop_database(other_db)


@pytest.fixture
def carried(monkeypatch):
    """Every request the CLI sends and every answer it gets: (method, url, body sent, status, body received)."""
    seen: list[tuple] = []
    send = hub_client._send

    def recording(method, url, headers, data, timeout):
        status, raw = send(method, url, headers, data, timeout)
        seen.append((method, url, data if isinstance(data, bytes) else b"", status, raw))
        return status, raw

    monkeypatch.setattr(hub_client, "_send", recording)
    return seen


@needs_pg
def test_secret_copy_never_holds_plaintext(hubs, monkeypatch, capsys, caplog, carried):
    caplog.set_level(logging.DEBUG)
    value = "glpat-" + secrets.token_hex(16)
    body = {
        "kind": "git",
        "url_prefix": GITLAB_KB,
        "projects": [PROJECT],
        "expires_at": "2099-01-31T00:00:00+00:00",
        "value": value,
    }
    put = hubs.source.client.put(f"/v1/secrets/{NAME}", json=body, headers=hubs.source.headers["owner"])
    assert put.status_code == 200, put.text

    copied = run_cli(
        monkeypatch, capsys, hubs.home, "hub", "secret", "copy", NAME, "--to", hubs.target.url, "--project", PROJECT
    )
    assert copied.code == 0, copied.err
    assert (
        f"Copied secret {NAME} (git, {GITLAB_KB} as oauth2) from {hubs.source.url} to {hubs.target.url}" in copied.out
    )

    # the value is nowhere outside the two hubs' sealed columns: not printed, not sent or received, not logged
    assert value not in copied.out and value not in copied.err
    paths = [(method, url.split("/v1/", 1)[1].split("/")[0]) for method, url, *_ in carried]
    assert ("POST", "secret-transfers") in paths and ("POST", "secrets") in paths
    for method, url, sent, _status, received in carried:
        assert value.encode() not in sent and value.encode() not in received, (method, url)
    assert value not in caplog.text
    assert all(value not in repr(record.__dict__) for record in caplog.records)
    assert value not in live.table_dump(hubs.source.db) and value not in live.table_dump(hubs.target.db)

    # the hub it reached keeps it sealed under its own key, as the owner's secret of the same kind and target
    listed = hubs.target.client.get("/v1/secrets", headers=hubs.target.headers["owner"]).json()
    (secret,) = [s for s in listed if s["name"] == NAME]
    assert (secret["kind"], secret["url_prefix"], secret["username"]) == ("git", GITLAB_KB, "oauth2")
    assert secret["projects"] == [PROJECT] and secret["expires_at"].startswith("2099-01-31")
    s = tables.secrets
    ((owner_id, sealed, nonce, key_id),) = live.sql(
        hubs.target.db, select(s.c.owner_id, s.c.sealed, s.c.nonce, s.c.key_id).where(s.c.name == NAME)
    )
    opened = hubs.target.app.state.sealer.open(Sealed(sealed, nonce, key_id), secret_aad(owner_id, NAME, "git"))
    assert opened == value

    # each hub wrote its audit row, naming the secret by id and the other hub, never the value or the name
    a = tables.audit
    (out,) = live.sql(hubs.source.db, select(a.c.target).where(a.c.action == "secret.copy_out"))
    (into,) = live.sql(hubs.target.db, select(a.c.target).where(a.c.action == "secret.copy_in"))
    assert out[0].startswith("secret:") and f"to={hubs.target.url}" in out[0]
    assert into[0].startswith("secret:") and f"from={hubs.source.url}" in into[0]
    assert NAME not in out[0] + into[0]

    # a request opens one value once: the same sealed value again is refused
    ((token, used_at),) = live.sql(
        hubs.target.db, select(tables.secret_transfers.c.token, tables.secret_transfers.c.used_at)
    )
    assert used_at is not None
    (sealed_body,) = [
        json.loads(sent) for method, url, sent, *_ in carried if url.endswith(f"/secret-transfers/{token}")
    ]
    again = hubs.target.client.post(
        f"/v1/secret-transfers/{token}", json=sealed_body, headers=hubs.target.headers["owner"]
    )
    assert again.status_code == 409 and "used already" in again.json()["message"]
    assert hubs.target.client.get(f"/v1/secret-transfers/{token}/key").status_code == 404

    # only the owner has it sealed: another member of the hub it comes from gets no secret of that name
    opened = hubs.target.client.post(
        "/v1/secret-transfers", json={"name": NAME, "source": hubs.source.url}, headers=hubs.target.headers["other"]
    )
    assert opened.status_code == 201, opened.text
    theirs = hubs.source.client.post(
        f"/v1/secrets/{NAME}/seal",
        json={"to": hubs.target.url, "transfer": opened.json()["token"]},
        headers=hubs.source.headers["other"],
    )
    assert theirs.status_code == 404 and value not in theirs.text

    # a request past its end is refused, at its key and at its use
    late = hubs.target.client.post(
        "/v1/secret-transfers", json={"name": NAME, "source": hubs.source.url}, headers=hubs.target.headers["owner"]
    ).json()
    t = tables.secret_transfers
    past = datetime.now(UTC) - timedelta(seconds=1)
    live.sql(hubs.target.db, update(t).where(t.c.token == late["token"]).values(expires_at=past))
    assert hubs.target.client.get(f"/v1/secret-transfers/{late['token']}/key").status_code == 404
    refused = hubs.source.client.post(
        f"/v1/secrets/{NAME}/seal",
        json={"to": hubs.target.url, "transfer": late["token"]},
        headers=hubs.source.headers["owner"],
    )
    assert refused.status_code == 422 and value not in refused.text
    used = hubs.target.client.post(
        f"/v1/secret-transfers/{late['token']}", json=sealed_body, headers=hubs.target.headers["owner"]
    )
    assert used.status_code == 409 and "past its end" in used.json()["message"]
