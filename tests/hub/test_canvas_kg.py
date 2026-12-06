from __future__ import annotations

from importlib.metadata import EntryPoint

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.plugins import core
from evo_agents.plugins.core import ENTRY_POINT_GROUP
from tests.hub import live
from tests.hub.test_kg import PROJECT, build_rows, call_tool, grant, open_hub, put_plan, tool_ok
from tests.hub.test_srs_tasks_plugin_kg import (
    PLAN,
    STEP,
    TICKET,
    USE_CASE,
    approve_sample,
    machine,
    node,
    queued,
    run_and_serve,
)

CORE = {
    "srs": EntryPoint("srs", "evo_agents.hub.server.srs:MANIFEST", ENTRY_POINT_GROUP),
    "tasks": EntryPoint("tasks", "evo_agents.hub.server.tasks:MANIFEST", ENTRY_POINT_GROUP),
    "canvas": EntryPoint("canvas", "evo_agents.hub.server.canvas:MANIFEST", ENTRY_POINT_GROUP),
}
SLUG = "northwind-pantry"
CANVAS = f"plugin.canvas:canvas:{SLUG}"
CLAIM = "claim:CL-1"
STOCKOUTS = "pantry.stock.outs_per_week"
SIGNAL_KEY = f"signalkey:{STOCKOUTS}"


@pytest.fixture
def plugins_core(monkeypatch):
    points = [point for point in core.entry_points(group=ENTRY_POINT_GROUP) if point.name not in CORE]
    points += list(CORE.values())
    monkeypatch.setattr(core, "entry_points", lambda *, group: list(points) if group == ENTRY_POINT_GROUP else [])
    plugin_calls.core_registry.cache_clear()
    yield
    plugin_calls.core_registry.cache_clear()


@pytest.fixture
def hub(hub_db, tmp_path, s3, plugins_core):
    client, found = open_hub(hub_db, tmp_path, s3)
    try:
        grant(client, found.admin, "owner", "admin", "internal")
        found.owner = live.bearer(live.insert_token(hub_db, "owner"))
        for plugin, permissions in (("srs", []), ("tasks", ["plans:read"]), ("canvas", [])):
            enabled = client.post(
                f"/v1/projects/{PROJECT}/plugins/{plugin}/enable",
                json={"permissions": permissions},
                headers=found.owner,
            )
            assert enabled.status_code == 200, enabled.text
        key = {"name": STOCKOUTS, "kind": "number"}
        declared = client.post(f"/v1/projects/{PROJECT}/signal-keys", json=key, headers=found.owner)
        assert declared.status_code == 201, declared.text
        yield found
    finally:
        client.__exit__(None, None, None)


def canvas_post(hub, path: str, body: dict, member: str = "alice", expect: int = 200) -> dict:
    answer = hub.client.post(f"/v1/x/canvas/{PROJECT}/canvases{path}", json=body, headers=getattr(hub, member))
    assert answer.status_code == expect, answer.text
    return answer.json()


def test_canvas_plugin_graph_on_the_hub_traces_a_claim_to_its_use_case_task_and_step(hub, tmp_path):
    put_plan(hub, PLAN)
    machine(hub, tmp_path)
    run_and_serve(hub)
    approve_sample(hub)
    links = {"use_cases": ["UC ORD-1"], "steps": ["rollout#1"]}
    made = hub.client.post(
        f"/v1/x/tasks/{PROJECT}/tasks", json={"title": "Checkout", "links": links}, headers=hub.alice
    )
    assert made.status_code == 201, made.text
    run_and_serve(hub)
    assert queued(hub) == 0

    canvas_post(hub, "", {"slug": SLUG, "name": "Northwind Pantry"}, expect=201)
    assert queued(hub) == 1
    claim = {"cell": "solution", "text": "Ordering from the shelf with one tap cuts stock-outs"}
    claim |= {"use_cases": ["UC-ORD-001"], "signal_keys": [STOCKOUTS]}
    canvas_post(hub, f"/{SLUG}/edit", {"changes": [claim]})
    assert queued(hub) == 1
    run_and_serve(hub)
    assert build_rows(hub)[0]["status"] == "succeeded", build_rows(hub)[0].get("error")

    found = node(hub, CLAIM)
    assert (found["kind"], found["status"], found["label"]["level"]) == ("Claim", "declared", "internal")
    assert node(hub, f"{CANVAS}#CL-1")["kind"] == "Section"
    assert node(hub, SIGNAL_KEY)["kind"] == "SignalKey"
    path = tool_ok(hub, "kg_path", {"from": CLAIM, "to": STEP})["structuredContent"]
    assert path["found"] and [step["id"] for step in path["nodes"]] == [CLAIM, USE_CASE, TICKET, STEP]
    chains = tool_ok(hub, "kg_path", {"from": CLAIM})["structuredContent"]
    assert {USE_CASE, TICKET, STEP} <= {step["id"] for step in chains["nodes"]}
    measured = tool_ok(hub, "kg_path", {"from": CLAIM, "to": SIGNAL_KEY})["structuredContent"]
    assert measured["found"] and measured["edges"][0]["rel"] == "measured_by"
    for hidden in (CLAIM, f"{CANVAS}#CL-1", CANVAS, SIGNAL_KEY):
        assert call_tool(hub, "kg_node", {"id": hidden}, member="carol").json()["isError"], hidden

    canvas_post(hub, f"/{SLUG}/edit", {"changes": [{"claim": "CL-1", "base_rev": 1, "archived": True}]})
    assert queued(hub) == 1
    run_and_serve(hub)
    assert call_tool(hub, "kg_node", {"id": CLAIM}).json()["isError"]
    assert node(hub, CANVAS)["kind"] == "Document"
    archived = hub.client.post(f"/v1/x/canvas/{PROJECT}/canvases/{SLUG}/archive", headers=hub.owner)
    assert archived.status_code == 200, archived.text
    assert queued(hub) == 1
    run_and_serve(hub)
    assert call_tool(hub, "kg_node", {"id": CANVAS}).json()["isError"]


PROBLEM = "problem:P-1"
STOCK_OUTS = {
    "statement": "Corner shops run out of milk between deliveries",
    "who": "the owners of corner shops",
    "when": "by Thursday of a week with one delivery",
    "workaround": "they drive to a cash and carry",
}
RESTOCK = {
    "id": "restock",
    "title": "Restock",
    "goal": "Shops never run dry.",
    "problems": ["P-1"],
    "steps": [{"id": 1, "title": "Reorder", "what": "the reorder button", "status": "pending"}],
}


def test_problem_graph_on_the_hub_finds_a_problem_by_code_or_text_with_the_plan_claim_and_goal_that_address_it(
    hub, tmp_path
):
    made = hub.client.put(f"/v1/projects/{PROJECT}/problems/P-1", json=STOCK_OUTS, headers=hub.alice)
    assert made.status_code == 200, made.text
    put_plan(hub, RESTOCK)
    machine(hub, tmp_path)
    run_and_serve(hub)
    assert build_rows(hub)[0]["status"] == "succeeded", build_rows(hub)[0].get("error")

    found = node(hub, PROBLEM)
    assert (found["kind"], found["name"], found["label"]["level"]) == ("Problem", "P-1", "internal")
    by_code = tool_ok(hub, "kg_search", {"query": "P-1"})["structuredContent"]["results"]
    assert by_code[0]["id"] == PROBLEM
    by_text = tool_ok(hub, "kg_search", {"query": "cash and carry"})["structuredContent"]["results"]
    assert "plugin.hub_problems:doc:problems#P-1" in [hit["id"] for hit in by_text]
    context = tool_ok(hub, "kg_context", {"ids": ["plan:restock"]})["structuredContent"]
    assert PROBLEM in [item["id"] for item in context["nodes"]]
    planned = tool_ok(hub, "kg_path", {"from": "plan:restock", "to": PROBLEM})["structuredContent"]
    assert planned["found"] and [edge["rel"] for edge in planned["edges"]] == ["addresses"]
    assert call_tool(hub, "kg_node", {"id": PROBLEM}, member="carol").json()["isError"]

    canvas_post(hub, "", {"slug": SLUG, "name": "Northwind Pantry"}, expect=201)
    claim = {"cell": "problem", "text": "Shops run out of milk by Thursday", "problems": ["P-1"]}
    canvas_post(hub, f"/{SLUG}/edit", {"changes": [claim]})
    goal = {"statement": "No shop runs dry in a week", "problem": "P-1"}
    named = hub.client.put(f"/v1/projects/{PROJECT}/goals/G-1", json=goal, headers=hub.owner)
    assert named.status_code == 200, named.text
    assert queued(hub) == 1
    run_and_serve(hub)
    for start in (CLAIM, "goal:G-1"):
        path = tool_ok(hub, "kg_path", {"from": start, "to": PROBLEM})["structuredContent"]
        assert path["found"] and [edge["rel"] for edge in path["edges"]] == ["addresses"], start
    assert node(hub, "goal:G-1")["kind"] == "Goal"

    closed = hub.client.post(
        f"/v1/projects/{PROJECT}/problems/P-1/close",
        json={"status": "solved", "reason": "a second delivery on Wednesday"},
        headers=hub.alice,
    )
    assert closed.status_code == 200, closed.text
    assert queued(hub) == 1
    run_and_serve(hub)
    solved = tool_ok(hub, "kg_search", {"query": "second delivery on Wednesday"})["structuredContent"]["results"]
    assert "plugin.hub_problems:doc:problems#P-1" in [hit["id"] for hit in solved]


def test_problem_evidence_joins_the_graph_as_edges_of_the_problem_with_the_label_of_the_project(hub, tmp_path):
    made = hub.client.put(f"/v1/projects/{PROJECT}/problems/P-1", json=STOCK_OUTS, headers=hub.alice)
    assert made.status_code == 200, made.text
    line = {
        "source_kind": "email",
        "source_uri": "mailto:ines@northwind.example",
        "locator": "thread 7",
        "excerpt": "We ring the depot every Thursday because the shelf is empty.",
        "signal": "workaround",
        "label": "internal",
    }
    machine(hub, tmp_path)
    run_and_serve(hub)
    added = hub.client.post(f"/v1/projects/{PROJECT}/problems/P-1/evidence", json=line, headers=hub.alice)
    assert added.status_code == 201, added.text
    assert queued(hub) == 1
    run_and_serve(hub)
    found = tool_ok(hub, "kg_search", {"query": "ring the depot"})["structuredContent"]["results"]
    assert "plugin.hub_problems:doc:evidence#P-1/E-1" in [hit["id"] for hit in found]
    path = tool_ok(hub, "kg_path", {"from": "plugin.hub_problems:doc:evidence#P-1/E-1", "to": PROBLEM})
    assert path["structuredContent"]["found"] and [e["rel"] for e in path["structuredContent"]["edges"]] == [
        "evidences"
    ]


DEPOT = {
    "statement": "Sell the shelf scanner to the depot",
    "beneficiary": "the night shift of the depot",
    "leverage": "the depot asked for a demo twice",
    "window_until": "2026-12-01",
    "answers": ["P-1"],
}


def test_opportunity_graph_on_the_hub_finds_an_opportunity_by_code_or_text_and_links_it_to_the_problem_it_answers(
    hub, tmp_path
):
    made = hub.client.put(f"/v1/projects/{PROJECT}/problems/P-1", json=STOCK_OUTS, headers=hub.alice)
    assert made.status_code == 200, made.text
    machine(hub, tmp_path)
    run_and_serve(hub)
    put = hub.client.put(f"/v1/projects/{PROJECT}/opportunities/O-1", json=DEPOT, headers=hub.alice)
    assert put.status_code == 200, put.text
    assert queued(hub) == 1
    run_and_serve(hub)
    assert build_rows(hub)[0]["status"] == "succeeded", build_rows(hub)[0].get("error")
    found = node(hub, "opportunity:O-1")
    assert (found["kind"], found["name"], found["label"]["level"]) == ("Opportunity", "O-1", "internal")
    by_text = tool_ok(hub, "kg_search", {"query": "night shift of the depot"})["structuredContent"]["results"]
    assert "plugin.hub_opportunities:doc:opportunities#O-1" in [hit["id"] for hit in by_text]
    path = tool_ok(hub, "kg_path", {"from": "opportunity:O-1", "to": PROBLEM})["structuredContent"]
    assert path["found"] and [edge["rel"] for edge in path["edges"]] == ["answers"]
    assert call_tool(hub, "kg_node", {"id": "opportunity:O-1"}, member="carol").json()["isError"]
