from __future__ import annotations

import logging
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")
pytest.importorskip("croniter", reason="the cron helper needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub import webhook_events
from tests.hub import pg
from tests.hub.test_cron_jobs import AGENT, agent_job, agent_worker, fired, fires_of, path, runs_of

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
OTHER_PROJECT = "lumen-ops"
BODY = b'{"action":"completed","workflow":"nightly"}'


@pytest.fixture
def client(hub_db, tmp_path, github, s3):
    from fastapi.testclient import TestClient

    from evo_agents.hub.server.app import create_app
    from tests.hub import live

    config = live.hub_config(
        hub_db, tmp_path, github, secrets_key=secrets.token_bytes(32), public_url="https://hub.test", **s3.config()
    )
    with TestClient(create_app(config), base_url="https://hub.test") as found:
        yield found


@pytest.fixture
def hub(client, github):
    from tests.hub.test_runs import PROJECT, STRANGER, members

    headers = members(client, github)
    grant = {"role": "admin", "max_level": "internal"}
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{STRANGER}", json=grant, headers=headers["admin"])
    assert granted.status_code == 200, granted.text
    admin = headers["stranger"]
    made = client.post(f"/v1/projects/{PROJECT}/agents", json={"handle": AGENT, "name": AGENT}, headers=admin)
    assert made.status_code in (200, 201), made.text
    return {**headers, "admin": admin, "hub_admin": headers["admin"], "project": PROJECT}


def job_id(client, project: str, name: str) -> int:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    j, p = tables.cron_jobs, tables.projects
    query = select(j.c.id).join(p, p.c.id == j.c.project_id).where(p.c.name == project, j.c.name == name)
    return sql(live.database_of(client), query)[0][0]


def turned_on(client, hub, name: str = "triage", headers: str = "owner", agent: str = AGENT) -> dict:
    made = client.put(path(hub, name), json={**agent_job(), "agent": agent}, headers=hub[headers])
    assert made.status_code == 200, made.text
    on = client.post(f"{path(hub, name)}/hook", headers=hub[headers])
    assert on.status_code == 200, on.text
    return on.json()


def signed(secret: str, *, at: int | None = None, delivery: str | None = None, body: bytes = BODY) -> dict:
    timestamp = str(int(time.time()) if at is None else at)
    return {
        "X-Evo-Timestamp": timestamp,
        "X-Evo-Delivery": delivery or uuid.uuid4().hex,
        "X-Evo-Signature": webhook_events.signature(secret, timestamp, body),
        "Content-Type": "application/json",
    }


def deliver(client, hook: dict, headers: dict, body: bytes = BODY):
    return client.post(hook["path"], content=body, headers=headers)


def unread(job: dict) -> dict:
    return {**job, "unrecorded_slot": {**job["unrecorded_slot"], "read_at": None}}


def refusal(response) -> dict:
    assert response.status_code == 401, response.text
    return {key: value for key, value in response.json().items() if key != "request_id"}


@needs_pg
def test_hook_is_off_until_the_owner_turns_it_on_shows_its_secret_once_and_rotates(client, hub, hub_db):
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub.live import sql
    from tests.hub.test_runs import audit_rows

    made = client.put(path(hub, "triage"), json=agent_job(), headers=hub["owner"])
    assert made.status_code == 200 and made.json()["hook"] is False
    for who in ("other", "reader", "admin"):
        assert client.post(f"{path(hub, 'triage')}/hook", headers=hub[who]).status_code == 403, who
    on = client.post(f"{path(hub, 'triage')}/hook", headers=hub["owner"])
    assert on.status_code == 200, on.text
    hook = on.json()
    assert hook["rotated"] is False and hook["secret"].startswith("evx_")
    assert hook["path"].startswith("/v1/hooks/cron/") and hook["url"] == f"https://hub.test{hook['path']}"
    shown = client.get(path(hub, "triage"), headers=hub["owner"])
    assert shown.json()["hook"] is True and hook["secret"] not in shown.text
    assert hook["secret"] not in client.get(path(hub), headers=hub["admin"]).text
    again = client.post(f"{path(hub, 'triage')}/hook", headers=hub["owner"]).json()
    assert again["rotated"] is True and again["path"] == hook["path"] and again["secret"] != hook["secret"]
    refusal(deliver(client, hook, signed(hook["secret"])))
    assert deliver(client, again, signed(again["secret"])).status_code == 202
    command = {"cron": "*/5 * * * *", "kind": "command", "command": "make test"}
    assert client.put(path(hub, "tests"), json=command, headers=hub["owner"]).status_code == 200
    assert client.post(f"{path(hub, 'tests')}/hook", headers=hub["owner"]).status_code == 422
    assert {"cron.hook-on", "cron.hook-rotate"} <= {row[0] for row in audit_rows(hub_db, "cron")}
    a = tables.audit
    fires = sql(hub_db, select(a.c.actor_id, a.c.target).where(a.c.action == "cron.hook-fire"))
    assert fires == [(None, f"{hub['project']} cron=triage")]


@needs_pg
def test_bad_missing_replayed_or_stale_deliveries_get_the_same_401_and_fire_nothing(client, hub):
    hook = turned_on(client, hub)
    secret = hook["secret"]
    stale = int(time.time()) - 301
    cases = {
        "missing": {"Content-Type": "application/json"},
        "no signature": {k: v for k, v in signed(secret).items() if k != "X-Evo-Signature"},
        "no delivery id": {k: v for k, v in signed(secret).items() if k != "X-Evo-Delivery"},
        "wrong secret": signed("evx_" + "A" * 43),
        "stale": signed(secret, at=stale),
        "future": signed(secret, at=int(time.time()) + 301),
        "body changed": signed(secret, body=b"{}"),
        "bad timestamp": {**signed(secret), "X-Evo-Timestamp": "soon"},
    }
    answers = [refusal(deliver(client, hook, headers)) for headers in cases.values()]
    unknown = {**hook, "path": "/v1/hooks/cron/" + "x" * 32}
    answers.append(refusal(deliver(client, unknown, signed(secret))))
    assert all(answer == answers[0] for answer in answers), answers
    assert "signature" in answers[0]["message"] and "timestamp" in answers[0]["message"]
    jid = job_id(client, hub["project"], "triage")
    assert fires_of(client, jid) == []
    first = signed(secret, delivery="delivery-1")
    assert deliver(client, hook, first).status_code == 202
    assert refusal(deliver(client, hook, first)) == answers[0]
    assert refusal(deliver(client, hook, {**first, "X-Evo-Delivery": "delivery-2"})) == answers[0]
    retried = signed(secret, delivery="delivery-1")
    assert refusal(deliver(client, hook, retried)) == answers[0]
    assert len(fires_of(client, jid)) == 1


@needs_pg
def test_a_delivery_fires_through_the_cron_pass_as_run_now_does(client, hub):
    agent_worker(client, hub)
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    accepted = deliver(client, hook, signed(hook["secret"]))
    assert accepted.status_code == 202, accepted.text
    pending = deliver(client, hook, signed(hook["secret"], body=b'{"n": 2}'), b'{"n": 2}')
    assert pending.status_code == 409 and "next pass" in pending.json()["message"]
    assert fired(client, datetime.now(UTC)) == [{"started": 1}]
    ((_, manual, outcome, _, run_id),) = fires_of(client, jid)
    assert (manual, outcome) == (True, "started")
    assert runs_of(client, jid) == [(run_id, "chat", "queued", "owner", "machine")]
    (fire,) = client.get(f"{path(hub, 'triage')}/fires", headers=hub["reader"]).json()
    assert (fire["hook"], fire["actor"], fire["id"]) == (True, None, accepted.json()["fire_id"])
    assert deliver(client, hook, signed(hook["secret"], body=b'{"n": 3}'), b'{"n": 3}').status_code == 202
    assert fired(client, datetime.now(UTC)) == [{"busy": 1}], "the run of the fire before is still queued"


@needs_pg
def test_a_paused_job_a_hook_turned_off_or_a_deleted_job_fires_nothing(client, hub):
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    assert client.post(f"{path(hub, 'triage')}/pause", json={}, headers=hub["owner"]).status_code == 200
    paused = deliver(client, hook, signed(hook["secret"], delivery="d-1"))
    assert paused.status_code == 409 and "paused" in paused.json()["message"]
    assert client.post(f"{path(hub, 'triage')}/resume", json={}, headers=hub["owner"]).status_code == 200
    assert deliver(client, hook, signed(hook["secret"], delivery="d-1")).status_code == 202, "a refusal keeps no id"
    assert client.delete(f"{path(hub, 'triage')}/hook", headers=hub["reader"]).status_code == 403
    off = client.delete(f"{path(hub, 'triage')}/hook", headers=hub["admin"])
    assert off.status_code == 200 and off.json()["hook"] is False
    refusal(deliver(client, hook, signed(hook["secret"])))
    assert len(fires_of(client, jid)) == 1
    again = turned_on(client, hub, "nightly")
    assert client.delete(path(hub, "nightly"), headers=hub["owner"]).status_code == 200
    refusal(deliver(client, again, signed(again["secret"])))


def deliveries_of(client, job_id: int) -> list[tuple]:
    from sqlalchemy import select

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    d = tables.cron_hook_deliveries
    return sql(live.database_of(client), select(d.c.delivery).where(d.c.job_id == job_id))


def changed_before_the_lock(monkeypatch, change) -> None:
    import asyncio

    from evo_agents.hub.server.cron.repository import store as cron_store

    original = cron_store.by_id
    pending = [change]

    async def by_id(conn, job_id, *, lock=False):
        if lock and pending:
            assert (await asyncio.to_thread(pending.pop())).status_code == 200
        return await original(conn, job_id, lock=lock)

    monkeypatch.setattr(cron_store, "by_id", by_id)


@needs_pg
@pytest.mark.parametrize("how", ["off", "rotated"])
def test_a_hook_turned_off_or_rotated_before_the_job_lock_fires_nothing_with_its_old_secret(
    client, hub, monkeypatch, how
):
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    generic = refusal(deliver(client, hook, signed("evx_" + "A" * 43)))
    rotated = {}

    def change():
        if how == "off":
            return client.delete(f"{path(hub, 'triage')}/hook", headers=hub["admin"])
        answer = client.post(f"{path(hub, 'triage')}/hook", headers=hub["owner"])
        rotated.update(answer.json())
        return answer

    changed_before_the_lock(monkeypatch, change)
    stale = signed(hook["secret"], delivery="d-1")
    assert refusal(deliver(client, hook, stale)) == generic
    assert deliveries_of(client, jid) == [] and fires_of(client, jid) == []
    assert refusal(deliver(client, hook, signed(hook["secret"], delivery="d-2"))) == generic
    if how == "off":
        assert client.get(path(hub, "triage"), headers=hub["owner"]).json()["hook"] is False
        return
    assert rotated["rotated"] is True and rotated["path"] == hook["path"]
    fresh = signed(rotated["secret"], delivery="d-3")
    assert deliver(client, hook, fresh).status_code == 202
    assert refusal(deliver(client, hook, fresh)) == generic
    assert deliveries_of(client, jid) == [("d-3",)] and len(fires_of(client, jid)) == 1


@needs_pg
def test_a_job_of_another_project_neither_takes_this_jobs_secret_nor_lets_its_writers_turn_it_on(client, hub):
    from tests.hub.test_runs import OTHER, STRANGER, WRITER, registration

    admin = hub["hub_admin"]
    assert client.put(f"/v1/projects/{OTHER_PROJECT}", json=registration(), headers=admin).status_code == 200
    for login, grant in ((OTHER, WRITER), (STRANGER, {"role": "admin", "max_level": "internal"})):
        granted = client.put(f"/v1/admin/projects/{OTHER_PROJECT}/grants/{login}", json=grant, headers=admin)
        assert granted.status_code == 200, granted.text
    agent = {"handle": "lumen-ops-pm", "name": "lumen-ops-pm"}
    made = client.post(f"/v1/projects/{OTHER_PROJECT}/agents", json=agent, headers=hub["admin"])
    assert made.status_code in (200, 201), made.text
    ours = turned_on(client, hub)
    theirs = turned_on(client, {**hub, "project": OTHER_PROJECT}, headers="other", agent="lumen-ops-pm")
    assert ours["path"] != theirs["path"]
    refusal(deliver(client, ours, signed(theirs["secret"])))
    refusal(deliver(client, theirs, signed(ours["secret"])))
    assert client.post(f"/v1/projects/{OTHER_PROJECT}/cron-jobs/triage/hook", headers=hub["owner"]).status_code in (
        403,
        404,
    )
    assert fires_of(client, job_id(client, hub["project"], "triage")) == []
    assert deliver(client, theirs, signed(theirs["secret"])).status_code == 202
    assert len(fires_of(client, job_id(client, OTHER_PROJECT, "triage"))) == 1


@needs_pg
def test_the_secret_never_reaches_a_log_and_the_hook_path_is_masked(client, hub, caplog):
    from evo_agents.hub.log import scrub_log

    caplog.set_level(logging.DEBUG)
    hook = turned_on(client, hub)
    deliver(client, hook, signed(hook["secret"]))
    deliver(client, hook, signed("evx_" + "B" * 43))
    hook_id = hook["path"].rsplit("/", 1)[1]
    logged = caplog.text + "".join(str(record.__dict__) for record in caplog.records)
    assert hook["secret"] not in logged
    assert hook_id not in scrub_log(f"POST {hook['path']} 202") and hook_id not in scrub_log(hook["url"])


def test_a_core_plugin_named_cron_takes_no_hook_path():
    from fastapi import APIRouter

    from evo_agents.hub.server.plugins.service.extension import stray_hooks

    router = APIRouter()
    router.add_api_route("/v1/hooks/cron/{hook_id}", lambda: None, methods=["POST"])
    assert stray_hooks("cron", router, "") == ["/v1/hooks/cron/{hook_id}"]
    other = APIRouter()
    other.add_api_route("/v1/hooks/lumen/in", lambda: None, methods=["POST"])
    assert stray_hooks("lumen", other, "") == []


@needs_pg
def test_a_body_over_one_mebibyte_is_refused_with_or_without_its_length(client, hub):
    hook = turned_on(client, hub)
    big = b"x" * (1024 * 1024 + 1)
    assert deliver(client, hook, signed(hook["secret"], body=big), big).status_code == 413

    def chunks():
        for _ in range(17):
            yield b"x" * 65536

    streamed = client.post(hook["path"], content=chunks(), headers=signed(hook["secret"]))
    assert streamed.status_code == 413 and "content-length" not in streamed.request.headers
    assert fires_of(client, job_id(client, hub["project"], "triage")) == []


def github_signed(secret: str, *, delivery: str | None = None, body: bytes = BODY) -> dict:
    return {
        "X-GitHub-Event": "workflow_run",
        "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
        "X-Hub-Signature-256": webhook_events.body_signature(secret, body),
        "Content-Type": "application/json",
    }


def aged(client, job_id: int) -> None:
    from sqlalchemy import update

    from evo_agents.hub.tables import core as tables
    from tests.hub import live
    from tests.hub.live import sql

    d = tables.cron_hook_deliveries
    earlier = datetime.now(UTC) - timedelta(hours=1)
    sql(live.database_of(client), update(d).where(d.c.job_id == job_id).values(received_at=earlier))


@needs_pg
def test_a_github_signed_delivery_fires_once_and_its_id_is_never_taken_again(client, hub):
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    first = github_signed(hook["secret"], delivery="72d3162e-cc78-11e3-81ab-4c9367dc0958")
    accepted = deliver(client, hook, first)
    assert accepted.status_code == 202, accepted.text
    (fire,) = client.get(f"{path(hub, 'triage')}/fires", headers=hub["reader"]).json()
    assert (fire["hook"], fire["actor"], fire["id"]) == (True, None, accepted.json()["fire_id"])
    generic = refusal(deliver(client, hook, signed("evx_" + "A" * 43)))
    assert refusal(deliver(client, hook, first)) == generic
    assert refusal(deliver(client, hook, {**first, "X-GitHub-Delivery": str(uuid.uuid4())})) == generic
    aged(client, jid)
    assert refusal(deliver(client, hook, first)) == generic
    assert refusal(deliver(client, hook, {**first, "X-GitHub-Delivery": str(uuid.uuid4())})) == generic
    other = b'{"action":"requested"}'
    reused = github_signed(hook["secret"], delivery=first["X-GitHub-Delivery"], body=other)
    assert refusal(deliver(client, hook, reused, other)) == generic
    assert len(fires_of(client, jid)) == 1
    assert deliveries_of(client, jid) == [("github:" + first["X-GitHub-Delivery"],)]


@needs_pg
def test_bad_or_missing_github_headers_get_the_same_401_and_fire_nothing(client, hub):
    hook = turned_on(client, hub)
    secret = hook["secret"]
    generic = refusal(deliver(client, hook, signed("evx_" + "A" * 43)))
    good = github_signed(secret)
    evo = signed(secret)
    as_github = evo["X-Evo-Timestamp"].encode() + b"." + BODY
    cases = {
        "wrong secret": github_signed("evx_" + "A" * 43),
        "body changed": github_signed(secret, body=b"{}"),
        "no signature": {k: v for k, v in good.items() if k != "X-Hub-Signature-256"},
        "no delivery id": {k: v for k, v in good.items() if k != "X-GitHub-Delivery"},
        "delivery id with a space": {**good, "X-GitHub-Delivery": "72d3162e cc78"},
        "delivery id too long": {**good, "X-GitHub-Delivery": "d" * 201},
        "empty signature": {**good, "X-Hub-Signature-256": ""},
        "sha1 signature": {**good, "X-Hub-Signature-256": good["X-Hub-Signature-256"].replace("sha256=", "sha1=")},
    }
    for name, headers in cases.items():
        assert refusal(deliver(client, hook, headers)) == generic, name
    replayed = {"X-GitHub-Delivery": str(uuid.uuid4()), "X-Hub-Signature-256": evo["X-Evo-Signature"]}
    assert refusal(deliver(client, hook, replayed, as_github)) == generic
    unknown = {**hook, "path": "/v1/hooks/cron/" + "x" * 32}
    assert refusal(deliver(client, unknown, good)) == generic
    assert fires_of(client, job_id(client, hub["project"], "triage")) == []


@needs_pg
def test_github_and_evo_deliveries_share_the_cap_the_pause_and_the_rotation(client, hub):
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    big = b"{" + b"x" * (1024 * 1024)
    assert deliver(client, hook, github_signed(hook["secret"], body=big), big).status_code == 413
    assert client.post(f"{path(hub, 'triage')}/pause", json={}, headers=hub["owner"]).status_code == 200
    first = github_signed(hook["secret"])
    paused = deliver(client, hook, first)
    assert paused.status_code == 409 and "paused" in paused.json()["message"]
    assert client.post(f"{path(hub, 'triage')}/resume", json={}, headers=hub["owner"]).status_code == 200
    assert deliver(client, hook, first).status_code == 202, "a refusal keeps no id"
    evo = signed(hook["secret"], body=b'{"n": 2}')
    assert deliver(client, hook, evo, b'{"n": 2}').status_code == 409, "the GitHub fire still waits"
    both = {**signed(hook["secret"], body=b'{"n": 3}'), **github_signed("evx_" + "A" * 43, body=b'{"n": 3}')}
    assert deliver(client, hook, both, b'{"n": 3}').status_code == 409, "X-Evo-Signature wins over GitHub's"
    rotated = client.post(f"{path(hub, 'triage')}/hook", headers=hub["owner"]).json()
    assert rotated["rotated"] is True and deliveries_of(client, jid) == []
    assert len(fires_of(client, jid)) == 1


@needs_pg
def test_a_github_ping_is_verified_answered_204_and_fires_nothing(client, hub):
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    before = unread(client.get(path(hub, "triage"), headers=hub["reader"]).json())
    ping = {**github_signed(hook["secret"]), "X-GitHub-Event": "ping"}
    answered = deliver(client, hook, ping)
    assert answered.status_code == 204, answered.text
    assert answered.content == b""
    assert fires_of(client, jid) == []
    assert unread(client.get(path(hub, "triage"), headers=hub["reader"]).json()) == before
    assert deliveries_of(client, jid) == [("github:" + ping["X-GitHub-Delivery"],)]
    generic = refusal(deliver(client, hook, signed("evx_" + "A" * 43)))
    assert refusal(deliver(client, hook, {**ping, "X-GitHub-Event": "push"})) == generic
    assert refusal(deliver(client, hook, {**ping, "X-GitHub-Delivery": str(uuid.uuid4())})) == generic
    assert fires_of(client, jid) == []


@needs_pg
def test_a_ping_with_a_bad_or_missing_signature_gets_the_same_401(client, hub):
    hook = turned_on(client, hub)
    generic = refusal(deliver(client, hook, signed("evx_" + "A" * 43)))
    good = {**github_signed(hook["secret"]), "X-GitHub-Event": "ping"}
    cases = {
        "wrong secret": {**github_signed("evx_" + "A" * 43), "X-GitHub-Event": "ping"},
        "no signature": {k: v for k, v in good.items() if k != "X-Hub-Signature-256"},
        "no delivery id": {k: v for k, v in good.items() if k != "X-GitHub-Delivery"},
        "delivery id too long": {**good, "X-GitHub-Delivery": "d" * 201},
    }
    for name, headers in cases.items():
        assert refusal(deliver(client, hook, headers)) == generic, name
    unknown = {**hook, "path": "/v1/hooks/cron/" + "x" * 32}
    assert refusal(deliver(client, unknown, good)) == generic
    assert fires_of(client, job_id(client, hub["project"], "triage")) == []


@needs_pg
def test_any_other_github_event_or_none_still_fires_and_a_paused_job_takes_a_ping(client, hub):
    hook = turned_on(client, hub)
    jid = job_id(client, hub["project"], "triage")
    assert client.post(f"{path(hub, 'triage')}/pause", json={}, headers=hub["owner"]).status_code == 200
    ping = {**github_signed(hook["secret"]), "X-GitHub-Event": "ping"}
    assert deliver(client, hook, ping).status_code == 204
    assert client.post(f"{path(hub, 'triage')}/resume", json={}, headers=hub["owner"]).status_code == 200
    pushed = b'{"ref":"refs/heads/main"}'
    push = {**github_signed(hook["secret"], body=pushed), "X-GitHub-Event": "push"}
    assert deliver(client, hook, push, pushed).status_code == 202
    assert len(fires_of(client, jid)) == 1
    other = turned_on(client, hub, "nightly")
    unnamed = {k: v for k, v in github_signed(other["secret"]).items() if k != "X-GitHub-Event"}
    assert deliver(client, other, unnamed).status_code == 202
    assert len(fires_of(client, job_id(client, hub["project"], "nightly"))) == 1


@needs_pg
def test_only_the_newest_github_deliveries_are_kept_and_they_still_refuse_a_replay(client, hub, monkeypatch):
    from evo_agents.hub.server.cron.repository import hooks as store

    monkeypatch.setattr(store, "GITHUB_KEPT", 3)
    hook = turned_on(client, hub)
    other = turned_on(client, hub, "nightly")
    jid, oid = job_id(client, hub["project"], "triage"), job_id(client, hub["project"], "nightly")
    elsewhere = {**github_signed(other["secret"]), "X-GitHub-Event": "ping"}
    assert deliver(client, other, elsewhere).status_code == 204
    evo = signed(hook["secret"], body=b'{"n": 0}')
    assert deliver(client, hook, evo, b'{"n": 0}').status_code == 202
    pings = []
    for n in range(5):
        body = b'{"zen": %d}' % n
        pings.append(({**github_signed(hook["secret"], body=body), "X-GitHub-Event": "ping"}, body))
        assert deliver(client, hook, *pings[-1]).status_code == 204
    github = sorted(d for (d,) in deliveries_of(client, jid) if d.startswith("github:"))
    assert github == sorted("github:" + h["X-GitHub-Delivery"] for h, _ in pings[2:])
    assert (evo["X-Evo-Delivery"],) in deliveries_of(client, jid)
    assert deliveries_of(client, oid) == [("github:" + elsewhere["X-GitHub-Delivery"],)]
    generic = refusal(deliver(client, hook, signed("evx_" + "A" * 43)))
    recent, body = pings[2]
    assert refusal(deliver(client, hook, {**recent, "X-GitHub-Event": "push"}, body)) == generic
    assert refusal(deliver(client, hook, {**recent, "X-GitHub-Delivery": str(uuid.uuid4())}, body)) == generic
    assert len(fires_of(client, jid)) == 1
    assert deliver(client, hook, *pings[0]).status_code == 204, "a delivery past the bound is forgotten"
    assert len([d for (d,) in deliveries_of(client, jid) if d.startswith("github:")]) == 3
