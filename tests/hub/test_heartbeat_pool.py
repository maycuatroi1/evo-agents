from __future__ import annotations

import time

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

from evo_agents.hub.server.app import create_app  # noqa: E402
from tests.hub import live  # noqa: E402
from tests.hub.test_runs import add_worker, beat, claim, hub  # noqa: E402, F401 (fixtures)

POOL_TIMEOUT = 3.0


@pytest.fixture
def client(hub_db, tmp_path, github):
    config = live.hub_config(
        hub_db, tmp_path, github, pool_max_size=2, pool_timeout=POOL_TIMEOUT, heartbeat_pool_size=2
    )
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


@pytest.mark.wall_clock
def test_heartbeats_and_claims_get_a_connection_while_the_main_pool_is_held(client, hub):  # noqa: F811
    worker = add_worker(client, hub["owner"], "mac-mini")
    pool = client.app.state.pool
    held = [client.portal.call(pool.getconn) for _ in range(pool.max_size)]
    try:
        started = time.monotonic()
        beat(client, worker)
        assert claim(client, worker) is None
        assert time.monotonic() - started < POOL_TIMEOUT
        health = client.get("/v1/health")
        assert health.status_code == 503
        body = health.json()
        assert (body["db"], body["heartbeat_db"], body["failed"]) == ("unavailable", "ok", ["db"])
        assert body["pools"]["api"]["available"] == 0 and body["pools"]["heartbeat"]["max"] == 2
    finally:
        for conn in held:
            client.portal.call(pool.putconn, conn)
    body = client.get("/v1/health").json()
    assert (body["status"], body["heartbeat_db"]) == ("ok", "ok")


@pytest.mark.wall_clock
def test_health_stays_ok_while_the_heartbeat_pool_is_held(client, hub):  # noqa: F811
    pool = client.app.state.heartbeat_pool
    held = [client.portal.call(pool.getconn) for _ in range(pool.max_size)]
    try:
        started = time.monotonic()
        health = client.get("/v1/health")
        assert time.monotonic() - started < POOL_TIMEOUT
        body = health.json()
        assert health.status_code == 200
        assert (body["status"], body["db"], body["heartbeat_db"], body["failed"]) == ("ok", "ok", "busy", [])
        assert body["pools"]["heartbeat"]["available"] == 0
    finally:
        for conn in held:
            client.portal.call(pool.putconn, conn)
    assert client.get("/v1/health").json()["heartbeat_db"] == "ok"


def _fail_heartbeat_check(monkeypatch, client, error):
    from evo_agents.hub.server.hub_admin.routes import health as route

    real = route.schema_revision
    engine = client.app.state.heartbeat_engine

    async def check(target, timeout):
        if target is engine:
            raise error
        return await real(target, timeout)

    monkeypatch.setattr(route, "schema_revision", check)


def test_health_is_unavailable_when_the_heartbeat_pool_cannot_connect(client, hub, monkeypatch):  # noqa: F811
    import psycopg_pool
    from sqlalchemy import exc as sa_exc

    _fail_heartbeat_check(
        monkeypatch, client, sa_exc.OperationalError("select 1", {}, psycopg_pool.PoolTimeout("none"))
    )
    health = client.get("/v1/health")
    body = health.json()
    assert health.status_code == 503
    assert (body["status"], body["db"], body["heartbeat_db"]) == ("unavailable", "ok", "unavailable")


def test_health_is_unavailable_on_an_error_it_cannot_classify(client, hub, monkeypatch):  # noqa: F811
    _fail_heartbeat_check(monkeypatch, client, RuntimeError("unknown"))
    health = client.get("/v1/health")
    assert health.status_code == 503
    assert health.json()["heartbeat_db"] == "unavailable"
