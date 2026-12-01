"""Curation: the decisions writers took on the hub, as the next build applies them at the binding stage and as the
kg tools then show the graph (``evo_agents.kg.pipeline.curation``, ``evo_agents.hub.kg.sources.decisions``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

pytest.importorskip("sqlalchemy", reason="the hub's source of decisions needs the hub-server extra")

from evo_agents.hub.kg.sources import decisions as kg_decisions
from evo_agents.hub.kg.sources.plugins import HUB, checked, keep_sources, knowledge_with
from evo_agents.kg import clusters
from evo_agents.kg.graph_model import edge_id
from evo_agents.kg.pipeline.curation import curation_item
from evo_agents.kg.project import load_project_at
from evo_agents.kg.sync import sync_project
from tests.kg.built import build, snapshot_of
from tests.kg.hub_graph import hub_session
from tests.kg.projects import make_project

RANK = "symbol:app:app/search.py::rank_results"
SEARCH = "symbol:app:app/search.py::search"
HANDLE = "symbol:app:app/server.py::Server.handle"
SEARCH_PY = "app:file:app/search.py"
SERVER_PY = "app:file:app/server.py"
GUIDE = "app:file:docs/guide.md"
OLD = "app:file:docs/old.md"
LABEL = {"level": "internal", "integrity": "U", "projects": ["demo"]}


def row(number: int, kind: str, src: str, rel: str | None = None, dst: str | None = None, reason: str = "why"):
    return SimpleNamespace(number=number, kind=kind, src=src, rel=rel, dst=dst, reason=reason)


def curated(tmp_path, home, rows: list):
    """The demo project built with the hub's source of the decisions ``rows``: (project, the build as a reader of every
    audience reads it, build, report)."""
    project = make_project(tmp_path, home)
    sync_project(project)
    path = project.harness.root / "knowledge.yaml"
    knowledge = yaml.safe_load(path.read_text(encoding="utf-8"))
    answer = {"items": [kg_decisions.curation_item(rows, LABEL)], "identifiers": []}
    source = checked(kg_decisions.SOURCE, HUB, answer, knowledge, "demo")
    path.write_text(yaml.safe_dump(knowledge_with(knowledge, [source]), sort_keys=True), encoding="utf-8")
    project = load_project_at(project.harness.root, home)
    keep_sources(project, [source])
    report = build(project)
    assert report.ok, report.errors
    return project, snapshot_of(project).view(frozenset({"*"})), report.build_id, report


DECISIONS = [
    row(1, "merge", OLD, dst=GUIDE),
    row(2, "link", SERVER_PY, "verifies", SEARCH_PY),
    row(3, "deprecate", RANK, reason="ranking moved to the index"),
    row(4, "deprecate", HANDLE, "calls", SEARCH, reason="the server calls the index now"),
    row(5, "link", SERVER_PY, "implements", "usecase:KB-02"),  # an identifier's node, by its id
]


def test_curation_merges_links_and_deprecates_at_the_binding_stage(tmp_path, kg_env):
    _project, view, b, report = curated(tmp_path, kg_env, DECISIONS)
    # A merge is a same_as: the smallest id stays and the other is its alias.
    assert view.node(OLD) is None and view.alias_of(OLD) == GUIDE
    assert OLD in view.node(GUIDE)["aliases"]
    # A link is a declared edge that names its decision.
    added = next(e for e in view.edges_of(SERVER_PY, direction="out") if e["rel"] == "verifies")
    assert added["dst"] == SEARCH_PY and added["status"] == "declared" and added["props"] == {"decision": 2}
    implements = [e for e in view.edges_of(SERVER_PY, direction="out") if e["rel"] == "implements"]
    assert [(e["dst"], e["props"]) for e in implements] == [("usecase:KB-02", {"decision": 5})]
    # A deprecation marks the node or edge it names, with its reason and decision; neither leaves the graph.
    assert view.node(RANK)["props"]["deprecated"] == {"reason": "ranking moved to the index", "decision": 3}
    calls = next(e for e in view.edges_of(HANDLE, direction="out") if e["rel"] == "calls")
    assert calls["id"] == edge_id(HANDLE, "calls", SEARCH)
    assert calls["props"]["deprecated"] == {"reason": "the server calls the index now", "decision": 4}
    assert report.coverage["curation"] == {"deprecated": 2, "orphans": 0}


def test_curation_orphans_are_skipped_and_never_break_the_build(tmp_path, kg_env):
    gone = "app:file:app/gone.py"
    rows = [
        row(1, "merge", gone, dst=GUIDE),
        row(2, "link", gone, "verifies", SEARCH_PY),
        row(3, "deprecate", gone),
        row(4, "deprecate", HANDLE, "imports", SEARCH),  # no such edge
        row(5, "deprecate", RANK),
        row(6, "link", SERVER_PY, "implements", "usecase:KB-99"),  # no such requirement: the link makes none
    ]
    _project, view, b, report = curated(tmp_path, kg_env, rows)
    assert view.node(gone) is None and view.alias_of(gone) is None
    assert not [e for e in view.edges_of(SEARCH_PY, direction="in") if e["rel"] == "verifies"]
    assert view.node("usecase:KB-99") is None
    assert not [e for e in view.edges_of(SERVER_PY, direction="out") if e["rel"] == "implements"]
    assert report.coverage["curation"] == {"deprecated": 1, "orphans": 2}
    assert view.node(RANK)["props"]["deprecated"]["decision"] == 5


def test_curation_item_of_unreadable_or_foreign_entries_gives_no_fact():
    index = {"ids": {RANK}, "url": {}, "symbol": {}, "step": {}, "repo": {}, "path": {}, "seam": {}, "plan": {}}
    record = {"id": kg_decisions.ITEM, "kind": "binding", "props": {"curation": True}}
    assert curation_item(record, ": not yaml [", index) == []
    assert curation_item(record, "decisions: [1, {kind: rename, decision: 2}]", index) == []
    facts = curation_item(record, "decisions: [{decision: 3, kind: deprecate, id: x, reason: r}]", index)
    assert facts == [{"t": "deprecate", "id": "x", "reason": "r", "decision": 3}]


def test_deprecated_parts_are_left_out_of_search_context_path_and_impact_unless_asked(tmp_path, kg_env):
    project, _view, _b, _report = curated(tmp_path, kg_env, DECISIONS)
    session = hub_session(project, "agent")

    def text(name: str, args: dict) -> str:
        found = session.call(name, args)
        assert not found.get("isError"), found
        return found["content"][0]["text"]

    shown = "::rank_results]"  # the node's id as the tools print it, not the query they echo
    assert shown not in text("kg_search", {"query": "rank_results"})
    assert shown in text("kg_search", {"query": "rank_results", "deprecated": True})
    assert shown not in text("kg_context", {"ids": [SEARCH], "hops": 1})
    assert shown in text("kg_context", {"ids": [SEARCH], "hops": 1, "deprecated": True})
    # kg_impact does not walk the deprecated call from Server.handle to search.
    assert "Server.handle" not in text("kg_impact", {"id": SEARCH, "depth": 1})
    assert "Server.handle" in text("kg_impact", {"id": SEARCH, "depth": 1, "deprecated": True})
    hidden = session.call("kg_path", {"from": HANDLE, "to": RANK})
    assert hidden.get("isError") or "no path" in hidden["content"][0]["text"]
    assert shown in text("kg_path", {"from": HANDLE, "to": RANK, "deprecated": True})


def test_search_leaves_deprecated_nodes_out_before_it_cuts_the_list(tmp_path, kg_env):
    _project, view, b, _report = curated(tmp_path, kg_env, DECISIONS)
    assert view.search("rank_results", limit=1)[0] == RANK  # its name: first, deprecated or not
    kept = view.search("rank_results", limit=1, deprecated=False)
    assert kept and RANK not in kept  # the room it took goes to the next node


def test_kg_node_states_the_deprecation_and_its_reason(tmp_path, kg_env):
    project, _view, _b, _report = curated(tmp_path, kg_env, DECISIONS)
    session = hub_session(project, "agent")
    found = session.call("kg_node", {"id": RANK})
    text = found["content"][0]["text"]
    assert "deprecated: ranking moved to the index (decision 3)" in text
    assert found["structuredContent"]["node"]["props"]["deprecated"]["decision"] == 3


@pytest.mark.skipif(not clusters.available(), reason="graspologic-native is not installed")
def test_the_review_queue_of_a_build_leaves_out_what_its_decisions_settled(tmp_path, kg_env):
    cluster_md, contracts = "harness:file:CLUSTER.md", "harness:file:contracts.yaml"
    _project, view, b, _report = curated(tmp_path / "before", kg_env, [row(1, "deprecate", "app:file:app/gone.py")])
    before = {(i["rule"], i["evidence"][0]) for i in view.review_items()}
    assert {("unmentioned_document", cluster_md), ("cluster_without_knowledge", contracts)} <= before
    rows = [row(1, "link", GUIDE, "mentions", cluster_md), row(2, "deprecate", contracts)]
    _project, view, b, report = curated(tmp_path / "after", kg_env, rows)
    after = {(i["rule"], i["evidence"][0]) for i in view.review_items()}
    assert after == before - {("unmentioned_document", cluster_md), ("cluster_without_knowledge", contracts)}
    assert sum(report.coverage["review"].values()) == len(after)
