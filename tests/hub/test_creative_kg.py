from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytest.importorskip("sqlalchemy", reason="the hub tables need the hub-server extra, evo-ak[hub-server]")

from sqlalchemy import update

from evo_agents.hub.kg.sources.plugins import SourceFailure, checked
from evo_agents.hub.server.docs import typed
from evo_agents.hub.server.docs.kg import document_item, left_out
from evo_agents.hub.server.docs.models import KgDocument
from evo_agents.hub.tables import core as tables
from tests.hub import pg

SOURCE = "plugin.docs"
LEVELS = ["public", "internal", "customer", "secret"]
ONTOLOGY = {
    "node_kinds": ["Campaign", "Audience", "Approval", "Insight"],
    "relations": [{"name": "targets", "domain": ["Campaign"], "range": ["Audience"]}, "approves"],
}
FRAME = typed.Frame.of(LEVELS, ONTOLOGY)
SAVED = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
CAMPAIGN, AUDIENCE, APPROVAL, LEAK = (
    "lumen-spring-campaign",
    "lumen-audience-makers",
    "lumen-spring-approval",
    "lumen-open-brief",
)
needs_db = pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)


def front(**fields) -> str:
    lines = [f"{key}: {value}" for key, value in fields.items()]
    return "---\n" + "\n".join(lines) + "\n---\n"


def campaign_body(chat: int | str) -> str:
    links = f"{{targets: {AUDIENCE}, follows: lumen-x, approves: Not_A_Slug}}"
    block = front(type="Campaign", links=links, level="internal", audience=f"chat:{chat}")
    return block + "# Spring\n\nThe Northwind spring campaign speaks to makers who build at night.\n"


def test_a_block_declares_the_type_links_level_and_audience_the_project_lets_it():
    found = typed.declared(campaign_body(12), FRAME)
    assert (found.kind, found.level, found.audience, found.closed) == ("Campaign", "internal", ("chat:12",), False)
    assert found.links == (("targets", AUDIENCE),)
    assert found.text.startswith("# Spring") and "---" not in found.text
    plain = typed.declared("# Notes\n\nNo block.\n", FRAME)
    assert plain == typed.Declared("# Notes\n\nNo block.\n")
    hub_kind = typed.declared(front(type="Document", level="top"), FRAME)
    assert hub_kind.kind is None and hub_kind.level == "secret"
    assert typed.declared(front(type="Campaign"), typed.Frame.of(LEVELS, None)).kind is None
    shouting = typed.Frame.of(LEVELS, {"node_kinds": ["DOCUMENT", "COMMIT", "Campaign"]})
    assert shouting.kinds == {"Campaign"}
    broken = "---\ntype: [Campaign\n---\nText.\n"
    assert typed.declared(broken, FRAME) == typed.Declared(broken)
    closed = typed.declared(front(type="Insight", audience="[chat:3, team:lumen]"), FRAME)
    assert closed.closed and closed.audience == ()


def said(kind: str, frame: typed.Frame = FRAME) -> str:
    (problem,) = typed.problems(typed.declared(front(type=kind), frame), frame, "northwind")
    return problem


def test_a_type_or_relation_the_ontology_lacks_is_dropped_and_said_with_its_fix():
    found = typed.declared(campaign_body(12), FRAME)
    assert (found.kind, found.dropped_kind, found.dropped_relations) == ("Campaign", None, ("follows",))
    (relation,) = typed.problems(found, FRAME, "northwind")
    assert relation == (
        "link follows is left out of the graph: neither the hub nor the ontology of project northwind knows that "
        "relation; add it to relations in ontology.yaml, then run `evo-agents hub kg push`"
    )
    brief = typed.declared(front(type="Brief"), FRAME)
    assert (brief.kind, brief.dropped_kind) == (None, "Brief")
    assert said("Brief") == (
        "type Brief is left out of the graph: the ontology of project northwind adds no such node kind; add it to "
        "node_kinds in ontology.yaml, then run `evo-agents hub kg push`"
    )
    assert said("Campaign", typed.Frame.of(LEVELS, None)) == (
        "type Campaign is left out of the graph: project northwind has no ontology on the hub; add ontology.yaml "
        "with node kind Campaign to the project's harness, then run `evo-agents hub kg push`"
    )
    assert said("CAMPAIGN").endswith("the ontology of project northwind spells it Campaign")
    assert "a kind of the hub itself" in said("document")
    assert "starts with a capital letter" in said("brief-note")
    assert (
        "lower-case letters and underscores"
        in typed.problems(typed.declared(front(links="{Targets: lumen-x}"), FRAME), FRAME, "northwind")[0]
    )
    assert typed.problems(typed.declared("# Notes\n", FRAME), FRAME, "northwind") == []


def test_the_source_counts_what_its_documents_leave_out_and_the_build_keeps_it():
    found = {slug: typed.declared(front(type="Brief"), FRAME) for slug in ("lumen-a", "lumen-b")}
    found["lumen-c"] = typed.declared(campaign_body(3), FRAME)
    problems = left_out(found, FRAME, "northwind")
    assert [problem.rsplit(" (", 1)[1] for problem in problems] == ["1 document(s))", "2 document(s))"]
    assert problems[0].startswith("link follows ") and problems[1].startswith("type Brief ")
    kept = checked(SOURCE, "docs", {"items": [], "problems": problems}, {}, "northwind")
    assert kept.problems == tuple(problems)
    assert checked(SOURCE, "docs", {"items": []}, {}, "northwind").problems == ()
    with pytest.raises(SourceFailure, match="problems that are not a list of lines"):
        checked(SOURCE, "docs", {"items": [], "problems": "type Brief"}, {}, "northwind")


def test_the_label_is_the_stored_one_joined_with_the_declared_level_and_audience():
    found = typed.Declared("", level="customer", audience=("chat:4",))
    stored = {"level": "internal", "integrity": "U"}
    assert typed.label(stored, found, tuple(LEVELS)) == {"level": "customer", "integrity": "U", "audience": ["chat:4"]}
    lower = typed.Declared("", level="public")
    assert typed.label({"level": "secret"}, lower, tuple(LEVELS)) == {"level": "secret"}
    joined = typed.label({"level": "internal", "audience": ["chat:9"]}, found, tuple(LEVELS))
    assert joined["audience"] == ["chat:4", "chat:9"]


def test_the_item_of_a_typed_document_declares_its_node_its_edges_and_its_label():
    row = KgDocument(CAMPAIGN, "Spring campaign", {"level": "internal"}, 2, "alice", campaign_body(12), SAVED)
    targets = {AUDIENCE: typed.node_id(SOURCE, "Audience", AUDIENCE)}
    item = document_item(SOURCE, row, None, (typed.declared(row.body, FRAME), FRAME), targets)
    typed_id = f"{SOURCE}:campaign:{CAMPAIGN}"
    assert item["props"]["graph"] == {
        "nodes": [
            {
                "id": typed_id,
                "kind": "Campaign",
                "name": "Spring campaign",
                "props": {"document": CAMPAIGN, "locked": True},
            }
        ],
        "edges": [
            {"src": f"{SOURCE}:document:{CAMPAIGN}", "rel": "defines", "dst": typed_id},
            {"src": typed_id, "rel": "targets", "dst": f"{SOURCE}:audience:{AUDIENCE}"},
        ],
    }
    assert item["body"]["text"].startswith("# Spring")
    knowledge = {"policy": {"levels": LEVELS}}
    (kept,) = checked(SOURCE, "docs", {"items": [item]}, knowledge, "northwind").items
    assert kept["label"] == {"level": "internal", "integrity": "U", "audience": ["chat:12"]}


@pytest.fixture
def hub(hub_db, tmp_path, s3):
    from tests.hub import live
    from tests.hub.test_kg import PROJECT, grant, open_hub

    client, found = open_hub(hub_db, tmp_path, s3)
    try:
        grant(client, found.admin, "owner", "admin", "internal")
        found.owner = live.bearer(live.insert_token(hub_db, "owner"))
        on = client.post(f"/v1/projects/{PROJECT}/plugins/docs/enable", json={"permissions": []}, headers=found.owner)
        assert on.status_code == 200, on.text
        body = {"title": "Lumen brand space", "people": ["alice", "dave"], "agents": [PROJECT]}
        made = client.post("/v1/chats", json=body, headers=found.alice)
        assert made.status_code == 201, made.text
        found.space = made.json()["id"]
        yield found
    finally:
        client.__exit__(None, None, None)


def _rebuild(hub) -> None:
    from tests.hub.test_kg import PROJECT, build_rows, run_jobs, served

    assert hub.client.post(f"/v1/kg/{PROJECT}/builds", headers=hub.alice).status_code == 202
    run_jobs(hub.db, hub.s3, hub.worker_dir)
    served(hub)
    built = build_rows(hub)[0]
    assert built["status"] == "succeeded", built.get("error")


@needs_db
def test_declared_documents_are_typed_nodes_of_their_brand_space_and_locked_above_the_clearance(hub, tmp_path):
    from tests.hub.live import sql
    from tests.hub.test_docs_kg import found_ids, save
    from tests.hub.test_kg import call_tool, tool_ok
    from tests.hub.test_kg_postgres_build import project_id
    from tests.hub.test_srs_tasks_plugin_kg import machine, node

    machine(hub, tmp_path)
    configs = tables.kg_configs
    sql(hub.db, update(configs).where(configs.c.project_id == project_id(hub)).values(ontology=ONTOLOGY))
    space = hub.space
    save(hub, CAMPAIGN, "Spring campaign", campaign_body(space))
    makers = front(type="Audience", audience=f"chat:{space}") + "Makers who build at night, in Lumen workshops.\n"
    save(hub, AUDIENCE, "Night makers", makers)
    approval = front(type="Approval", level="customer", links=f"{{approves: {CAMPAIGN}}}") + "Signed by the lead.\n"
    save(hub, APPROVAL, "Spring approval", approval, "owner")
    save(hub, LEAK, "Open brief", front(type="Insight", audience="team:lumen") + "A brief for everyone.\n")
    _rebuild(hub)

    typed_id, audience_id = f"{SOURCE}:campaign:{CAMPAIGN}", f"{SOURCE}:audience:{AUDIENCE}"
    for member in ("alice", "dave"):
        campaign = node(hub, typed_id, member)
        assert (campaign["kind"], campaign["name"]) == ("Campaign", "Spring campaign")
        assert campaign["label"] == {
            "level": "internal",
            "location": "any",
            "integrity": "U",
            "audience": [f"chat:{space}"],
        }
    edges = tool_ok(hub, "kg_node", {"id": typed_id})["structuredContent"]
    assert {(e["rel"], e["node"]) for e in edges["out"]} >= {("targets", audience_id)}
    assert ("defines", f"{SOURCE}:document:{CAMPAIGN}") in {(e["rel"], e["node"]) for e in edges["in"]}
    assert node(hub, audience_id)["kind"] == "Audience"
    assert node(hub, f"{SOURCE}:document:{CAMPAIGN}")["label"]["audience"] == [f"chat:{space}"]
    assert typed_id in found_ids(hub, "spring campaign speaks to makers") or any(
        hit.startswith(f"{SOURCE}:document:{CAMPAIGN}") for hit in found_ids(hub, "spring campaign speaks to makers")
    )

    for hidden in (typed_id, audience_id, f"{SOURCE}:document:{CAMPAIGN}"):
        assert call_tool(hub, "kg_node", {"id": hidden}, member="carol").json()["isError"], hidden
    hits = found_ids(hub, "spring campaign speaks to makers", "carol") + found_ids(hub, "night makers", "carol")
    assert not any(hit.startswith((typed_id, audience_id, f"{SOURCE}:document:")) for hit in hits), hits

    approval_id = f"{SOURCE}:approval:{APPROVAL}"
    locked = tool_ok(hub, "kg_node", {"id": approval_id})["structuredContent"]
    assert locked["node"] == {
        "id": approval_id,
        "kind": "Approval",
        "label": {"level": "customer", "location": "any", "integrity": "U"},
        "locked": True,
    }
    assert (locked["out"], locked["in"], locked["evidence"]) == ([], [], [])
    assert "Signed by the lead" not in str(locked) and "Spring approval" not in str(locked)
    assert node(hub, approval_id, "dave")["name"] == "Spring approval"
    document = call_tool(hub, "kg_node", {"id": f"{SOURCE}:document:{APPROVAL}"}).json()
    assert document["isError"]

    for gone in (f"{SOURCE}:insight:{LEAK}", f"{SOURCE}:document:{LEAK}"):
        assert call_tool(hub, "kg_node", {"id": gone}, member="dave").json()["isError"], gone


@needs_db
def test_a_save_and_a_build_say_which_declared_type_and_relation_the_ontology_lacks(hub, tmp_path):
    from tests.hub.live import sql
    from tests.hub.test_docs_kg import save
    from tests.hub.test_kg import PROJECT, build_rows
    from tests.hub.test_kg_postgres_build import project_id
    from tests.hub.test_srs_tasks_plugin_kg import machine

    machine(hub, tmp_path)
    configs = tables.kg_configs
    sql(hub.db, update(configs).where(configs.c.project_id == project_id(hub)).values(ontology=ONTOLOGY))
    brief = front(type="Brief", links=f"{{targets: {AUDIENCE}, briefs: {CAMPAIGN}}}") + "Makers first.\n"
    saved = save(hub, "lumen-brief", "Lumen brief", brief)
    assert saved["version"] == 1
    assert [warning.split(":")[0] for warning in saved["warnings"]] == [
        "type Brief is left out of the graph",
        "link briefs is left out of the graph",
    ]
    assert "add it to node_kinds in ontology.yaml, then run `evo-agents hub kg push`" in saved["warnings"][0]
    assert save(hub, CAMPAIGN, "Spring campaign", campaign_body(hub.space))["warnings"] == [
        typed.relation_problem("follows", FRAME, PROJECT)
    ]
    assert save(hub, "lumen-note", "Lumen note", "# Note\n\nNo block.\n")["warnings"] == []
    _rebuild(hub)

    problems = build_rows(hub)[0]["problems"]
    assert problems == [
        f"{SOURCE}: {saved['warnings'][1]} (1 document(s))",
        f"{SOURCE}: {typed.relation_problem('follows', FRAME, PROJECT)} (1 document(s))",
        f"{SOURCE}: {saved['warnings'][0]} (1 document(s))",
    ]
    health = hub.client.get(f"/v1/projects/{PROJECT}/curator/kg-health", headers=hub.alice)
    assert health.status_code == 200, health.text
    assert health.json()["builds"][0]["coverage"]["problems"] == problems
