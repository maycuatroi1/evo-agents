from __future__ import annotations

import json
from datetime import timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, literal, select

from evo_agents.hub.access import ProjectRules
from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.kg.service.audience import person_audience, reader_audience
from evo_agents.hub.server.security import Principal, RunScope
from evo_agents.hub.tables import core as tables
from evo_agents.kg.serve import core as serve
from evo_agents.schema.policy import Label
from tests.hub.kg_fixture import AGENT, LEVELS
from tests.hub.test_mcp import MCP_HEADERS, call
from tests.kg import built as memory

A, B = "aud", "aud-b"
PLAN, M1, M2, M3 = "chat:text:plan", "chat:text:m1", "chat:text:m2", "chat:text:m3"
K7, K9 = "code:K-7", "code:K-9"
GB = f"grant:{B}:internal"
GRANTS = {
    "alice": {A: ("writer", "internal"), B: ("writer", "internal")},
    "dave": {A: ("reader", "internal"), B: ("reader", "internal")},
    "bob": {A: ("reader", "internal")},
    "carol": {A: ("reader", "internal")},
}
KNOWLEDGE = """\
version: 1
project: aud
policy:
  levels: [public, internal, customer, secret]
  sinks:
    - {{id: claude-code@anthropic, kind: agent-session, clearance: {{level: customer}}}}
    - {{id: hub, kind: hub, clearance: {{level: customer}}}}
sources:
  - id: chat
    connector: "python:tests.kg.test_audience:connector"
    config: {{file: '{file}'}}
    label: {{level: internal, integrity: U}}
"""


def registration(name: str) -> dict:
    return {
        "levels": LEVELS,
        "locations": ["any"],
        "default_label": {"level": "internal"},
        "sinks": [
            {"id": AGENT, "kind": "agent-session", "clearance": {"level": "customer"}},
            {"id": "hub", "kind": "hub", "clearance": {"level": "customer"}},
        ],
        "repos": [{"name": "app", "path": "app", "origin": f"https://git.example.org/{name}/app.git"}],
        "harness": {"name": name, "workspace": "~/ws", "path": f"{name}-harness"},
    }


def items(one: int, two: int) -> list[dict]:

    def said(src: str, node: str, mentioned: str) -> dict:
        return {
            "nodes": [{"id": node, "kind": "Code", "name": node.removeprefix("code:")}],
            "edges": [{"src": src, "rel": "mentions", "dst": mentioned}],
        }

    first, second = f"chat:{one}", f"chat:{two}"
    return [
        {"key": "plan", "title": "Release plan", "text": "Release plan for the search service."},
        {
            "key": "m1",
            "title": "#1 alice",
            "text": "The kiwi rollout breaks the search service.",
            "audience": sorted([first, GB]),
            "graph": said(M1, K9, PLAN),
        },
        {
            "key": "m2",
            "title": "#2 dave",
            "text": "Kiwi rollout fixed after the search service restart.",
            "audience": [first],
            "graph": said(M2, K7, PLAN),
        },
        {
            "key": "m3",
            "title": "#3 alice",
            "text": "Mango picks up what chat one said.",
            "audience": sorted([second, GB]),
            "graph": said(M3, K7, M2),
        },
    ]


def synced(root: Path, monkeypatch, one: int, two: int):
    from evo_agents.kg.project import load_project_at
    from evo_agents.kg.sync import sync_project

    harness, home, spec = root / f"{A}-harness", root / "kg-home", root / "chat.json"
    harness.mkdir(parents=True)
    spec.write_text(json.dumps({"items": items(one, two)}))
    (harness / "harness.yaml").write_text(f"name: {A}\nrepos: []\nknowledge_file: knowledge.yaml\n")
    (harness / "knowledge.yaml").write_text(KNOWLEDGE.format(file=spec))
    monkeypatch.setenv("EVO_KG_HOME", str(home))
    project = load_project_at(harness, home)
    assert all(result.ok for result in sync_project(project, ["chat"]))
    return project


def build(root: Path, monkeypatch, one: int, two: int) -> SimpleNamespace:
    project = synced(root, monkeypatch, one, two)
    report = memory.build(project)
    assert report.ok, report.errors
    return SimpleNamespace(rows=memory.rows_of(project), report=report)


def install(db, cache: Path, graph: SimpleNamespace) -> None:
    import asyncio

    from evo_agents.hub.kg.store import rows as kg_graph_rows
    from tests.hub.test_kg_postgres_build import make_engine

    report, projects = graph.report, tables.projects
    found = select(
        projects.c.id,
        literal("succeeded"),
        literal(report.content_hash),
        literal(report.nodes),
        literal(report.edges),
        func.now(),
        func.now(),
    ).where(projects.c.name == A)
    columns = ["project_id", "status", "content_hash", "nodes", "edges"]
    built = insert(tables.kg_builds).from_select([*columns, "started_at", "finished_at"], found)
    ((build_id, project_id),) = live.sql(db, built.returning(tables.kg_builds.c.id, tables.kg_builds.c.project_id))
    rows = graph.rows

    async def keep():
        engine = make_engine(db)
        try:
            async with engine.begin() as conn:
                await kg_graph_rows.GraphStore(conn, project_id).write(build_id, rows)
        finally:
            await engine.dispose()

    asyncio.run(keep())


def done(response, status: int = 200) -> dict | None:
    assert response.status_code == status, response.text
    return response.json() if response.content else None


@pytest.fixture
def hub(hub_db, tmp_path, monkeypatch):
    config = HubConfig(
        dsn=hub_db.dsn,
        data_dir=tmp_path / "cache",
        pool_min_size=1,
        pool_max_size=4,
        pool_timeout=3.0,
        admins=frozenset({live.ADMIN}),
        public_url="https://hub.test",
    )
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        admin = live.bearer(live.insert_token(hub_db, live.ADMIN))
        for name in (A, B):
            done(client.put(f"/v1/projects/{name}", json=registration(name), headers=admin))
        members = {}
        for login, grants in GRANTS.items():
            for project, (role, level) in grants.items():
                body = {"role": role, "max_level": level}
                done(client.put(f"/v1/admin/projects/{project}/grants/{login}", json=body, headers=admin))
            members[login] = live.bearer(live.insert_token(hub_db, login))
        chats = []
        for title in ("Kiwi rollout", "Mango"):
            body = {"title": title, "people": ["alice", "dave"], "agents": [A, B]}
            chats.append(done(client.post("/v1/chats", json=body, headers=members["alice"]), 201)["id"])
        one, two = chats
        done(client.delete(f"/v1/chats/{one}/agents/{B}", headers=members["alice"]), 204)
        done(client.put(f"/v1/chats/{one}/people/bob", headers=members["alice"]))
        graph = build(tmp_path / "laptop", monkeypatch, one, two)
        install(hub_db, tmp_path / "cache", graph)
        yield SimpleNamespace(client=client, db=hub_db, admin=admin, one=one, two=two, graph=graph, **members)


def rest(hub, login: str, tool: str, **arguments) -> dict:
    body = {"arguments": arguments, "sink": AGENT}
    return done(hub.client.post(f"/v1/kg/{A}/tools/{tool}", json=body, headers=getattr(hub, login)))


def mcp(hub, login: str, tool: str, **arguments) -> dict:
    headers = {**getattr(hub, login), **MCP_HEADERS, "X-Evo-Project": A}
    return done(hub.client.post("/mcp", json=call(7, tool, arguments, data=True), headers=headers))["result"]


def web(hub, login: str, path: str, status: int = 200, **params) -> dict | None:
    return done(hub.client.get(f"/v1/kg/{A}/{path}", params=params, headers=getattr(hub, login)), status)


def data(result: dict) -> dict:
    assert not result.get("isError"), result
    return result["structuredContent"]


def found(result: dict) -> set[str]:
    return {n["id"] for n in data(result)["results"]}


def seen(result: dict) -> bool:
    return not result.get("isError")


def mentions(node: dict, way: str) -> set[str]:
    return {e["node"] for e in node[way] if e["rel"] == "mentions"}


def user_id(hub, login: str) -> int:
    return live.sql(hub.db, select(tables.users.c.id).where(tables.users.c.login == login))[0][0]


def on_hub(hub, work):

    async def run(engine):
        async with engine.begin() as conn:
            return await work(conn)

    return hub.client.portal.call(partial(run, hub.client.app.state.engine))


def test_a_member_in_no_chat_sees_no_node_edge_count_or_search_result_of_one(hub):
    for read in (rest, mcp):
        assert found(read(hub, "carol", "kg_search", query="kiwi rollout")) == set()
        assert found(read(hub, "carol", "kg_search", query="search service")) == {PLAN}
        assert not any(seen(read(hub, "carol", "kg_node", id=node)) for node in (M1, M2, M3, K7, K9))
        assert mentions(data(read(hub, "carol", "kg_node", id=PLAN)), "in") == set()
        assert data(read(hub, "carol", "kg_impact", id=PLAN))["documents"] == []
    assert web(hub, "carol", "nodes", q="kiwi rollout")["results"] == []
    assert web(hub, "carol", "node", 404, id=M2) is not None
    around = web(hub, "carol", "neighbourhood", id=PLAN)
    assert {n["id"] for n in around["nodes"]} == {PLAN, "source:chat"} and around["neighbours"] == 1
    mine, whole = web(hub, "carol", "graph"), web(hub, "alice", "graph")
    assert "Code" not in {k["kind"] for k in mine["kinds"]} and "Code" in {k["kind"] for k in whole["kinds"]}
    assert mine["graph"]["nodes"] == sum(k["count"] for k in mine["kinds"]) == 2
    assert (whole["graph"]["nodes"], whole["graph"]["edges"]) == (hub.graph.report.nodes, hub.graph.report.edges)
    assert mine["graph"]["edges"] < whole["graph"]["edges"]
    shape = web(hub, "carol", "shape")["shape"]
    assert shape == [{"src_kind": "Document", "rel": "in_source", "dst_kind": "Source", "count": 1}]
    assert sum(r["count"] for r in web(hub, "alice", "shape")["shape"]) > sum(r["count"] for r in shape)
    grouped = web(hub, "carol", "neighbourhood", id=PLAN, group=5)
    assert [g["shown"] for g in grouped["groups"]] == [["source:chat"]]
    assert {n["id"]: n["degree"] for n in grouped["nodes"]}[PLAN] == 1
    status = rest(hub, "carol", "kg_status")
    graph = data(status)["graph"]
    assert (graph["nodes"], graph["edges"]) == (mine["graph"]["nodes"], mine["graph"]["edges"])
    assert graph["coverage"] == {"sources": [{"id": "chat", "items": 1}], "warnings": []}
    assert "top_audience" not in graph["stats"] and "size" not in graph["stats"]
    assert f"{'chat':<22} {1:>6} items you can read" in status["content"][0]["text"]
    full = data(rest(hub, "alice", "kg_status"))["graph"]
    assert full["nodes"] == hub.graph.report.nodes and full["coverage"]["sources"][0]["items"] == 4
    assert full["stats"]["top_audience"] == sorted([f"chat:{hub.one}", f"chat:{hub.two}", GB])


def test_a_member_who_joined_later_reads_what_they_clear_and_not_what_needs_a_grant_they_lack(hub):
    for read in (rest, mcp):
        assert found(read(hub, "bob", "kg_search", query="kiwi rollout")) == {M2, PLAN}
        assert found(read(hub, "dave", "kg_search", query="kiwi rollout")) == {M1, M2, PLAN}
        assert not seen(read(hub, "bob", "kg_node", id=M1)) and not seen(read(hub, "bob", "kg_node", id=M3))
        node = data(read(hub, "bob", "kg_node", id=M2))
        assert node["node"]["label"]["audience"] == [f"chat:{hub.one}"]
        assert mentions(data(read(hub, "bob", "kg_node", id=PLAN)), "in") == {M2}
    assert {n["id"] for n in web(hub, "bob", "nodes", q="kiwi rollout")["results"]} == {M2, PLAN}
    assert web(hub, "bob", "node", 404, id=M1) is not None
    assert web(hub, "bob", "node", id=M2)["node"]["id"] == M2
    assert {n["id"] for n in web(hub, "bob", "neighbourhood", id=PLAN)["nodes"]} == {PLAN, "source:chat", M2}


def test_what_is_derived_from_two_chats_shows_to_a_member_of_either_with_the_label_of_the_chat_they_read(hub):
    for read in (rest, mcp):
        assert data(read(hub, "alice", "kg_node", id=K7))["node"]["label"]["audience"] == [f"chat:{hub.one}"]
        assert data(read(hub, "bob", "kg_node", id=K7))["node"]["label"]["audience"] == [f"chat:{hub.one}"]
        assert seen(read(hub, "dave", "kg_node", id=K7)) and not seen(read(hub, "carol", "kg_node", id=K7))
        assert mentions(data(read(hub, "alice", "kg_node", id=M3)), "out") == {M2}
        assert mentions(data(read(hub, "bob", "kg_node", id=M2)), "in") == set()
        assert data(read(hub, "alice", "kg_path", **{"from": M3, "to": PLAN}))["found"]
    assert web(hub, "bob", "node", id=K7)["node"]["id"] == K7
    assert web(hub, "carol", "node", 404, id=K7) is not None
    assert {k["kind"]: k["count"] for k in web(hub, "alice", "graph")["kinds"]}["Code"] == 2


def test_a_member_taken_out_of_a_chat_loses_it_at_the_next_read_and_kg_more_stops(hub, monkeypatch):
    monkeypatch.setattr(serve, "CAP_CHARS", 120)
    cut = rest(hub, "dave", "kg_search", query="kiwi rollout")["structuredContent"]
    assert cut["truncated"] and set(cut["label"]["audience"]) == {f"chat:{hub.one}", GB}
    more = mcp(hub, "dave", "kg_more", handle=cut["handle"])
    assert seen(more) and more["structuredContent"]["remaining"] > 0, more
    monkeypatch.undo()
    built = data(rest(hub, "dave", "kg_search", query="kiwi rollout"))["build"]
    done(hub.client.delete(f"/v1/chats/{hub.one}/people/dave", headers=hub.alice), 204)
    after = data(rest(hub, "dave", "kg_search", query="kiwi rollout"))
    assert after["build"] == built and after["results"] == []
    assert not seen(mcp(hub, "dave", "kg_node", id=M2)) and web(hub, "dave", "node", 404, id=M1) is not None
    assert seen(rest(hub, "dave", "kg_node", id=M3))
    refused = mcp(hub, "dave", "kg_more", handle=cut["handle"])
    assert refused["isError"] and "may no longer read" in refused["content"][0]["text"]


def test_a_member_whose_grant_no_longer_clears_a_chat_loses_it_at_the_next_read(hub):
    dave = user_id(hub, "dave")
    assert on_hub(hub, lambda conn: person_audience(conn, dave)) == {
        f"chat:{hub.one}",
        f"chat:{hub.two}",
        f"grant:{A}:public",
        f"grant:{A}:internal",
        f"grant:{B}:public",
        GB,
    }
    assert seen(rest(hub, "dave", "kg_node", id=M3)) and seen(rest(hub, "dave", "kg_node", id=M1))
    done(hub.client.delete(f"/v1/admin/projects/{B}/grants/dave", headers=hub.admin), 204)
    assert on_hub(hub, lambda conn: person_audience(conn, dave)) == {
        f"chat:{hub.one}",
        f"grant:{A}:public",
        f"grant:{A}:internal",
    }
    for read in (rest, mcp):
        assert not seen(read(hub, "dave", "kg_node", id=M3)) and not seen(read(hub, "dave", "kg_node", id=M1))
        assert found(read(hub, "dave", "kg_search", query="kiwi rollout")) == {M2, PLAN}
    body = {"role": "reader", "max_level": "public"}
    done(hub.client.put(f"/v1/admin/projects/{B}/grants/dave", json=body, headers=hub.admin))
    assert on_hub(hub, lambda conn: person_audience(conn, dave)) == {
        f"chat:{hub.one}",
        f"grant:{A}:public",
        f"grant:{A}:internal",
        f"grant:{B}:public",
    }


def worker(hub, login: str, name: str) -> SimpleNamespace:
    host = {"hostname": f"{name}.local", "os": "darwin", "arch": "arm64", "agent_version": "0.4.0"}
    body = {"name": name, "projects": [A], "slots": 2, **host}
    made = done(hub.client.post("/v1/workers", json=body, headers=getattr(hub, login)), 201)
    found = SimpleNamespace(
        id=made["worker"]["id"],
        token=made["token"],
        headers={**live.bearer(made["token"]), "X-Evo-Worker-Protocol": "1"},
    )
    beat = {
        "runtimes": {"claude-code": {"available": True, "version": "2.1.289"}},
        "checkouts": {f"{A}/app": {"path": "/src/app", "branch": "main"}},
        "free_slots": 2,
    }
    done(hub.client.post("/v1/worker/heartbeat", json=beat, headers=found.headers))
    return found


def chat_run(hub, held_by: SimpleNamespace, owner: str, message_id: int) -> int:
    runs, profiles = tables.runs, tables.agent_profiles
    profile = select(profiles.c.id).join_from(profiles, tables.projects, tables.projects.c.id == profiles.c.project_id)
    profile = profile.where(tables.projects.c.name == A, profiles.c.is_default).scalar_subquery()
    project = select(tables.projects.c.id).where(tables.projects.c.name == A).scalar_subquery()
    now = func.now()
    row = {
        "project_id": project,
        "profile_id": profile,
        "profile_version": 1,
        "dispatched_by": user_id(hub, owner),
        "kind": "chat",
        "branch": "chat/1",
        "requested_runtime": "claude-code",
        "runtime": "claude-code",
        "mode": "headless",
        "approval": "auto",
        "timeout_s": 3600,
        "state": "running",
        "worker_id": held_by.id,
        "chat_id": hub.one,
        "chat_message_id": message_id,
        "hop": 1,
        "leased_at": now,
        "lease_expires_at": now + timedelta(minutes=5),
        "started_at": now,
    }
    return live.sql(hub.db, insert(runs).values(row).returning(runs.c.id))[0][0]


def agent(hub, held_by: SimpleNamespace, run_id: int, tool: str, **arguments) -> dict:
    headers = {**live.bearer(held_by.token), **MCP_HEADERS, "X-Evo-Run": str(run_id)}
    return done(hub.client.post("/mcp", json=call(7, tool, arguments, data=True), headers=headers))["result"]


def test_the_agent_of_a_chat_run_on_another_members_worker_reads_what_both_people_hold(hub):
    asked = done(hub.client.post(f"/v1/chats/{hub.one}/messages", json={"body": "kiwi?"}, headers=hub.bob), 201)
    studio = worker(hub, "alice", "studio")
    run_id = chat_run(hub, studio, "alice", asked["id"])
    assert found(mcp(hub, "alice", "kg_search", query="kiwi rollout")) == {M1, M2, PLAN}
    assert found(agent(hub, studio, run_id, "kg_search", query="kiwi rollout")) == {M2, PLAN}
    for hidden in (M1, M3):
        assert not seen(agent(hub, studio, run_id, "kg_node", id=hidden))
    assert seen(agent(hub, studio, run_id, "kg_node", id=K7))
    principal = Principal(
        user_id(hub, "alice"), "alice", False, 0, "worker", "", RunScope(run_id, A, "writer", "internal", "chat")
    )
    both = on_hub(hub, lambda conn: reader_audience(conn, principal))
    assert both == {f"chat:{hub.one}", f"grant:{A}:public", f"grant:{A}:internal"}
    step = Principal(principal.user_id, "alice", False, 0, "worker", "", RunScope(run_id, A, "writer", "internal"))
    alone = on_hub(hub, lambda conn: reader_audience(conn, step))
    assert alone == on_hub(hub, lambda conn: person_audience(conn, principal.user_id)) and GB in alone


def test_a_sinks_clearance_keeps_the_readers_audience_and_takes_a_push_with_one():
    rules = ProjectRules(A, LEVELS, ["any"], registration(A)["sinks"], {"level": "internal"})
    audience = frozenset({"chat:5", GB})
    assert rules.ceiling("internal", AGENT, audience).audience == audience
    assert rules.ceiling("internal", AGENT).audience == frozenset()
    assert rules.grant_label("internal", audience).audience == audience
    cleared = rules.clearance_label(rules.hub_sink)
    assert Label(1, 0, "U", frozenset({A}), audience).below(cleared)


def read_columns(hub, work) -> dict[str, set[str]]:
    from sqlalchemy import Column, Table, event
    from sqlalchemy.sql import visitors
    from sqlalchemy.sql.elements import TextClause
    from sqlalchemy.sql.selectable import Select

    seen: dict[str, set[str]] = {}

    def table_of(target):
        while target is not None and not isinstance(target, Table):
            target = getattr(target, "element", None)
        return target

    def executed(conn, clause, multiparams, params, execution_options):
        assert not isinstance(clause, TextClause), "a raw statement: its columns cannot be read off it"
        for element in visitors.iterate(clause):
            if isinstance(element, Table):
                seen.setdefault(element.name, set())
            elif isinstance(element, Column) or (
                hasattr(element, "table") and table_of(getattr(element, "table", None)) is not None
            ):
                table = table_of(element.table)
                if table is not None:
                    seen.setdefault(table.name, set()).add(element.name)
            if isinstance(element, Select):
                for raw in element._raw_columns:
                    if table_of(raw) is not None:
                        seen.setdefault(table_of(raw).name, set()).add("*")

    engine = hub.client.app.state.engine.sync_engine
    event.listen(engine, "before_execute", executed)
    try:
        on_hub(hub, work)
    finally:
        event.remove(engine, "before_execute", executed)
    return seen


def test_the_audience_kept_between_calls_is_dropped_by_a_write_of_anything_it_reads(hub):
    from evo_agents.hub import cache
    from evo_agents.hub.server.kg.service import held_reads  # noqa: F401  it watches what the audience reads

    asked = done(hub.client.post(f"/v1/chats/{hub.one}/messages", json={"body": "kiwi?"}, headers=hub.bob), 201)
    studio = worker(hub, "alice", "studio")
    run_id = chat_run(hub, studio, "alice", asked["id"])
    principal = Principal(
        user_id(hub, "alice"), "alice", False, 0, "worker", "", RunScope(run_id, A, "writer", "internal", "chat")
    )
    read = read_columns(hub, lambda conn: reader_audience(conn, principal))
    assert read
    for table, columns in read.items():
        rule = cache._WATCHED.get(table, {}).get(held_reads.AREA_AUDIENCE)
        assert rule is not None, f"{table} is read and not watched"
        assert rule.columns is None or columns <= rule.columns, (table, columns - rule.columns)
