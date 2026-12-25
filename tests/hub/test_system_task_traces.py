from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.system import spec as system_spec
from tests.hub.test_system_traces import invoked, put_system, spans_of, traces_path
from tests.hub.test_task_runs import (  # noqa: F401
    app_key,
    client,
    enabled,
    handed,
    hub,
    plugin_key,
)

SPEC = {
    "schema": system_spec.SCHEMA,
    "name": "Issue desk",
    "purpose": "Fix the issues the tracker sends.",
    "nodes": [
        {"id": "in", "kind": "entry"},
        {"id": "tracker", "kind": "service", "label": "Tracker"},
        {"id": "triage", "kind": "agent", "profile": "triager"},
    ],
    "edges": [
        {"from": "in", "to": "triage", "kind": "interacts"},
        {"from": "tracker", "to": "triage", "kind": "feeds", "description": "each new issue"},
    ],
}


def dispatched(client, key: dict, **body) -> int:
    return handed(client, key, title="Issue 7", **body)["run_id"]


def test_a_task_of_an_agent_a_service_feeds_opens_a_trace_and_the_next_task_joins_it(client, hub, hub_db):
    enabled(client, hub["owner"])
    put_system(client, hub["owner"], SPEC, "desk")
    key = plugin_key(client, hub["plugin_id"])
    first = dispatched(client, key)
    opened = invoked(hub_db, first)
    assert (opened["from_node"], opened["node"], opened["off_design"]) == ("tracker", "triage", False)
    second = invoked(hub_db, dispatched(client, key, follows=first))
    assert (second["trace_id"], second["parent_id"]) == (opened["trace_id"], opened["id"])
    assert (second["from_node"], second["off_design"]) == ("triage", True)
    listed = client.get(traces_path("desk"), headers=hub["reader"]).json()
    assert [(t["title"], t["chat_id"], t["runs"]) for t in listed] == [("Issue 7", None, 2)]


def test_a_task_of_an_agent_no_service_feeds_opens_no_trace(client, hub, hub_db):
    enabled(client, hub["owner"])
    spec = {**SPEC, "edges": SPEC["edges"][:1]}
    put_system(client, hub["owner"], spec, "desk")
    dispatched(client, plugin_key(client, hub["plugin_id"]))
    assert spans_of(hub_db) == []


def test_a_followed_run_that_is_no_task_of_the_plugin_opens_its_own_trace(client, hub, hub_db):
    enabled(client, hub["owner"])
    put_system(client, hub["owner"], SPEC, "desk")
    run = invoked(hub_db, dispatched(client, plugin_key(client, hub["plugin_id"]), follows=987654))
    assert (run["from_node"], run["parent_id"]) == ("tracker", None)
