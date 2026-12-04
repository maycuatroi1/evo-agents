"""``GET /v1/health/ready`` (plan hub-deploy-zero-downtime, criterion a3): 503 until the api opened and warmed the
graphs it needs, then 200 for good, through an outage of Postgres, until it is drained; and the warm takes the
projects the process before it held, from the file it left in the snapshot directory."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import replace

import pytest

pytest.importorskip("sqlalchemy")  # macOS and Windows install no hub-server extra

import httpx
from fastapi import FastAPI

from evo_agents.hub.kg.serve import snapshots as kg_snapshots
from evo_agents.hub.server import readiness
from evo_agents.hub.server.hub_admin.routes import health
from tests.hub import pg

needs_pg = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)


class Coordinator:
    """What Readiness reads of a SnapshotCoordinator."""

    def __init__(self, warming: list[int]) -> None:
        self.warming, self.held = warming, set()

    def unwarmed(self) -> list[int]:
        return [p for p in self.warming if p not in self.held]


class Broken:
    """A database or blob store that no longer answers."""

    def __getattr__(self, name):
        raise AssertionError(f"the ready route touched {name}")


def test_ready_waits_for_the_warm_then_stays_ready_until_drained():
    app = FastAPI()
    app.include_router(health.router)

    async def run():
        gate = asyncio.Event()
        coordinator = Coordinator([3, 5])
        warm = asyncio.get_running_loop().create_task(gate.wait())
        app.state.readiness = readiness.Readiness()
        seen = []
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://hub") as client:
            seen.append(await client.get("/v1/health/ready"))  # before the lifespan opened
            app.state.readiness.open(coordinator, warm, deadline=30)
            coordinator.held.add(3)
            seen.append(await client.get("/v1/health/ready"))  # warming
            coordinator.held.add(5)
            gate.set()
            await asyncio.sleep(0.05)
            app.state.engine = app.state.blobs = Broken()  # Postgres and R2 away: nothing the route reads
            seen.append(await client.get("/v1/health/ready"))
            app.state.readiness.drain()
            seen.append(await client.get("/v1/health/ready"))
            await app.state.readiness.close()
        return seen

    starting, warming, ready, draining = asyncio.run(run())
    assert starting.status_code == 503 and starting.json()["status"] == "starting"
    assert warming.status_code == 503 and warming.json() == {"status": "starting", "kg_warmed": 1, "kg_pending": 1}
    assert ready.status_code == 200 and ready.json() == {"status": "ready", "kg_warmed": 2, "kg_pending": 0}
    assert draining.status_code == 503 and draining.json()["status"] == "draining"
    assert all(r.headers["cache-control"] == "no-store" for r in (starting, ready, draining))


def test_ready_past_the_deadline_logs_the_projects_not_warmed(caplog):
    async def run():
        coordinator = Coordinator([7, 9])
        coordinator.held.add(9)
        never = asyncio.get_running_loop().create_task(asyncio.Event().wait())
        ready = readiness.Readiness()
        ready.open(coordinator, never, deadline=0.05)
        await asyncio.sleep(0.2)
        state = ready.state
        await ready.close()
        never.cancel()
        return state

    with caplog.at_level(logging.WARNING, logger=readiness.__name__):
        assert asyncio.run(run()) == "ready"
    record = next(r for r in caplog.records if r.getMessage() == "ready before the kg warm finished")
    assert record.unwarmed == [7]


def test_a_failed_warm_still_leaves_the_api_ready():
    async def run():
        async def fail():
            raise RuntimeError("the tables could not be read")

        warm = asyncio.get_running_loop().create_task(fail())
        ready = readiness.Readiness()
        ready.open(Coordinator([]), warm, deadline=5)
        await asyncio.sleep(0.05)
        return ready.state

    assert asyncio.run(run()) == "ready"


def test_the_drain_signal_turns_the_api_away():
    async def run():
        ready = readiness.Readiness()
        ready.open()
        if not ready._signal:
            await ready.close()
            pytest.skip("the loop runs outside the main thread here: no signal handler")
        os.kill(os.getpid(), readiness.DRAIN_SIGNAL)
        await asyncio.sleep(0.05)
        state = ready.state
        await ready.close()
        return state

    assert asyncio.run(run()) == "draining"


class Conn:
    """A connection whose kg_graph_heads holds a main graph for ``graphs``."""

    def __init__(self, graphs: set[int]) -> None:
        self.graphs = graphs

    async def scalars(self, query):
        graphs = self.graphs

        class Found:
            def all(self):
                return sorted(graphs)

        return Found()


class Engine:
    def __init__(self, graphs: set[int]) -> None:
        self.graphs = graphs

    def connect(self):
        conn = Conn(self.graphs)

        class Connected:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return Connected()


def test_the_warm_takes_the_projects_the_api_before_it_held(tmp_path, monkeypatch):
    """The api before writes HELD_FILE as it holds snapshots; the next one warms those still with a graph, the read
    last first, instead of the one searched most."""
    monkeypatch.setattr(kg_snapshots, "memory_limit", lambda: None)
    loaded = []

    async def load(engine, project_id):
        loaded.append(project_id)
        return kg_snapshots.Held(1, None)

    monkeypatch.setattr(kg_snapshots, "load", load)

    async def run():
        before = kg_snapshots.SnapshotCoordinator(Engine(set()), cache_dir=tmp_path)
        for project_id in (4, 2, 8):  # read least recently first
            before._keep(project_id, kg_snapshots.Held(1, None))
        written = json.loads((tmp_path / kg_snapshots.HELD_FILE).read_text())["projects"]
        after = kg_snapshots.SnapshotCoordinator(Engine({2, 4}), cache_dir=tmp_path)  # 8 lost its graph
        try:
            await after.warm(delay=0)
            return written, after.warming, list(after._held), after.unwarmed()
        finally:
            await after.close()

    written, warming, held, unwarmed = asyncio.run(run())
    assert written == [4, 2, 8]
    assert warming == [2, 4] and loaded == [2, 4] and held == [2, 4] and unwarmed == []


def test_an_unreadable_held_file_falls_back_to_the_projects_searched_most(tmp_path):
    (tmp_path / kg_snapshots.HELD_FILE).write_text("{not json")
    assert kg_snapshots.SnapshotCoordinator(cache_dir=tmp_path)._held_before() == []
    assert kg_snapshots.SnapshotCoordinator(cache_dir=None)._held_before() == []


@needs_pg
def test_the_api_is_ready_once_open_and_stays_ready_while_postgres_is_away(hub_db, tmp_path):
    from fastapi.testclient import TestClient

    from evo_agents.hub.config.core import HubConfig
    from evo_agents.hub.server.app import create_app

    config = HubConfig(dsn=hub_db.dsn, data_dir=tmp_path / "cache", pool_min_size=1, pool_max_size=3, pool_timeout=5.0)
    app = create_app(replace(config, kg_snapshot_dir=tmp_path / "snapshots"))
    unopened = TestClient(app).get("/v1/health/ready")  # no lifespan: public, and not ready
    assert unopened.status_code == 503 and unopened.json()["status"] == "starting"
    with TestClient(app) as client:
        deadline = time.monotonic() + 30
        while (response := client.get("/v1/health/ready")).status_code != 200:
            assert time.monotonic() < deadline, response.json()
            time.sleep(0.1)
        pg.set_reachable(hub_db, False)
        try:
            assert client.get("/v1/health").status_code == 503
            assert client.get("/v1/health/ready").status_code == 200
        finally:
            pg.set_reachable(hub_db, True)
        app.state.readiness.drain()
        assert client.get("/v1/health/ready").json()["status"] == "draining"
    assert "/v1/health/ready" in app.openapi()["paths"]
