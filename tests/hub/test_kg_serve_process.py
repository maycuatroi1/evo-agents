"""The KG serving process (``evo-agents hub kg-serve``, plan kg-search-fast-under-load): with EVO_HUB_KG_SERVE_URL the
api decides each kg_* read and forwards it; kg-serve answers it from its own snapshot under the ceiling it was given.
The route, the answer's shape, its timing and the read rule stay what they are when the api answers itself."""

from __future__ import annotations

import dataclasses
import os
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime

import httpx
import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.access import ProjectRules
from evo_agents.hub.kg.serve.graph import BuiltGraph
from evo_agents.hub.kg.serve.wire import SECRET_HEADER, Call, WireError
from evo_agents.kg import settings as kg_settings
from tests.hub import test_kg
from tests.hub.test_kg import Machine, call_tool, doc, open_hub, push, run_jobs, tool_ok
from tests.hub.test_kg_postgres_build import project_id

SECRET = "lumen-kg-serve-secret-of-32-chars-at-least"
# `evo-agents hub kg-serve`, its answers cut at the characters of argv[1] when that is a number (a test reads the rest
# with kg_more)
START = (
    "import sys; from evo_agents.kg.serve import core; from evo_agents.cli import main; "
    "core.CAP_CHARS = int(sys.argv.pop(1)) if sys.argv[1].isdigit() else core.CAP_CHARS; sys.exit(main(sys.argv[1:]))"
)


def test_a_call_goes_over_the_wire_as_json_and_comes_back_the_same():
    rules = ProjectRules(
        "northwind",
        ["public", "internal", "secret"],
        ["anywhere", "office"],
        [
            {"id": "agent", "kind": "agent-session", "clearance": {"level": "internal"}},
            {"id": "hub", "kind": "hub", "clearance": {"level": "secret", "location": "office"}},
        ],
    )
    ceiling = rules.ceiling("internal", "agent", frozenset({"lumen-ops"}))
    graph = BuiltGraph(7, None, None, "c0ffee", 12, 30, datetime(2026, 12, 1, tzinfo=UTC), {"model": "m"})
    tuning = dataclasses.replace(kg_settings.Tuning(), bm25_name=3.0, walk={"alpha": 0.2})
    call = Call("northwind", 4, rules.policy, ceiling, "agent", [graph], (11, "northwind"), "kg_search", {"query": "q"})
    call.explore, call.tuning, call.named, call.branch = True, tuning, {"ops": frozenset({"docs"})}, "draft"
    back = Call.of(call.to_json())
    assert back.ceiling == ceiling and back.graphs == [graph] and back.tuning == tuning
    assert (back.owner, back.named, back.branch, back.explore) == (
        (11, "northwind"),
        {"ops": frozenset({"docs"})},
        "draft",
        True,
    )
    assert back.policy.levels == rules.policy.levels and back.policy.locations == rules.policy.locations
    assert back.policy.sinks == rules.policy.sinks  # the clearances, by level and location, are the same
    with pytest.raises(WireError):
        Call.of({"project": "northwind"})


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def served_hub(request, hub_db, tmp_path, s3, monkeypatch):
    """The hub with a kg-serve process of its own, started as `hub kg-serve` is, and the api forwarding to it; with a
    parameter, kg-serve cuts its answers at that many characters."""
    cap = [str(request.param)] if hasattr(request, "param") else []
    port = _port()
    env = {
        **os.environ,
        "EVO_HUB_KG_SERVE_SECRET": SECRET,
        "EVO_HUB_KG_SNAPSHOT_DIR": str(tmp_path / "snapshots"),
        "EVO_HUB_POOL_MAX_SIZE": "4",
    }
    log = (tmp_path / "kg-serve.log").open("w")
    process = subprocess.Popen(
        [sys.executable, "-c", START, *cap, "hub", "kg-serve", "--dsn", hub_db.dsn, "--data-dir", str(tmp_path / "ks")]
        + ["--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{url}/v1/health/live", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert process.poll() is None and time.monotonic() < deadline, (tmp_path / "kg-serve.log").read_text()
            time.sleep(0.2)
        made = test_kg.make_config

        def make_config(db, data_dir, s3):
            return dataclasses.replace(made(db, data_dir, s3), kg_serve_url=url, kg_serve_secret=SECRET)

        monkeypatch.setattr(test_kg, "make_config", make_config)
        client, found = open_hub(hub_db, tmp_path, s3)
        found.kg_serve_url = url
        try:
            yield found
        finally:
            client.__exit__(None, None, None)
    finally:
        process.terminate()
        process.wait(15)
        log.close()


def test_the_api_forwards_kg_calls_and_kg_serve_answers_them_under_the_reader_s_grant(served_hub, tmp_path):
    hub = served_hub
    assert hub.app.state.kg_serve is not None
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the lumen app works."), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)

    deadline = time.monotonic() + 60
    while (response := call_tool(hub, "kg_search", {"query": "guide"})).status_code == 503:
        assert time.monotonic() < deadline, response.text  # kg-serve's first load of the project
        time.sleep(0.5)
    assert response.status_code == 200, response.text
    found = response.json()
    assert found["structuredContent"]["results"]
    timing = found["structuredContent"]["timing_ms"]
    assert {"db", "policy", "serve", "thread", "snapshot", "total"} <= set(timing), timing
    assert "serve;dur=" in response.headers["Server-Timing"]
    assert hub.app.state.kg_snapshots.loading(project_id(hub)) is None  # the api loaded nothing
    assert not hub.app.state.kg_snapshots.report(project_id(hub))["loads"]

    # the read rule is the api's: carol's grant stops at public, the docs are internal
    assert tool_ok(hub, "kg_search", {"query": "guide"}, member="carol")["structuredContent"]["results"] == []
    undeclared = call_tool(hub, "kg_search", {"query": "guide"}, sink="codex@openai").json()
    assert undeclared["isError"] and "not declared" in undeclared["content"][0]["text"]

    status = tool_ok(hub, "kg_status")["structuredContent"]
    loads = status["snapshot"]["loads"]  # kg-serve's own report
    assert loads and loads[0]["path"] == "whole" and loads[0]["s"] <= 60

    unknown_branch = tool_ok_or_error(hub, "kg_search", {"query": "guide", "branch": "lumen-draft"})
    assert unknown_branch["isError"] and "branch" in unknown_branch["content"][0]["text"]

    refused = httpx.post(f"{hub.kg_serve_url}/v1/call", json={}, headers={SECRET_HEADER: "not the secret"})
    assert refused.status_code == 401


@pytest.mark.parametrize("served_hub", [300], indirect=True)
def test_kg_more_of_a_cut_answer_is_read_from_kg_serve(served_hub, tmp_path, monkeypatch):
    hub = served_hub
    laptop = Machine(tmp_path, "laptop")
    laptop.sync("docs", doc("guide", "How the lumen app works."), doc("setup", "Install it."))
    assert push(hub, laptop).ok
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    deadline = time.monotonic() + 60
    while (response := call_tool(hub, "kg_context", {"query": "guide", "budget_tokens": 4000})).status_code == 503:
        assert time.monotonic() < deadline, response.text
        time.sleep(0.5)
    cut = response.json()
    handle = cut["structuredContent"]["handle"]  # kg-serve cut it: the handle is kg-serve's
    assert not hub.app.state.kg_handles.holds((1, "alpha"), handle)
    other = call_tool(hub, "kg_more", {"handle": handle}, member="dave").json()
    assert other["isError"] and "unknown or expired handle" in other["content"][0]["text"]
    more = tool_ok(hub, "kg_more", {"handle": handle})
    assert more["content"][0]["text"]


def tool_ok_or_error(hub, tool: str, arguments: dict) -> dict:
    response = call_tool(hub, tool, arguments)
    assert response.status_code == 200, response.text
    return response.json()
