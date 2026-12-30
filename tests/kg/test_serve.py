import json
import random
import re
from dataclasses import replace
from pathlib import Path

import pytest

from evo_agents.hub.kg.client.remote import open_session
from evo_agents.kg.extract.languages import CROSS_FILE_CALLS, TABLES, coverage_of
from evo_agents.kg.graph.model import edge_id
from evo_agents.kg.impact import diff_lines
from evo_agents.kg.rank import explore
from evo_agents.kg.rank.explore import Explorer
from evo_agents.kg.refs import readable, stored
from evo_agents.kg.search import asks_history, history_last
from evo_agents.kg.serve import core as serve
from evo_agents.kg.serve import impact as serve_impact
from evo_agents.kg.serve import walk as serve_walk
from evo_agents.kg.serve.core import handle
from evo_agents.kg.serve.search import (
    CHAT_LEAD,
    FULL_LINES,
    braced,
    chat_dated,
    in_repo,
    names_step,
    spread_files,
    stemmed,
    unbraced,
    unstemmed,
)
from evo_agents.kg.serve.text import NodeText
from evo_agents.kg.serve.walk import CHAIN_RELS
from evo_agents.kg.sessions import READ_META, labels_in
from evo_agents.kg.tools import IMPACT_LIMIT, IMPACT_MAX_LIMIT
from tests.kg import built as kept
from tests.kg.built import sync_build
from tests.kg.hub_graph import hub_session
from tests.kg.projects import commit, make_project, write

RANK = "symbol:app:app/search.py::rank_results"
SEARCH = "symbol:app:app/search.py::search"
TEST_SEARCH = "symbol:app:tests/test_search.py::test_search"
SEARCH_PY = "app:file:app/search.py"
SERVER_PY = "app:file:app/server.py"
HANDLE = "symbol:app:app/server.py::Server.handle"

DIFF = """diff --git a/app/search.py b/app/search.py
index 1111111..2222222 100644
--- a/app/search.py
+++ b/app/search.py
@@ -1,2 +1,2 @@
 def rank_results(items):
-    return sorted(items)
+    return sorted(items, reverse=True)
"""

QUERIES = [
    ("kg_search", {"query": "search"}),
    ("kg_search", {"query": "KB-01"}),
    ("kg_node", {"id": "plan:demo"}),
    ("kg_node", {"id": "symbol:app:app/search.py::search"}),
    ("kg_context", {"query": "search", "budget_tokens": 2000}),
    ("kg_context", {"ids": ["usecase:KB-01"], "hops": 2}),
    ("kg_impact", {"id": RANK}),
    ("kg_impact", {"paths": ["app:app/server.py"], "diff": DIFF}),
    ("kg_impact", {"ids": ["usecase:KB-01", "plan:demo/step:1"], "depth": 3}),
    ("kg_path", {"from": "usecase:KB-01", "to": "seam:search-api"}),
    ("kg_path", {"from": "plan:demo"}),
]


def built(tmp_path, home, **kw):
    project = make_project(tmp_path, home, **kw)
    sync_build(project)
    return project


def built_wider(tmp_path, home, **kw):
    project = make_project(tmp_path, home, **kw)
    app = tmp_path / "demo-app"
    test = "from app.search import search\n\n\ndef test_search():\n    assert search('q')\n"
    write(app / "tests/test_search.py", test)
    write(app / "lib/search.py", "def search(query):\n    return query\n")
    commit(app, "tests")
    bindings = project.harness.root / "bindings/core.yaml"
    write(
        bindings,
        bindings.read_text(encoding="utf-8")
        + "  - from: app:tests/test_search.py::test_search\n    rel: verifies\n    to: app:app/search.py::search\n"
        + "  - from: demo#2\n    rel: schedules\n    to: usecase:KB-02\n",
    )
    sync_build(project)
    return project


def built_kin(tmp_path, home):
    project = make_project(tmp_path, home)
    app = tmp_path / "demo-app"
    write(app / "app/shapes.py", "class Base:\n    def run(self):\n        return 1\n")
    write(
        app / "app/kids.py",
        "from app.shapes import Base\n\n\nclass Child(Base):\n    def run(self):\n        return super().run()\n\n\n"
        "class Plain(Base):\n    def go(self):\n        return self.run()\n\n\n"
        "class Quiet(Base):\n    def run(self):\n        return 0\n",
    )
    write(app / "app/Shape.swift", "class Shape {\n    func area() -> Int {\n        return 1\n    }\n}\n")
    commit(app, "kin")
    sync_build(project)
    return project


def add_edge(project, src, rel, dst, status, level=1):
    held = kept.HELD[project.root]
    row = (edge_id(src, rel, dst), src, rel, dst, "{}", status, 0.5, level, 0, "U", None)
    held.rows = replace(held.rows, edges=(*held.rows.edges, row))


def impacted(result) -> dict[str, tuple]:
    return {r["node"]["id"]: (r["hop"], r["rel"], r["status"]) for r in result["structuredContent"]["impacted"]}


def answers(project, sink="agent"):
    session = hub_session(project, sink)
    return [json.dumps(session.call(name, args), ensure_ascii=False, sort_keys=True) for name, args in QUERIES]


def test_tools_answer(tmp_path, kg_env):
    project = built(tmp_path, kg_env)
    session = hub_session(project, "agent")
    found = session.call("kg_search", {"query": "rank_results"})
    assert not found.get("isError")
    assert any(r["id"] == "symbol:app:app/search.py::rank_results" for r in found["structuredContent"]["results"])
    card = session.call("kg_node", {"id": "usecase:KB-01"})
    text = card["content"][0]["text"]
    assert "implements" in text and "app/search.py::search" in text
    ctx = session.call("kg_context", {"query": "search-api"})
    nodes = {n["id"] for n in ctx["structuredContent"]["nodes"]}
    assert "seam:search-api" in nodes and "repo:app" in nodes


def test_no_result_names_an_element_outside_the_visible_set(tmp_path, kg_env):
    project = built(tmp_path, kg_env, app_level="customer")
    hidden = {n["id"] for n in kept.nodes_of(project) if n["label"][0] > 1}
    assert "symbol:app:app/search.py::search" in hidden
    outputs = answers(project, "agent")
    outputs.append(
        json.dumps(hub_session(project, "agent").call("kg_node", {"id": "plan:demo/step:2"}), ensure_ascii=False)
    )
    for out in outputs:
        for node_id in hidden:
            assert node_id not in out, (node_id, out[:300])
    wide = " ".join(answers(project, "wide"))
    assert "symbol:app:app/search.py::search" in wide


def test_noninterference_between_projects(tmp_path, kg_env):
    world_a = tmp_path / "a"
    world_b = tmp_path / "b"
    world_a.mkdir()
    world_b.mkdir()
    home_a, home_b = world_a / "home", world_b / "home"

    alone = built(world_a, home_a)
    other = make_project(world_b, home_b, name="other")
    together = make_project(world_b, home_b)
    sync_build(other)
    sync_build(together)
    assert answers(alone) == answers(together)


def test_mcp_protocol_and_truncation(tmp_path, kg_env, monkeypatch):
    project = built(tmp_path, kg_env)
    session = hub_session(project, "agent")
    init = handle(
        session, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    )
    assert init["result"]["protocolVersion"] == "2025-06-18"
    tools = handle(session, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert {t["name"] for t in tools["result"]["tools"]} == {
        "kg_search",
        "kg_context",
        "kg_node",
        "kg_impact",
        "kg_path",
        "kg_status",
        "kg_more",
    }
    assert handle(session, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    unknown = handle(session, {"jsonrpc": "2.0", "id": 3, "method": "nope"})
    assert unknown["error"]["code"] == -32601

    monkeypatch.setattr(serve, "CAP_CHARS", 300)
    first = session.call("kg_node", {"id": "plan:demo"})
    text = first["content"][0]["text"]
    assert "[truncated" in text and len(text) < 400
    handle_id = first["structuredContent"]["handle"]
    rest = session.call("kg_more", {"handle": handle_id})
    assert not rest.get("isError")
    gone = session.call("kg_more", {"handle": "nope"})
    assert gone["isError"]


def test_a_client_gets_the_text_alone_unless_it_asks_for_the_data(tmp_path, kg_env, monkeypatch):
    project = built(tmp_path, kg_env)
    session = hub_session(project, "agent")

    def tool(id_: int, name: str, arguments: dict, meta: dict | None = None) -> dict:
        params = {"name": name, "arguments": arguments, **({"_meta": meta} if meta else {})}
        return handle(session, {"jsonrpc": "2.0", "id": id_, "method": "tools/call", "params": params})["result"]

    full = session.call("kg_node", {"id": "plan:demo"})
    shown = tool(1, "kg_node", {"id": "plan:demo"})
    assert shown == {"content": full["content"]}
    data = full["structuredContent"]
    read = {"project": "demo", "label": data["label"], "results_read": labels_in(data)[1]}
    assert shown["content"][0]["_meta"] == {READ_META: read} and read["results_read"] > 0
    assert tool(2, "kg_node", {"id": "plan:demo"}, {serve.DATA_META: True}) == full
    assert tool(3, "kg_node", {"id": "plan:demo"}, {serve.DATA_META: "yes"}) == shown
    call = {"name": "kg_status", "arguments": {}}
    status = handle(hub_session(project, "agent"), {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": call})
    status = status["result"]
    assert list(status) == ["content"]
    assert status["content"][0]["_meta"][READ_META]["label"]["level"] == "internal"
    missing = tool(5, "kg_node", {"id": "nope"})
    assert missing == {"content": missing["content"], "isError": True}

    monkeypatch.setattr(serve, "CAP_CHARS", 300)
    cut = tool(6, "kg_node", {"id": "plan:demo"})
    text = cut["content"][0]["text"]
    assert list(cut) == ["content"] and "[truncated:" in text and len(text) < 400
    assert cut["content"][0]["_meta"] == {READ_META: read}
    more = tool(7, "kg_more", {"handle": text.rsplit("handle ", 1)[1].rstrip("]")})
    assert list(more) == ["content"] and "_meta" not in more["content"][0] and more["content"][0]["text"]


def test_eval_mocks_carry_the_real_tool_list():
    saved = Path(__file__).parents[2] / "plugins" / "evo-kg" / "evals" / "mocks" / "evo-kg" / "_tools.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == {"tools": serve.TOOLS}


def test_unbound_server_explains_how_to_bind(tmp_path, kg_env, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("EVO_KG_PROJECT", raising=False)
    session = open_session("hub", None, "agent")
    result = session.call("kg_search", {"query": "x"})
    assert result["isError"] and "--project" in result["content"][0]["text"]
    serve_signed_out = open_session("hub", None, "agent", allow_projectless=True)
    result = serve_signed_out.call("kg_search", {"query": "x"})
    assert result["isError"] and "--project" in result["content"][0]["text"]


def test_projectless_kg_serve_exposes_project_argument_and_forwards_to_hub(tmp_path, kg_env, monkeypatch):
    from evo_agents.hub.kg.client.remote import RemoteSession
    from evo_agents.kg.tools import PROJECTLESS_INSTRUCTIONS, PROJECTLESS_TOOLS
    from tests.hub.test_mcp import FakeHub, mcp_reply

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("EVO_KG_PROJECT", raising=False)
    hub_dir = tmp_path / "hub-login"
    hub_dir.mkdir(parents=True)
    fake = FakeHub(mcp_reply)
    try:
        (hub_dir / "token").write_text("evh_" + "x" * 43 + "\n", encoding="utf-8")
        (hub_dir / "config.json").write_text(json.dumps({"url": fake.url, "login": "alice"}), encoding="utf-8")
        monkeypatch.setenv("EVO_HUB_HOME", str(hub_dir))

        session = open_session("hub", None, "agent", allow_projectless=True)
        assert isinstance(session, RemoteSession) and session.project is None and session.projectless

        hello = handle(session, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert hello["result"]["instructions"] == PROJECTLESS_INSTRUCTIONS
        listed = handle(session, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert listed["result"]["tools"] == PROJECTLESS_TOOLS
        by_name = {tool["name"]: tool["inputSchema"] for tool in listed["result"]["tools"]}
        assert all("project" in schema["properties"] for schema in by_name.values())
        assert [name for name, schema in by_name.items() if "project" in schema.get("required", [])] == [
            name for name in by_name if name != "kg_more"
        ]

        missing = handle(
            session,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "kg_impact", "arguments": {"id": "a"}},
            },
        )["result"]
        assert missing["isError"] and "pass project" in missing["content"][0]["text"]
        assert "no project contains" in missing["content"][0]["text"]

        called = handle(
            session,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "kg_impact", "arguments": {"id": "app:a.py", "project": "alpha"}},
            },
        )["result"]
        assert not called.get("isError") and called["content"][0]["text"] == "called kg_impact"

        continued = handle(
            session,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "kg_more", "arguments": {"handle": "h1"}},
            },
        )["result"]
        assert not continued.get("isError") and continued["content"][0]["text"] == "called kg_more"

        bad_explicit = open_session("hub", str(tmp_path / "missing"), "agent", allow_projectless=True)
        assert not isinstance(bad_explicit, RemoteSession)
        assert bad_explicit.call("kg_status", {})["isError"]
    finally:
        fake.stop()
    assert len(fake.requests) == 2
    assert all("x-evo-project" not in headers for headers, _ in fake.requests)
    assert fake.requests[0][1]["params"]["arguments"] == {"id": "app:a.py", "project": "alpha"}
    assert fake.requests[1][1]["params"]["arguments"] == {"handle": "h1"}


def test_impact_by_id_walks_back_to_dependents_and_groups_documents(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    result = session.call("kg_impact", {"id": RANK})
    got = impacted(result)
    assert got == {
        SEARCH: (1, "calls", "resolved"),
        SEARCH_PY: (1, "defines", "parsed"),
        HANDLE: (2, "calls", "resolved"),
        SERVER_PY: (2, "imports", "parsed"),
        "app:file:tests/test_search.py": (2, "imports", "parsed"),
        TEST_SEARCH: (2, "verifies", "declared"),
    }
    docs = {d["node"]["id"]: [m["node"] for m in d["mentions"]] for d in result["structuredContent"]["documents"]}
    assert docs["app:file:docs/guide.md#details"] == [RANK]
    assert docs["plan:demo/step:2"] == [SERVER_PY]
    assert not set(docs) & set(got)
    text = result["content"][0]["text"]
    assert "[app:app/search.py::search] Symbol (parsed) lines 5-6" in text
    assert "-calls-> [app:app/search.py::rank_results] (resolved)" in text
    assert "documents to re-check:" in text
    assert set(impacted(session.call("kg_impact", {"id": RANK, "depth": 1}))) == {SEARCH, SEARCH_PY}
    assert session.call("kg_impact", {})["isError"]


def test_impact_by_paths_and_by_diff(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    by_path = session.call("kg_impact", {"paths": ["app:app/search.py"]})
    assert [s["id"] for s in by_path["structuredContent"]["seeds"]] == [SEARCH_PY]
    assert set(impacted(by_path)) == {SERVER_PY, "app:file:tests/test_search.py"}

    more = "--- a/search.py\n+++ b/search.py\n@@ -1 +1 @@\n-x\n+y\n--- a/nowhere.py\n+++ b/nowhere.py\n"
    by_diff = session.call("kg_impact", {"diff": DIFF + more})["structuredContent"]
    assert [s["id"] for s in by_diff["seeds"]] == [SEARCH_PY, RANK]
    assert by_diff["ambiguous"] == [{"path": "search.py", "candidates": [SEARCH_PY, "app:file:lib/search.py"]}]
    assert by_diff["unmatched"] == ["nowhere.py"]
    assert SEARCH in {r["node"]["id"] for r in by_diff["impacted"]}

    in_search = "--- a/app/search.py\n+++ b/app/search.py\n@@ -6 +6 @@\n-    return rank_results([query])\n+    pass\n"
    seeds = session.call("kg_impact", {"diff": in_search})["structuredContent"]["seeds"]
    assert [s["id"] for s in seeds] == [SEARCH_PY, SEARCH]
    top = "--- a/app/server.py\n+++ b/app/server.py\n@@ -1,1 +1,2 @@\n from app.search import search\n+import os\n"
    seeds = session.call("kg_impact", {"diff": top})["structuredContent"]["seeds"]
    assert [s["id"] for s in seeds] == [SERVER_PY]


def test_impact_by_path_of_a_go_file_reaches_the_callers_of_its_symbols(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    write(app / "gw/gateway.go", "package gw\n\nfunc New(x int) int { return x + 1 }\n")
    write(
        app / "cmd/main.go",
        'package main\n\nimport (\n\tgw "example.com/demo/gw"\n)\n\nfunc Run() int { return gw.New(1) }\n',
    )
    commit(app, "go")
    sync_build(project)
    result = hub_session(project, "agent").call("kg_impact", {"paths": ["app:gw/gateway.go"]})
    seeds = [s["id"] for s in result["structuredContent"]["seeds"]]
    assert seeds == ["app:file:gw/gateway.go", "symbol:app:gw/gateway.go::New"]
    assert impacted(result)["symbol:app:cmd/main.go::Run"] == (1, "calls", "resolved")


def test_impact_reads_changed_lines_from_a_diff():
    diff = (
        "diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -3,3 +3,3 @@\n keep\n--- old\n+-- new\n keep\n"
        "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
        "--- a/gone.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n"
    )
    assert diff_lines(diff).lines == {"q.sql": {3, 4}, "img.png": set(), "gone.py": {1, 2}}


def test_impact_follows_no_proposed_edge(tmp_path, kg_env):
    project = built(tmp_path, kg_env)
    add_edge(project, RANK, "calls", SEARCH, "proposed")
    add_edge(project, "symbol:app:app/server.py::Server", "calls", SEARCH, "introspected")
    add_edge(project, "harness:file:CLUSTER.md#demo", "mentions", SEARCH, "proposed")
    result = hub_session(project, "agent").call("kg_impact", {"id": SEARCH, "depth": 1})
    got = impacted(result)
    assert got["symbol:app:app/server.py::Server"] == (1, "calls", "introspected")
    assert got[HANDLE] == (1, "calls", "resolved")
    assert RANK not in got
    docs = {d["node"]["id"] for d in result["structuredContent"]["documents"]}
    assert "app:file:docs/guide.md#guide" in docs and "harness:file:CLUSTER.md#demo" not in docs


def test_impact_follows_no_extracted_edge(tmp_path, kg_env):
    project = built(tmp_path, kg_env)
    add_edge(project, "entity:Concept:search", "refers_to", SEARCH, "extracted")
    add_edge(project, RANK, "calls", SEARCH, "extracted")
    got = impacted(hub_session(project, "agent").call("kg_impact", {"id": SEARCH, "depth": 2}))
    assert got[HANDLE] == (1, "calls", "resolved")
    assert RANK not in got and "entity:Concept:search" not in got


def test_impact_and_path_do_not_expand_hubs(tmp_path, kg_env, monkeypatch):
    project = built(tmp_path, kg_env)
    session = hub_session(project, "agent")
    assert SERVER_PY in impacted(session.call("kg_impact", {"id": RANK}))
    monkeypatch.setattr(serve_impact, "HUB_DEGREE", 5)
    monkeypatch.setattr(serve_walk, "HUB_DEGREE", 5)
    result = session.call("kg_impact", {"id": RANK})
    hubs = [r["node"]["id"] for r in result["structuredContent"]["impacted"] if r["hub"]]
    assert hubs == [SEARCH_PY] and "(hub, not expanded)" in result["content"][0]["text"]
    assert SERVER_PY not in impacted(result)
    path = session.call("kg_path", {"from": RANK, "to": SERVER_PY})["structuredContent"]
    assert path["found"] and path["hops"] == 3
    assert SEARCH_PY not in [n["id"] for n in path["nodes"]]


def test_impact_and_path_hide_what_the_sink_cannot_see(tmp_path, kg_env):
    project = built(tmp_path, kg_env, app_level="customer")
    add_edge(project, "harness:file:knowledge.yaml", "mentions", SEARCH_PY, "parsed")
    add_edge(project, "harness:file:harness.yaml", "mentions", SEARCH_PY, "parsed")
    add_edge(project, "harness:file:knowledge.yaml", "depends_on", "harness:file:contracts.yaml", "parsed", level=2)
    agent, wide = hub_session(project, "agent"), hub_session(project, "wide")

    assert SEARCH in impacted(wide.call("kg_impact", {"id": "usecase:KB-01"}))
    assert SEARCH not in json.dumps(agent.call("kg_impact", {"id": "usecase:KB-01"}))
    contracts = {"id": "harness:file:contracts.yaml", "depth": 1}
    assert "harness:file:knowledge.yaml" in impacted(wide.call("kg_impact", contracts))
    assert "harness:file:knowledge.yaml" not in impacted(agent.call("kg_impact", contracts))

    ends = {"from": "harness:file:knowledge.yaml", "to": "harness:file:harness.yaml"}
    assert wide.call("kg_path", ends)["structuredContent"]["hops"] == 2
    blocked = agent.call("kg_path", ends)
    assert blocked["structuredContent"]["found"] is False
    assert SEARCH_PY not in json.dumps(blocked)
    hidden_end = agent.call("kg_path", {"from": "plan:demo", "to": SEARCH_PY})
    assert hidden_end["isError"] and SEARCH_PY not in json.dumps(hidden_end)


def test_path_takes_the_shortest_then_the_strongest(tmp_path, kg_env):
    project = built(tmp_path, kg_env)
    add_edge(project, "app:file:app/__init__.py", "mentions", RANK, "proposed")
    add_edge(project, SERVER_PY, "imports", "app:file:app/__init__.py", "proposed")
    session = hub_session(project, "agent")
    result = session.call("kg_path", {"from": RANK, "to": SERVER_PY})
    data = result["structuredContent"]
    assert [n["id"] for n in data["nodes"]] == [RANK, SEARCH_PY, SERVER_PY]
    assert [(e["rel"], e["status"]) for e in data["edges"]] == [("defines", "parsed"), ("imports", "parsed")]
    assert "<-defines- (parsed) [app:app/search.py] File (parsed)" in result["content"][0]["text"]
    add_edge(project, RANK, "mentions", SERVER_PY, "proposed")
    session = hub_session(project, "agent")
    assert session.call("kg_path", {"from": RANK, "to": SERVER_PY})["structuredContent"]["hops"] == 1
    assert session.call("kg_path", {"from": RANK, "to": RANK})["structuredContent"]["hops"] == 0
    assert session.call("kg_path", {"from": RANK, "bogus": 1})["isError"]


def test_path_without_to_traces_chains(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    chains = session.call("kg_path", {"from": "usecase:KB-01"})["structuredContent"]
    assert {n["id"]: n["hop"] for n in chains["nodes"]} == {"usecase:KB-01": 0, SEARCH: 1, TEST_SEARCH: 2}
    result = session.call("kg_path", {"from": "plan:demo"})
    edges = {(e["src"], e["rel"], e["dst"]) for e in result["structuredContent"]["edges"]}
    assert ("plan:demo/step:2", "schedules", "usecase:KB-02") in edges
    assert ("plan:demo", "touches", "seam:search-api") in edges
    assert {rel for _, rel, _ in edges} <= set(CHAIN_RELS)
    assert "\n    -schedules-> (declared) [usecase:KB-02]" in result["content"][0]["text"]
    short = session.call("kg_path", {"from": "plan:demo", "max_hops": 1})["structuredContent"]
    assert "usecase:KB-02" not in {n["id"] for n in short["nodes"]}


def test_impact_and_path_truncate_behind_a_handle(tmp_path, kg_env, monkeypatch):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    for name, args in (("kg_impact", {"id": RANK}), ("kg_path", {"from": "plan:demo"})):
        full = session.call(name, args)["content"][0]["text"]
        monkeypatch.setattr(serve, "CAP_CHARS", 300)
        first = session.call(name, args)
        head = first["content"][0]["text"]
        assert "[truncated" in head and first["structuredContent"]["truncated"]
        pieces = [head.split("\n[truncated")[0] + "\n"]
        handle_id = first["structuredContent"]["handle"]
        while True:
            more = session.call("kg_more", {"handle": handle_id})
            assert not more.get("isError")
            pieces.append(more["content"][0]["text"].split("\n[more:")[0])
            if not more["structuredContent"]["remaining"]:
                break
        assert "".join(pieces) == full
        monkeypatch.undo()


def kin(name: str) -> str:
    return f"symbol:app:app/{name}"


def test_impact_follows_inherits_and_overrides_and_names_every_relation(tmp_path, kg_env):
    project = built_kin(tmp_path, kg_env)
    session = hub_session(project, "agent")
    result = session.call("kg_impact", {"id": kin("shapes.py::Base.run"), "depth": 1})
    rows = {r["node"]["id"]: (r["rel"], r["rels"], r["to"]) for r in result["structuredContent"]["impacted"]}
    base_run = kin("shapes.py::Base.run")
    assert rows == {
        kin("kids.py::Child.run"): ("calls", ["calls", "overrides"], base_run),
        kin("kids.py::Plain.go"): ("calls", ["calls"], base_run),
        kin("kids.py::Quiet.run"): ("overrides", ["overrides"], base_run),
    }
    text = result["content"][0]["text"]
    assert "-calls-> [app:app/shapes.py::Base.run] (resolved) (also overrides)" in text
    assert "-overrides-> [app:app/shapes.py::Base.run] (resolved)\n" in text + "\n"
    subclasses = session.call("kg_impact", {"id": kin("shapes.py::Base"), "depth": 1})["structuredContent"]
    inherits = {r["node"]["id"] for r in subclasses["impacted"] if r["rel"] == "inherits"}
    assert inherits == {kin("kids.py::Child"), kin("kids.py::Plain"), kin("kids.py::Quiet")}


def test_impact_notes_the_coverage_of_its_seeds_languages(tmp_path, kg_env):
    project = built_kin(tmp_path, kg_env)
    session = hub_session(project, "agent")
    result = session.call("kg_impact", {"id": RANK, "paths": ["app:app/Shape.swift"]})
    coverage = {row["language"]: row for row in result["structuredContent"]["coverage"]}
    assert sorted(coverage) == ["python", "swift"]
    assert coverage["python"] == {"language": "python", **coverage_of("python")}
    assert all(coverage["python"][key]["supported"] for key in TABLES)
    swift = coverage["swift"]
    assert not any(swift[key]["supported"] for key in TABLES)
    assert swift["calls_across_files"]["note"] == CROSS_FILE_CALLS["swift"].note
    text = result["content"][0]["text"]
    missing = CROSS_FILE_CALLS["python"].missing
    assert f"coverage of python seeds: calls across files yes, not: {missing}; inheritance yes; overrides yes" in text
    assert f"coverage of swift seeds: calls across files no ({CROSS_FILE_CALLS['swift'].note});" in text
    plain = session.call("kg_impact", {"id": "usecase:KB-01"})
    assert plain["structuredContent"]["coverage"] == [] and "coverage of" not in plain["content"][0]["text"]


def test_impact_reads_every_edge_into_a_seed_and_says_when_it_cuts(tmp_path, kg_env, monkeypatch):
    project = built(tmp_path, kg_env)
    add_edge(project, "harness:file:knowledge.yaml", "depends_on", RANK, "parsed", level=2)
    add_edge(project, SERVER_PY, "calls", RANK, "proposed")
    agent, wide = hub_session(project, "agent"), hub_session(project, "wide")
    whole = agent.call("kg_impact", {"id": RANK})
    assert whole["structuredContent"]["cut"] == [] and "cut:" not in whole["content"][0]["text"]

    monkeypatch.setattr(serve_impact, "SEED_EDGES", 1)
    assert agent.call("kg_impact", {"id": RANK}) == whole

    monkeypatch.setattr(serve_impact, "IMPACT_SEED_EDGES", 1)
    cut = agent.call("kg_impact", {"id": RANK})
    data = cut["structuredContent"]
    assert data["cut"] == [{"seed": RANK, "read": 1, "total": 3}]
    assert impacted(cut) == {
        SEARCH: (1, "calls", "resolved"),
        HANDLE: (2, "calls", "resolved"),
        SEARCH_PY: (2, "defines", "parsed"),
    }
    assert (
        "cut: 3 edges lead into [app:app/search.py::rank_results] and the first 1 were read"
        in cut["content"][0]["text"]
    )
    assert data["summary"].endswith("; 1 seed(s) cut")
    assert wide.call("kg_impact", {"id": RANK})["structuredContent"]["cut"][0]["total"] == 4
    entry = whole["structuredContent"]["impacted"][0]
    assert {"hop", "node", "rel", "status", "to", "hub"} <= set(entry)


def test_docs_and_skill_print_the_coverage_tables():
    root = Path(__file__).parents[2]
    names = {
        "Python": "python",
        "TypeScript": "typescript",
        "JavaScript": "javascript",
        "Vue": "vue",
        "Go": "go",
        "Java": "java",
        "Kotlin": "kotlin",
        "Rust": "rust",
        "Ruby": "ruby",
        "PHP": "php",
        "C#": "csharp",
        "Swift": "swift",
        "Dart": "dart",
        "Shell": "shell",
        "SQL": "sql",
    }
    expected = {
        lang: tuple("yes" if TABLES[key][lang].supported else "no" for key in TABLES) for lang in names.values()
    }
    for path in (root / "docs" / "kg.md", root / "plugins/evo-kg/skills/using-project-graph/SKILL.md"):
        rows = re.findall(
            r"^\| (\S+) \| (yes|no)\b[^|]*\| (yes|no)\b[^|]*\| (yes|no)\b[^|]*\|$", path.read_text("utf-8"), re.M
        )
        assert {names[name]: cells for name, *cells in rows} == {k: list(v) for k, v in expected.items()}, path


def test_readable_ids_name_files_sections_and_symbols_and_map_back():
    assert readable(SEARCH) == "app:app/search.py::search"
    assert readable(SEARCH_PY) == "app:app/search.py"
    assert readable("app:file:docs/guide.md#setup") == "app:docs/guide.md#setup"
    for other in ("plan:demo/step:2", "repo:app", "seam:search-api", "usecase:KB-01", "dir:app:docs", "source:app"):
        assert readable(other) == other
    assert readable("plan:file:notes.md") == "plan:file:notes.md"
    assert readable("symbol:repo:a.py::f") == "symbol:repo:a.py::f"
    for node_id in (SEARCH, SEARCH_PY, "app:file:docs/guide.md#setup", "plan:demo/step:2"):
        assert node_id in stored(readable(node_id))
        assert stored(node_id)[0] == node_id


def test_every_tool_takes_readable_and_stored_ids_alike(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    pairs = [
        ("kg_node", {"id": SEARCH}, {"id": "app:app/search.py::search"}),
        ("kg_node", {"id": "app:file:docs/guide.md#setup"}, {"id": "app:docs/guide.md#setup"}),
        ("kg_context", {"ids": [SEARCH_PY]}, {"ids": ["app:app/search.py"]}),
        ("kg_impact", {"id": RANK}, {"id": "app:app/search.py::rank_results"}),
        (
            "kg_path",
            {"from": RANK, "to": SERVER_PY},
            {"from": "app:app/search.py::rank_results", "to": "app:app/server.py"},
        ),
    ]
    for name, by_stored, by_readable in pairs:
        stored_result = session.call(name, by_stored)
        assert not stored_result.get("isError"), (name, stored_result)
        assert session.call(name, by_readable)["structuredContent"] == stored_result["structuredContent"], name
    found = session.call("kg_search", {"query": "app:app/search.py::search"})["structuredContent"]["results"]
    assert found[0]["id"] == SEARCH


def test_text_lines_carry_no_uri_and_print_a_shared_label_once(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    for name, args in QUERIES:
        result = session.call(name, args)
        text = result["content"][0]["text"]
        if name == "kg_node":
            continue
        assert "uri=" not in text and "https://" not in text, name
        top = text.splitlines()[0 if name == "kg_search" else 1]
        assert top.endswith("label internal,U" if name == "kg_search" else ": internal,U"), (name, text[:300])
        assert ", internal,U)" not in text, name
    card = session.call("kg_node", {"id": SEARCH_PY})["content"][0]["text"]
    assert card.startswith("[app:app/search.py] File (parsed, internal,U)")
    assert "github.com/acme/demo-app" in card

    wide = hub_session(built_wider(tmp_path / "mixed", kg_env, app_level="customer"), "wide")
    text = wide.call("kg_context", {"ids": ["usecase:KB-01"], "hops": 2})["content"][0]["text"]
    head, *lines = text.splitlines()
    common = lines[0].rsplit(": ", 1)[1]
    assert lines[0] == f"label of every node unless its line names another: {common}"
    other = {"internal,U": "customer,U", "customer,U": "internal,U"}[common]
    node_lines = [line for line in lines[1:] if line.startswith("[")]
    assert any(f", {other})" in line for line in node_lines) and not any(f", {common})" in line for line in node_lines)


def test_a_chat_message_line_names_its_chat_and_thread_but_a_search_line_leaves_the_thread_out(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    said = {
        "id": "plugin.chats:message:41",
        "kind": "ChatMessage",
        "name": "#7 alice 2026-10-19T08:00:00Z",
        "status": "parsed",
        "label": (1, 0, "U", frozenset({"chat:5"})),
        "props": {"chat": 5, "thread": 40, "seq": 7, "author_kind": "person", "author": "alice", "run": None},
    }
    assert NodeText(session).line(said) == (
        "[plugin.chats:message:41] ChatMessage '#7 alice 2026-10-19T08:00:00Z' (parsed, internal,U audience chat:5) "
        "chat=5 thread=40"
    )
    shared = "internal,U audience chat:5"
    assert NodeText(session).line(said, shared=shared, status="parsed") == (
        "[plugin.chats:message:41] '#7 alice 2026-10-19T08:00:00Z'"
    )
    root = {**said, "id": "plugin.chats:message:40", "name": "#40 bob 2026-10-19T07:00:00Z"}
    assert NodeText(session).line(root, shared=shared, status="parsed") == (
        "[plugin.chats:message:40] 'bob 2026-10-19T07:00:00Z'"
    )
    assert NodeText(session).line(chat_dated(said), shared=shared, status="parsed") == (
        "[plugin.chats:message:41] '#7 alice 2026-10-19'"
    )
    assert chat_dated({**said, "name": "#7 alice 2026-10-19T08:00:00.125Z"})["name"] == "#7 alice 2026-10-19"
    assert said["name"] == "#7 alice 2026-10-19T08:00:00Z"
    other_kind = {**said, "kind": "Document"}
    assert chat_dated(other_kind) is other_kind
    elsewhere = {**said, "label": (1, 0, "U", frozenset({"chat:6"}))}
    assert NodeText(session).line(elsewhere, shared=shared, status="parsed").endswith(" chat=5")
    other = {**said, "id": "docs:doc:minutes", "kind": "Document", "name": "minutes", "label": (1, 0, "U")}
    assert NodeText(session).line(other) == "[docs:doc:minutes] Document (parsed, internal,U)"


def test_search_follows_a_step_or_a_section_to_the_code_it_mentions(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    result = session.call("kg_search", {"query": "Wire the server to search", "limit": 5})
    lines = result["content"][0]["text"].splitlines()
    assert lines[1].startswith("[plan:demo/step:2] 'Server'")
    assert lines[0] == "label internal,U"
    assert lines[2] == "  -> [app:app/server.py]"
    data = result["structuredContent"]
    assert [r["id"] for r in data["results"]][:2] == ["plan:demo/step:2", SERVER_PY]
    assert data["mentioned_by"] == {SERVER_PY: "plan:demo/step:2"}
    only_steps = session.call("kg_search", {"query": "Wire the server to search", "kinds": ["PlanStep"]})
    assert {r["kind"] for r in only_steps["structuredContent"]["results"]} == {"PlanStep"}
    assert only_steps["structuredContent"]["mentioned_by"] == {}

    narrow = hub_session(built(tmp_path / "narrow", kg_env, app_level="customer"), "agent")
    hidden = narrow.call("kg_search", {"query": "Wire the server to search"})["structuredContent"]
    assert [r["id"] for r in hidden["results"]][:1] == ["plan:demo/step:2"]
    assert hidden["mentioned_by"] == {} and all(not r["id"].startswith("app:") for r in hidden["results"])


def result_lines(text: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    file = ""
    before = None
    for line in text:
        body = line.strip().removeprefix("-> ")
        if not body.startswith("["):
            continue
        ref = body[1:].split("]", 1)[0]
        if ref.startswith(("::", "#")):
            out[file + ref] = f"[{file}{body[1:]}"
            continue
        if ref.startswith(":"):
            assert before is not None, line
            ref, body = before + ref, f"[{before}{body[1:]}"
        file = re.split(r"::|#", ref, maxsplit=1)[0]
        before = file.rpartition(":")[0] or None
        out[ref] = body
    return out


def test_search_lines_say_once_what_every_result_shares_and_when_none_holds_the_query(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    result = session.call("kg_search", {"query": "Wire the server to search"})
    text = result["content"][0]["text"].splitlines()
    assert text[0] == "label internal,U"
    assert text[1] == "[plan:demo/step:2] 'Server' pending"
    assert "[app:app/server.py::Server]" in result_lines(text[1:]).values()
    ranked = [readable(r["id"]) for r in result["structuredContent"]["results"]]
    assert ranked.index("app:app/server.py::Server") >= FULL_LINES
    server = next(n for n in result["structuredContent"]["results"] if n["id"].endswith("server.py::Server"))
    shown = {**server, "label": (1, 0, "U")}
    assert NodeText(session).line(shown, "internal,U", status="parsed") == "[app:app/server.py::Server] L4-6"
    lines = result_lines(text[1:])
    assert sorted(lines) == sorted(ranked)
    assert len(lines) == 10 and lines[ranked[0]] != f"[{ranked[0]}]"
    assert all(re.fullmatch(r"\[[^\]]+\]", lines[ref]) for ref in ranked[FULL_LINES:])
    weak = session.call("kg_search", {"query": "server search zebra", "limit": 10})
    lines = weak["content"][0]["text"].splitlines()
    assert lines[0] == "no shown result holds: zebra, label internal,U"
    assert weak["structuredContent"]["uncovered"] == ["zebra"]
    assert result["structuredContent"]["uncovered"] == []
    assert len(weak["structuredContent"]["results"]) == 10
    listed = result_lines(lines[1:])
    ranked = [readable(r["id"]) for r in weak["structuredContent"]["results"]]
    assert len(listed) == 10 and all(re.fullmatch(r"\[[^\]]+\]", listed[ref]) for ref in ranked[FULL_LINES:])

    step = {
        "id": "plan:demo/step:3",
        "kind": "PlanStep",
        "name": "Wire",
        "status": "resolved",
        "label": (1, 0, "U"),
        "props": {"status": "done", "number": 3},
    }
    assert NodeText(session).line(step, "public,U", status="parsed") == (
        "[plan:demo/step:3] 'Wire' (resolved, internal,U) done"
    )
    assert NodeText(session).line(step, "internal,U", status="resolved") == "[plan:demo/step:3] 'Wire' done"
    assert NodeText(session).line(step, "internal,U", status="resolved", asked=" wire ") == "[plan:demo/step:3] done"
    assert (
        NodeText(session).line(step, "internal,U")
        == "[plan:demo/step:3] PlanStep 'Wire' (resolved) status=done number=3"
    )
    section = {
        **step,
        "id": "app:file:docs/a.md#set-up",
        "kind": "Section",
        "name": "Set up",
        "props": {"anchor": "set-up"},
    }
    assert NodeText(session).line(section, "internal,U", status="resolved") == "[app:docs/a.md#set-up]"


def test_a_search_in_vietnamese_finds_the_code_its_english_terms_name(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    found = session.call("kg_search", {"query": "máy chủ"})["structuredContent"]
    assert found["terms"] == ["server"] and SERVER_PY in [r["id"] for r in found["results"]][:5]
    only = session.call("kg_search", {"query": "máy chủ", "kinds": ["PlanStep"]})["structuredContent"]
    assert {r["kind"] for r in only["results"]} <= {"PlanStep"}


def test_the_first_results_name_as_many_files_as_they_can_and_a_step_its_title_names_leads_its_files():
    def node(nid: str, path: str | None = None, kind: str = "Symbol", name: str = "") -> dict:
        return {"id": nid, "kind": kind, "name": name, "props": {"repo": "app", "path": path} if path else {}}

    ranked = [
        node("a::f", "a.py"),
        node("a::g", "a.py"),
        node("plan:p/step:1", kind="PlanStep", name="Wire it"),
        node("b", "b.py", "File"),
        node("c", "c.py", "File"),
        node("d", "d.py", "File"),
        node("e", "e.py", "File"),
    ]
    assert [n["id"] for n in spread_files(ranked)] == ["a::f", "plan:p/step:1", "b", "c", "d", "a::g", "e"]
    assert len(spread_files(ranked[:FULL_LINES])) == FULL_LINES
    assert names_step(ranked[2:], "wire  IT") and not names_step(ranked[2:], "wire it now") and not names_step([], "x")


def test_chat_messages_past_the_first_three_and_history_leave_the_first_five():
    def node(nid: str, kind: str) -> dict:
        return {"id": nid, "kind": kind, "name": "", "props": {}}

    chats = [node(f"c:message:{i}", "ChatMessage") for i in range(1, 6)]
    step = node("plan:p/step:1", "PlanStep")
    assert [n["id"] for n in spread_files([*chats, step])] == [
        "c:message:1",
        "c:message:2",
        "c:message:3",
        "plan:p/step:1",
        "c:message:4",
        "c:message:5",
    ]
    assert CHAT_LEAD == 3 < FULL_LINES

    sha, pr = node("app:commit:1a2b3c4d", "Commit"), node("app:pr:7", "PullRequest")
    hits = [sha, step, pr, chats[0]]
    assert [n["id"] for n in history_last(hits, "wire the server")] == [
        "plan:p/step:1",
        "c:message:1",
        "app:commit:1a2b3c4d",
        "app:pr:7",
    ]
    for asked in ("which commit wired it", "the PR that merged it", "what did 1a2b3c4 change", "PRs of last week"):
        assert asks_history(asked) and history_last(hits, asked) == hits
    for plain in ("wire the server", "the deadbeef handler", "version 1234567"):
        assert not asks_history(plain)


def test_search_says_when_no_result_holds_every_word_and_counts_them_in_its_data(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    write(tmp_path / "demo-app" / "docs/quarry.md", "The zephyr quarry closed after the flood of March.\n")
    commit(tmp_path / "demo-app", "a note without a heading")
    sync_build(project)
    session = hub_session(project, "agent")
    result = session.call("kg_search", {"query": "zephyr quarry tuesday", "limit": 3})
    lines = result["content"][0]["text"].splitlines()
    assert "no shown result holds: tuesday" in lines[0].split(", ")
    assert result["structuredContent"]["uncovered"] == ["tuesday"]
    quarry = next(line for line in lines if line.startswith("[app:docs/quarry.md]"))
    assert " Document" not in quarry and not any("words=" in line for line in lines)
    assert result["structuredContent"]["matched"]["app:file:docs/quarry.md"]["words"] == 2
    both = session.call("kg_search", {"query": "zephyr quarry"})["content"][0]["text"]
    assert "none holds" not in both and " words=" not in both
    prefix = session.call("kg_search", {"query": "zephyr quar"})
    assert prefix["structuredContent"]["uncovered"] == []
    assert "no shown result holds" not in prefix["content"][0]["text"]
    one = session.call("kg_search", {"query": "zephyr"})["content"][0]["text"].splitlines()
    assert any(line.startswith("[app:docs/quarry.md]") for line in one)


def test_context_keeps_nodes_and_edges_within_its_budget_and_counts_the_rest(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    roomy = session.call("kg_context", {"query": "search", "budget_tokens": 8000, "hops": 3})["structuredContent"]
    assert roomy["left_out"] == {"nodes": 0, "edges": 0, "beyond": False}
    for budget in (500, 700, 1000, 3000):
        result = session.call("kg_context", {"query": "search", "budget_tokens": budget, "hops": 3})
        text, data = result["content"][0]["text"], result["structuredContent"]
        assert len(text.encode("utf-8")) / 3 <= budget, (budget, len(text.encode("utf-8")))
        shown = {e["src"] for e in data["edges"]} | {e["dst"] for e in data["edges"]}
        assert shown <= {n["id"] for n in data["nodes"]}
        assert text.count("\n  [") == len(data["edges"])
    tight = session.call("kg_context", {"query": "search", "budget_tokens": 500, "hops": 3})
    left = tight["structuredContent"]["left_out"]
    assert left["nodes"] + left["edges"] > 0 or left["beyond"]
    assert len(tight["structuredContent"]["nodes"]) < len(roomy["nodes"])
    assert "left out by the budget:" in tight["content"][0]["text"]


def test_impact_lists_the_first_dependents_of_each_hop_and_counts_the_rest(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")
    whole = session.call("kg_impact", {"id": RANK})["structuredContent"]
    assert whole["limit"] == IMPACT_LIMIT and whole["left_out"]["hops"] == {}
    assert (len(whole["documents"]), whole["left_out"]["documents"]) == (6, 1)
    capped = session.call("kg_impact", {"id": RANK, "limit": 1})
    text, data = capped["content"][0]["text"], capped["structuredContent"]
    assert impacted(capped) == impacted({"structuredContent": whole})
    per_hop = {hop: sum(r["hop"] == hop for r in data["impacted"]) for hop in (1, 2)}
    assert per_hop == {1: 2, 2: 4}
    assert data["left_out"] == {"hops": {"1": 1, "2": 3}, "documents": len(data["documents"]) - 1}
    assert "hop 1: first 1 of 2\n" in text and "  ... 1 more at hop 1: raise limit" in text
    assert "hop 2: first 1 of 4\n" in text and "  ... 3 more at hop 2: raise limit" in text
    assert "hop 1: first 1 of 2\n  [app:app/search.py] File (parsed) -defines->" in text
    assert text.count(" -mentions-> ") == 1 and f"documents to re-check: first 1 of {len(data['documents'])}" in text


def test_impact_of_store_py_on_a_real_sized_graph_stays_short(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    for i in range(30):
        write(
            app / f"app/user_{i:02d}.py", f"from app.search import search\n\n\ndef use_{i}(q):\n    return search(q)\n"
        )
    commit(app, "users")
    sync_build(project)
    result = hub_session(project, "agent").call("kg_impact", {"paths": ["app:app/search.py"]})
    text, data = result["content"][0]["text"], result["structuredContent"]
    assert len(data["impacted"]) > IMPACT_LIMIT
    assert sum(line.startswith("  [") for line in text.splitlines()) <= 2 * IMPACT_LIMIT + 1 + 5
    assert f"more at hop 1: raise limit (up to {IMPACT_MAX_LIMIT})" in text


def test_tools_take_the_argument_names_agents_guess(tmp_path, kg_env):
    project = built_wider(tmp_path, kg_env)
    session = hub_session(project, "agent")

    def same(name: str, guessed: dict, own: dict) -> None:
        got, want = session.call(name, guessed), session.call(name, own)
        assert not want.get("isError") and got == want, (name, guessed, got)

    for key in ("files", "targets", "changed"):
        same("kg_impact", {key: ["app:app/search.py"]}, {"paths": ["app:app/search.py"]})
    for key in ("target", "name"):
        same("kg_impact", {key: "app/search.py"}, {"paths": ["app/search.py"]})
    for key in ("budget", "max_tokens"):
        same("kg_context", {"query": "search", key: 600}, {"query": "search", "budget_tokens": 600})
    same("kg_context", {"id": "usecase:KB-01"}, {"ids": ["usecase:KB-01"]})
    same("kg_path", {"source": RANK, "target": SERVER_PY}, {"from": RANK, "to": SERVER_PY})
    same("kg_node", {"node_id": SEARCH}, {"id": SEARCH})
    same("kg_search", {"q": "search", "kind": "Symbol"}, {"query": "search", "kinds": ["Symbol"]})
    same("kg_impact", {"id": "app/search.py"}, {"paths": ["app/search.py"]})
    same("kg_impact", {"paths": [RANK]}, {"id": RANK})

    wrong = session.call("kg_impact", {"id": RANK, "budget_tokens": 2000})
    assert wrong["isError"]
    assert wrong["content"][0]["text"] == (
        "error: kg_impact has no argument 'budget_tokens'; it takes branch, deprecated, depth, diff, graph, id, ids, limit, paths"
    )
    assert "Session." not in session.call("kg_search", {"query": "x", "unknown": 1})["content"][0]["text"]
    assert session.call("kg_impact", {"id": RANK, "limit": "many"})["isError"]


def test_instructions_descriptions_and_skill_name_only_statuses_the_graph_has():
    root = Path(__file__).parents[2]
    skill = (root / "plugins/evo-kg/skills/using-project-graph/SKILL.md").read_text("utf-8")
    texts = [serve.INSTRUCTIONS, skill, json.dumps(serve.TOOLS)]
    for text in texts:
        for status in ("declared", "proposed", "introspected"):
            assert status not in text, status
    for text in (serve.INSTRUCTIONS, skill):
        assert "'parsed'" in text or "`parsed`" in text
        assert "'resolved'" in text or "`resolved`" in text


def test_results_print_the_lines_of_a_section_and_a_symbol(tmp_path, kg_env):
    project = make_project(tmp_path, kg_env)
    filler = "Filler sentence about nothing. " * 200
    write(tmp_path / "demo-app" / "docs/long.md", f"# Long\n\n{filler}\n\nzanzibarquokka at the end.\n")
    commit(tmp_path / "demo-app", "a long section")
    sync_build(project)
    session = hub_session(project, "agent")
    found = session.call("kg_search", {"query": "zanzibarquokka", "limit": 3})
    lines = found["content"][0]["text"].splitlines()
    hit = next(line for line in lines if line.startswith("[app:docs/long.md#long]"))
    assert hit.endswith(" L1-5"), hit

    guide = session.call("kg_search", {"query": "rank_results internally"})["content"][0]["text"]
    assert "[app:docs/guide.md#details] L9-12" in guide
    symbol = session.call("kg_search", {"query": "rank_results"})["content"][0]["text"]
    assert "[app:app/search.py::rank_results] L1-2" in symbol
    node = session.call("kg_node", {"id": "app:file:docs/guide.md#details"})["content"][0]["text"]
    assert "lines 9-12" in node.splitlines()[0]
    context = session.call("kg_context", {"query": "rank_results", "budget_tokens": 4000})["content"][0]["text"]
    assert "[app:app/search.py::rank_results] Symbol (parsed) lines 1-2" in context


class Always(random.Random):
    def random(self):
        return 0.0

    def choice(self, seq):
        return seq[-1]

    def randrange(self, n):
        return 0


def test_a_search_explores_only_with_an_explorer_and_says_where_and_with_what_chance(tmp_path, kg_env):
    project = built(tmp_path, kg_env)
    plain = hub_session(project, "agent")
    query = {"query": "search", "limit": 5}
    before = plain.call("kg_search", query)
    assert all("explored:" not in plain.call("kg_search", query)["content"][0]["text"] for _ in range(20))
    shown = [r["id"] for r in before["structuredContent"]["results"]]
    everything = [r["id"] for r in plain.call("kg_search", {**query, "limit": 25})["structuredContent"]["results"]]
    past = [i for i in everything if i not in shown]
    assert len(shown) == 5 and past

    exploring = hub_session(project, "agent")
    exploring.explorer = Explorer(rate=0.05, rng=Always())
    result = exploring.call("kg_search", query)
    text = result["content"][0]["text"]
    ids = [r["id"] for r in result["structuredContent"]["results"]]
    assert len(ids) == 5 and ids[:4] == shown[:4] and ids[4] in past
    rank, chance, ref = explore.marked(text)
    assert (rank, ref) == (5, readable(ids[4]))
    assert 0 < chance <= 0.05 / 2
    assert text.splitlines()[-1].startswith("explored: rank 5, p=")

    never = hub_session(project, "agent")
    never.explorer = Explorer(rate=0.0, rng=Always())
    assert [r["id"] for r in never.call("kg_search", query)["structuredContent"]["results"]] == shown


def test_an_explorer_draws_at_its_rate_and_needs_results_to_put_a_candidate_after():
    pick = Explorer(rate=1.0, rng=random.Random(3)).pick
    assert pick([1, 2], ["c"], 5) is None
    index, rank, chance = pick([1, 2, 3], ["c", "d"], 5)
    assert rank == 4 and index in (0, 1) and chance == pytest.approx(1.0 / 1 / 2)
    assert pick([1, 2, 3, 4, 5], [], 5) is None
    assert Explorer(rng=Always()).pick([1, 2, 3, 4, 5], ["c"], 5) is None
    drawn = Explorer(rate=0.05, rng=random.Random(1))
    explored = sum(drawn.pick([1, 2, 3, 4, 5], ["c"], 5) is not None for _ in range(4000))
    assert 120 < explored < 280


def test_an_explorer_draws_only_the_ranks_the_limit_leaves_room_for():
    pick = Explorer(rate=1.0, rng=random.Random(3)).pick
    assert pick([1, 2, 3], ["c", "d"], 3) is None
    index, rank, chance = pick([1, 2, 3], ["c", "d"], 4)
    assert rank == 4 and index in (0, 1) and chance == pytest.approx(1.0 / 1 / 2)
    _, rank, chance = pick([1, 2, 3, 4], ["c", "d"], 4)
    assert rank == 4 and chance == pytest.approx(1.0 / 1 / 2)
    _, rank, chance = Explorer(rate=1.0, rng=Always()).pick([1, 2, 3, 4, 5], ["c", "d"], 5)
    assert rank == 5 and chance == pytest.approx(1.0 / 2 / 2)


@pytest.mark.parametrize("limit", [1, 2, 3, 4, 5, 10])
def test_an_explored_search_never_returns_more_than_its_limit_nor_keys_of_results_it_dropped(tmp_path, kg_env, limit):
    project = built(tmp_path, kg_env)
    for rng in (Always(), random.Random(7)):
        exploring = hub_session(project, "agent")
        exploring.explorer = Explorer(rate=1.0, rng=rng)
        content = exploring.call("kg_search", {"query": "search", "limit": limit})["structuredContent"]
        ids = {r["id"] for r in content["results"]}
        assert len(content["results"]) <= limit
        assert set(content["matched"]) <= ids
        assert set(content["code"]) <= ids
        assert set(content["mentioned_by"]) <= ids


def test_an_explorer_puts_a_candidate_at_rank_4_only_where_the_limit_leaves_room(tmp_path, kg_env):
    project = built(tmp_path, kg_env)

    def answer(limit):
        session = hub_session(project, "agent")
        session.explorer = Explorer(rate=1.0, rng=Always())
        return session.call("kg_search", {"query": "search", "limit": limit})["content"][0]["text"]

    assert explore.marked(answer(3)) is None
    assert explore.marked(answer(4))[0] == 4
    assert answer(3) != answer(4)


def built_with_code_text(tmp_path, home):
    project = make_project(tmp_path, home)
    app = tmp_path / "demo-app"
    write(app / "app/settings.py", "LUMEN_CARDS_ENABLED = True\n")
    write(
        app / "app/views.py",
        "from app import settings\n\n\ndef page():\n    return settings.LUMEN_CARDS_ENABLED\n",
    )
    write(app / "app/templates/card.html", '<div class="course-card">\n  <app-course-card></app-course-card>\n</div>\n')
    write(app / "app/styles/card.scss", ".course-card {\n  color: red;\n}\n")
    commit(app, "cards")
    sync_build(project)
    return project


def test_search_finds_where_a_name_is_written_in_code_templates_and_stylesheets(tmp_path, kg_env):
    project = built_with_code_text(tmp_path, kg_env)
    session = hub_session(project, "agent")
    flag = session.call("kg_search", {"query": "LUMEN_CARDS_ENABLED"})
    data = flag["structuredContent"]
    ids = [r["id"] for r in data["results"]]
    assert "app:file:app/views.py" in ids
    assert data["code"]["app:file:app/views.py"] == [5]
    assert "[app:app/views.py] L5" in flag["content"][0]["text"].splitlines()

    selector = session.call("kg_search", {"query": "app-course-card"})["structuredContent"]
    assert selector["code"].get("app:file:app/templates/card.html") == [2]
    css = session.call("kg_search", {"query": "course-card"})["structuredContent"]
    assert css["code"].get("app:file:app/styles/card.scss") == [1]
    assert css["code"].get("app:file:app/templates/card.html") == [1]

    prose = session.call("kg_search", {"query": "Wire the server to search"})["structuredContent"]
    assert prose["code"] == {}
    asked = session.call("kg_search", {"query": "where do the views read LUMEN_CARDS_ENABLED"})["structuredContent"]
    assert "app:file:app/views.py" in asked["code"]

    assert not any("app-course-card" in (row[4] or "") for _, row in kept.rows_of(project).keyed)
    store = session.graph_store
    assert {nid for nid, _ in store.code_files(["course-card"], limit=2)} == {
        "app:file:app/templates/card.html",
        "app:file:app/styles/card.scss",
    }
    assert store.code_files(["course-card"], limit=1) == []


def test_search_keeps_to_the_repo_it_is_given(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    wide = session.call("kg_search", {"query": "search"})["structuredContent"]["results"]
    assert any(readable(r["id"]).partition(":")[0] != "app" for r in wide)
    for repo in ("app", "APP"):
        only = session.call("kg_search", {"query": "search", "repo": repo})["structuredContent"]["results"]
        assert only and all(in_repo(r, "app") for r in only)
    none = session.call("kg_search", {"query": "search", "repo": "northwind"})
    assert none["structuredContent"]["results"] == []
    assert "nothing of repo 'northwind' matched" in none["content"][0]["text"]


def test_code_words_read_a_short_query_whole_and_a_long_one_for_identifiers():
    from evo_agents.kg.search import code_words, lines_holding

    assert code_words("imsmanifest .hostname") == ["imsmanifest", "hostname"]
    assert code_words("sync_activity_logs SYNC_INTERVAL") == ["sync_activity_logs", "SYNC_INTERVAL"]
    assert code_words("where is the setting read in every view of the app") == []
    assert code_words("where is getCourseCard called in the lumen app") == ["getCourseCard"]
    assert code_words("ab 12 the") == []
    text = "x = 1\nLUMEN_FLAG = 2\nprint(LUMEN_FLAG_OLD)\n  lumen_flag()\n"
    assert lines_holding(text, ["LUMEN_FLAG"]) == [2, 4]
    breaks = "a\r\nlumen_flag\rb\x0cc lumen-flag\x1e\n\nLumen_Flag x\vlumen_flag lumen_flag\n"
    assert lines_holding(breaks, ["lumen_flag"], 5) == [2, 7, 8]
    assert lines_holding(breaks + "đ", ["lumen_flag"], 5) == [2, 7, 8]
    vi = "Bản ghi\u2028x Lumen\u0301-cảng\x85\u0301ghi đa\r\nÐa BAN$ ban\nkiểm-toán"
    assert lines_holding(vi, ["ban", "ghi"], 5) == [1, 3, 4] and lines_holding(vi, ["ban", "ghi"], 2) == [1, 3]
    assert lines_holding(vi, ["da", "toan", "lumen"], 5) == [3]
    assert lines_holding(vi, ["kiểm"], 1) == [] and lines_holding(vi, ["ghi\nx"], 5) == []


def test_the_stored_text_of_a_body_is_its_text_without_the_camel_case_parts_the_index_added():
    from evo_agents.kg import search

    for text in ("The FTX trial\n\nSam Bankman-Fried testified.", "getHTTPResponse reads the đường", "one line"):
        assert search.stored_text(search.index_text(text)) == search.fold(text)


def test_ids_in_a_row_that_differ_in_their_last_part_print_their_stem_once():
    lines = [
        "[plan:p/step:1] done",
        "  -> [app:docs/a.md]",
        "  -> [app:docs/b.md]",
        "  -> [app:src/c.py]",
        "[app:src/mod.py::run] L4-9",
        "[plugin.chats:message:12]",
        "[plugin.chats:message:7]",
        "[plugin.chats:message:300]",
        "[app:src/x.py]",
        "[app:src/y.py]",
        "  [::Y]",
        "[app:docs/one, two.md]",
        "[app:docs/three.md]",
        "[app:src/m.py::f]",
        "[app:src/m.py::g]",
    ]
    assert braced(lines) == [
        "[plan:p/step:1] done",
        "  -> [app:docs/{a.md,b.md}]",
        "  -> [app:src/c.py]",
        "[app:src/mod.py::run] L4-9",
        "[plugin.chats:message:{12,7,300}]",
        "[app:src/x.py]",
        "[app:src/y.py]",
        "  [::Y]",
        "[app:docs/one, two.md]",
        "[app:docs/three.md]",
        "[app:src/m.py::f]",
        "[app:src/m.py::g]",
    ]


def test_an_id_after_one_of_the_same_stem_is_written_from_the_last_colon_of_its_file_part():
    lines = [
        "[plugin.chats:message:94] '@a 2026-10-20T17:21:17Z' (internal,U audience chat:13)",
        "[plugin.chats:message:4263] '@b 2026-11-12T07:51:32Z'",
        "[plugin.chats:message:{5,6}]",
        "[plugin.chats:message:7] '@c'",
        "[plan:p/step:1] done",
        "  -> [plugin.chats:message:8]",
        "  -> [plugin.chats:message:9]",
        "[plugin.chats:message:10]",
        "[app:src/a.py] L3",
        "[app:src/b.py::run] L4-9",
        "  [#notes] L2",
        "  [app:src/b.py]",
        "[app:docs/{c.md,d.md}]",
        "[app:docs/e.md#intro] L1",
        "  -> [app:src/f.py]",
        "    > a passage",
        "[app:src/a.py::g]",
        "[repo:app] Repo",
        "[app]",
        "[app:x]",
    ]
    assert stemmed(lines) == [
        "[plugin.chats:message:94] '@a 2026-10-20T17:21:17Z' (internal,U audience chat:13)",
        "[:4263] '@b 2026-11-12T07:51:32Z'",
        "[:{5,6}]",
        "[:7] '@c'",
        "[plan:p/step:1] done",
        "  -> [plugin.chats:message:8]",
        "  -> [:9]",
        "[:10]",
        "[app:src/a.py] L3",
        "[:src/b.py::run] L4-9",
        "  [#notes] L2",
        "  [:src/b.py]",
        "[:docs/{c.md,d.md}]",
        "[:docs/e.md#intro] L1",
        "  -> [:src/f.py]",
        "    > a passage",
        "[:src/a.py::g]",
        "[repo:app] Repo",
        "[app]",
        "[app:x]",
    ]
    assert unstemmed(stemmed(lines)) == lines


def test_the_stems_and_braces_of_kg_search_ids_undo_to_one_whole_id_a_line():
    lines = [
        "[plugin.chats:message:94] '@a'",
        "[plugin.chats:message:4263] '@b'",
        "[plugin.chats:message:5]",
        "[plugin.chats:message:6]",
        "[plugin.chats:message:7] '@c'",
        "[plan:p/step:1] done",
        "  -> [app:docs/a.md]",
        "  -> [app:docs/b.md]",
        "  -> [app:src/c.py]",
        "[app:src/mod.py::run] L4-9",
        "    > a passage",
        "[app:src/x.py]",
        "[app:src/y.py]",
        "  [::Y]",
        "[app:docs/one, two.md]",
        "[app:docs/three.md]",
        "[app:src/m.py::f]",
        "[app:src/m.py::g]",
        "[repo:app] Repo",
        "[app]",
        "[app:x]",
    ]
    short = stemmed(braced(lines))
    assert short[1:3] == ["[:4263] '@b'", "[:{5,6}]"] and short[5:7] == [
        "  -> [app:docs/{a.md,b.md}]",
        "  -> [:src/c.py]",
    ]
    assert unbraced(unstemmed(short)) == lines


def test_a_plugin_ranker_leaves_an_explored_kg_search_as_it_was_and_reorders_an_unmarked_one(
    tmp_path, kg_env, monkeypatch
):
    import asyncio
    from types import SimpleNamespace

    from evo_agents.hub.server import rankers

    project = built(tmp_path, kg_env)
    asked = []

    async def reverse(state, found, query, source, hits, cleared):
        asked.append([hit.id for hit in hits])
        return [hit.id for hit in reversed(hits)]

    monkeypatch.setattr(rankers, "rerank", reverse)
    access = SimpleNamespace(rules=SimpleNamespace(), name="p", project_id=1)
    ranker = rankers.Ranker("p", "r", "sink", lambda *a: None, "proj", 1)
    monkeypatch.setattr(rankers, "clears", lambda *a: True)

    def reranked(session, args):
        result = session.call("kg_search", args)
        return result, asyncio.run(rankers.rerank_kg(None, access, args["query"], result, [ranker]))

    for query in ("search", "KB-01"):
        for rng in (Always(), random.Random(7)):
            exploring = hub_session(project, "agent")
            exploring.explorer = Explorer(rate=1.0, rng=rng)
            before, after = reranked(exploring, {"query": query, "limit": 5})
            text = before["content"][0]["text"]
            if not explore.marked(text):
                continue
            assert after["structuredContent"]["reranked"] is False
            assert after["content"] == before["content"]
            assert after["structuredContent"]["results"] == before["structuredContent"]["results"]
            lines = after["content"][0]["text"].splitlines()
            rank, _, ref = explore.marked(lines[-1])
            assert readable(after["structuredContent"]["results"][rank - 1]["id"]) == ref
    assert not asked

    plain = hub_session(project, "agent")
    before, after = reranked(plain, {"query": "search", "limit": 5})
    assert "explored:" not in before["content"][0]["text"]
    ids = [r["id"] for r in before["structuredContent"]["results"]]
    assert after["structuredContent"]["reranked"] is True
    assert [r["id"] for r in after["structuredContent"]["results"]] == ids[::-1]


def test_a_marker_line_is_told_from_a_result_line_even_when_the_name_has_spaces():
    marked = explore.MARK.format(rank=4, p=0.0125, ref="app:docs/a b.md#some heading")
    assert explore.ends_marked("2 results\n  [a]\n  [b]\n" + marked)
    assert not explore.ends_marked("2 results\n  [a]\n  explored: rank 4, p=0.01, [x]\n  [b]")
    assert not explore.ends_marked("2 results\n  [a]\n  [b]")


KG_NAMES = ["kg_search", "kg_context", "kg_node", "kg_impact", "kg_path", "kg_status", "kg_more"]
READ_HINTS = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}


def check_titled(listed):
    assert [t["name"] for t in listed] == KG_NAMES
    for t in listed:
        assert t["title"]
        assert t.get("annotations") == (None if t["name"] == "kg_more" else READ_HINTS), t["name"]


def test_kg_serve_lists_titles_and_hints_when_bound(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    check_titled(handle(session, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"])


def test_kg_serve_lists_titles_and_hints_without_a_project(tmp_path, kg_env):
    session = hub_session(built(tmp_path, kg_env), "agent")
    session.projectless = True
    check_titled(handle(session, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"])


def test_hub_and_cli_share_one_declaration_of_kg_tool_metadata():
    from evo_agents.hub.mcp.tools import TOOLS as HUB_TOOLS

    hub = {t["name"]: t for t in HUB_TOOLS if t["name"] in KG_NAMES}
    for t in serve.TOOLS:
        assert hub[t["name"]]["title"] == t["title"]
        if "annotations" in t:
            assert hub[t["name"]]["annotations"] == t["annotations"]
    assert hub["kg_more"]["annotations"] == READ_HINTS


def test_mcp_sdk_client_reads_titles_and_hints_from_the_cli(tmp_path):
    import asyncio
    import os
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {**os.environ, "HOME": str(tmp_path), "EVO_HUB_HOME": str(tmp_path / "hub")}
    for key in ("CLAUDE_PROJECT_DIR", "EVO_KG_PROJECT"):
        env.pop(key, None)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "evo_agents", "kg", "serve"], env=env, cwd=tmp_path
    )

    async def listed():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            return (await client.list_tools()).tools

    tools = asyncio.run(listed())
    assert [t.name for t in tools] == KG_NAMES
    assert all(t.title for t in tools)
    for t in tools:
        if t.name == "kg_more":
            assert t.annotations is None
        else:
            assert t.annotations.read_only_hint is True and t.annotations.destructive_hint is False
            assert t.annotations.idempotent_hint is True and t.annotations.open_world_hint is False
