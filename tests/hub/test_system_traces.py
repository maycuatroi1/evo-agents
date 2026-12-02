"""The traces of an agent system (``evo_agents.hub.server.systems``), as criterion a5
of plan multi-agent-systems names it: a person's message to the entry agent opens a trace in any chat, a direct chat
included; the runs it wakes join it through mentions and asks; each turn and each ask or mention is a span named as
OpenTelemetry GenAI names them; an edge the spec lacks is off_design, and an agent the spec lacks an external node; a
trace follows its chat's audience and withholds the content of another project's spans; metrics per node and edge;
a live stream on the process's LISTEN. Invariant a2: a mention off the edges still runs.
"""

from __future__ import annotations

import json
from functools import partial

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import func, insert, select, update

from evo_agents.hub.server.systems.routes import traces as system_trace_views
from evo_agents.hub.server.systems.service import traces as system_traces
from evo_agents.hub.system import spec as system_spec
from evo_agents.hub.tables import core as tables
from tests.hub import test_credentials_api as credentials_api
from tests.hub.live import sql
from tests.hub.test_chat_runs import (  # noqa: F401
    OTHER,
    PROJECT,
    app_key,
    chat_worker,
    claim,
    client,
    created,
    default_node,
    ended,
    hub,
    in_chats,
    moved,
    reply,
    sent,
    started,
)
from tests.hub.test_plan_runs import race
from tests.hub.test_runs import audit_rows

SLUG = "review"
SPEC = {
    "schema": system_spec.SCHEMA,
    "name": "Review desk",
    "purpose": "Review and fix the changes of the project.",
    "nodes": [
        {"id": "in", "kind": "entry"},
        {"id": "review", "kind": "agent", "profile": "reviewer"},
        {"id": "fix", "kind": "agent", "profile": "fixer"},
    ],
    "edges": [
        {"from": "in", "to": "review", "kind": "interacts", "description": "every change to review"},
        {"from": "review", "to": "fix", "kind": "interacts", "description": "the fixes a review asks for"},
    ],
}


def put_system(client, headers, spec: dict = SPEC, slug: str = SLUG) -> dict:
    response = client.put(f"/v1/projects/{PROJECT}/systems/{slug}", json={"spec": spec}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def traces_path(slug: str = SLUG) -> str:
    return f"/v1/projects/{PROJECT}/systems/{slug}/traces"


def spans_of(db, trace_id: int | None = None) -> list[dict]:
    s = tables.system_spans
    query = select(s).order_by(s.c.id)
    if trace_id is not None:
        query = query.where(s.c.trace_id == trace_id)
    return [dict(zip(s.c.keys(), row, strict=True)) for row in sql(db, query)]


def invoked(db, run_id: int) -> dict:
    (found,) = [span for span in spans_of(db) if span["run_id"] == run_id and span["name"] == "invoke_agent"]
    return found


def mentioned(client, worker: dict, run_id: int, handle: str, body: str) -> dict:
    handed = in_chats(client, worker, run_id, "chat/mentions", {"handle": handle, "body": body})
    assert handed.status_code == 201, handed.text
    return handed.json()


def test_a_persons_message_to_the_entry_agent_opens_a_trace_its_runs_join_and_off_edges_still_run(client, hub, hub_db):
    put_system(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", slots=3)
    fixer = chat_worker(client, hub["owner"], "fixer-node", pool="fixer")
    chat = created(client, hub["owner"], people=[OTHER], agents=["reviewer", "fixer"])
    mention, spec = started(client, hub, studio, chat)
    parent = spec["id"]
    assert "# Your agent system: Review desk (review)" in spec["prompt"]
    assert "Agents you hand work to (with `evo-agents worker agent ask`):\n- @fixer: the fixes" in spec["prompt"]
    t = tables.system_traces
    ((trace_id, slug, chat_id, message_id),) = sql(hub_db, select(t.c.id, t.c.system_slug, t.c.chat_id, t.c.message_id))
    assert (slug, chat_id, message_id) == (SLUG, chat["id"], mention["id"])
    first = invoked(hub_db, parent)
    assert (first["node"], first["from_node"], first["parent_id"], first["off_design"]) == ("review", "in", None, False)
    assert first["attributes"]["gen_ai.operation.name"] == "invoke_agent"
    assert first["attributes"]["gen_ai.agent.name"] == "reviewer"
    assert first["attributes"]["gen_ai.conversation.id"] == str(chat["id"])

    # on the edge review -> fix
    handed = mentioned(client, studio, parent, "fixer", "fix the retry loop")
    child = handed["run_id"]
    assert child is not None
    second = invoked(hub_db, child)
    assert (second["node"], second["from_node"], second["parent_id"], second["off_design"]) == (
        "fix",
        "review",
        first["id"],
        False,
    )
    tool = [s for s in spans_of(hub_db) if s["tool"] == "chat_mention"]
    assert [(s["to_node"], s["off_design"], s["attributes"]["evo.child_run_id"]) for s in tool] == [
        ("fix", False, child)
    ]
    moved(client, studio, parent, "verifying", "done")
    assert invoked(hub_db, parent)["status"] == "ok" and invoked(hub_db, parent)["ended_at"] is not None

    # off the edges (fix -> review): it runs, recorded off design with no reason (a2)
    assert claim(client, fixer)["id"] == child
    moved(client, fixer, child, "running", session_id="sess-fix")
    back = mentioned(client, fixer, child, "reviewer", "review the fix again")
    assert back["refusal"] is None and back["run_id"] is not None
    third = invoked(hub_db, back["run_id"])
    assert (third["node"], third["from_node"], third["off_design"], third["reason"]) == ("review", "fix", True, None)
    assert third["trace_id"] == trace_id

    # the API: the trace, its spans and metrics
    listed = client.get(traces_path(), headers=hub["owner"])
    assert listed.status_code == 200, listed.text
    (summary,) = listed.json()
    assert (summary["id"], summary["runs"], summary["off_design"], summary["opened_by"]) == (trace_id, 3, 2, "owner")
    shown = client.get(f"{traces_path()}/{trace_id}", headers=hub["owner"]).json()
    assert [s["name"] for s in shown["spans"]].count("invoke_agent") == 3
    assert {s["tool"] for s in shown["spans"] if s["name"] == "execute_tool"} == {"chat_mention"}
    # the state of each span's run now, for Observe's working and waiting nodes; none for a tool span
    states = {s["run_id"]: s["run_state"] for s in shown["spans"] if s["name"] == "invoke_agent"}
    assert states == {parent: "done", child: "running", back["run_id"]: "queued"}
    assert {s["run_state"] for s in shown["spans"] if s["name"] == "execute_tool"} == {None}
    edges = {(e["from_node"], e["to_node"]): e for e in shown["metrics"]["edges"]}
    assert edges[("in", "review")]["count"] == 1 and edges[("review", "fix")]["off_design"] == 0
    assert edges[("fix", "review")]["off_design"] == 1
    nodes = {n["node"]: n for n in shown["metrics"]["nodes"]}
    assert nodes["review"]["count"] == 2 and nodes["fix"]["count"] == 1
    metrics = client.get(f"/v1/projects/{PROJECT}/systems/{SLUG}/metrics", headers=hub["owner"]).json()
    assert metrics == shown["metrics"]


def test_a_direct_chat_opens_a_trace_that_follows_its_audience(client, hub, hub_db):
    put_system(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", slots=2)
    opened = client.put("/v1/chats/direct/reviewer", headers=hub["owner"])
    assert opened.status_code in (200, 201), opened.text
    direct = opened.json()
    sent(client, hub["owner"], direct["id"], "please review the wait helper")
    run = claim(client, studio)
    assert run is not None and run["kind"] == "chat"
    t = tables.system_traces
    assert sql(hub_db, select(t.c.chat_id)) == [(direct["id"],)]
    # owner reads it; someone-else, a writer of the project outside the chat, does not; a stranger is refused
    assert len(client.get(traces_path(), headers=hub["owner"]).json()) == 1
    assert client.get(traces_path(), headers=hub["other"]).json() == []
    (trace_id,) = sql(hub_db, select(t.c.id))[0]
    assert client.get(f"{traces_path()}/{trace_id}", headers=hub["other"]).status_code == 404
    assert client.get(traces_path(), headers=hub["stranger"]).status_code in (403, 404)


def test_an_external_agent_is_an_off_design_node_and_its_content_is_withheld_without_a_grant(client, hub, hub_db):
    from tests.hub.test_agent_delegation import KB, KB_AGENT, kb_node, kb_project

    kb_project(client, hub, hub_db, role=None)  # someone-else holds no grant on lumen-kb
    put_system(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", slots=2)
    kb_node(client, hub["owner"], hub_db)
    chat = created(client, hub["owner"], people=[OTHER])
    _, spec = started(client, hub, studio, chat)
    body = {"handle": KB_AGENT, "body": "Where is the export key read?", "reason": "the docs of lumen-kb hold it"}
    asked = in_chats(client, studio, spec["id"], "agent/asks", body)
    assert asked.status_code == 201, asked.text
    child = asked.json()["run_id"]
    assert child is not None
    span = invoked(hub_db, child)
    assert (span["node"], span["from_node"], span["off_design"], span["reason"]) == (
        f"@{KB_AGENT}",
        "review",
        True,
        "the docs of lumen-kb hold it",
    )
    (trace_id,) = sql(hub_db, select(tables.system_traces.c.id))[0]
    owner = client.get(f"{traces_path()}/{trace_id}", headers=hub["owner"]).json()
    other = client.get(f"{traces_path()}/{trace_id}", headers=hub["other"]).json()
    (seen,) = [s for s in owner["spans"] if s["run_id"] == child and s["name"] == "invoke_agent"]
    (hidden,) = [s for s in other["spans"] if s["run_id"] == child and s["name"] == "invoke_agent"]
    assert (seen["project"], seen["content_withheld"], seen["reason"]) == (KB, False, "the docs of lumen-kb hold it")
    assert seen["message_id"] is not None
    assert (hidden["content_withheld"], hidden["reason"], hidden["message_id"]) == (True, None, None)
    assert hidden["node"] == f"@{KB_AGENT}" and hidden["off_design"] is True
    assert all(key.startswith("gen_ai.") for key in hidden["attributes"])


def test_the_kg_tools_of_a_system_agent_default_to_the_graphs_it_uses(client, hub, hub_db):
    graph = client.post(f"/v1/kg/{PROJECT}/graphs", json={"name": "docs"}, headers=hub["owner"])
    assert graph.status_code == 201, graph.text
    spec = {
        **SPEC,
        "nodes": [*SPEC["nodes"], {"id": "docs", "kind": "kg", "graph": "docs"}],
        "edges": [*SPEC["edges"], {"from": "review", "to": "docs", "kind": "uses_kg", "description": "the docs"}],
    }
    put_system(client, hub["owner"], spec)
    studio = chat_worker(client, hub["owner"], "studio", slots=2)
    chat = created(client, hub["owner"], agents=["reviewer", "fixer"])
    _, run = started(client, hub, studio, chat)
    assert "Knowledge graphs you use" in run["prompt"] and "- docs: the docs" in run["prompt"]
    engine = client.app.state.engine
    (project_id,) = sql(hub_db, select(tables.projects.c.id).where(tables.projects.c.name == PROJECT))[0]

    async def default():
        async with engine.begin() as conn:
            found = await system_traces.default_graph(conn, run["id"], project_id)
            await system_traces.record_kg(conn, run["id"], "kg_search", found[0] if found else None)
            return found

    assert client.portal.call(partial(default)) == ("docs", frozenset())
    (span,) = [s for s in spans_of(hub_db) if s["tool"] == "kg_search"]
    assert span["attributes"]["gen_ai.data_source.id"] == "docs"
    assert span["attributes"]["gen_ai.operation.name"] == "execute_tool"


def test_an_agent_in_no_system_runs_with_no_trace_and_no_system_section(client, hub, hub_db):
    studio = chat_worker(client, hub["owner"], "studio")
    chat = created(client, hub["owner"])
    _, spec = started(client, hub, studio, chat)
    assert "# Your agent system" not in spec["prompt"] and "# Your brief" not in spec["prompt"]
    assert sql(hub_db, select(tables.system_traces.c.id)) == []
    assert spans_of(hub_db) == []


# The live stream


def test_the_trace_stream_wakes_on_a_span_written(hub_db, tmp_path, github, monkeypatch):
    import httpx

    from evo_agents.hub.server.app import create_app
    from tests.hub import live
    from tests.hub.test_chats import ADMIN_GRANT, OPEN_SINKS
    from tests.hub.test_plans import registration
    from tests.hub.test_run_stream import members, serving, wait_for
    from tests.hub.test_runs import OWNER

    monkeypatch.setattr(system_trace_views, "STREAM_POLL_SECONDS", 60.0)  # only the notification wakes it in time
    app = create_app(live.hub_config(hub_db, tmp_path, github))
    with serving(app) as url, httpx.Client(base_url=url, timeout=10) as http:
        headers = members(http, github)
        assert http.put(f"/v1/projects/{PROJECT}", json=registration(OPEN_SINKS), headers=headers["admin"]).is_success
        grant = http.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=ADMIN_GRANT, headers=headers["admin"])
        assert grant.is_success
        for handle in ("reviewer", "fixer"):
            made = http.post(
                f"/v1/projects/{PROJECT}/agents",
                json={"handle": handle, "name": handle.title()},
                headers=headers["owner"],
            )
            assert made.status_code == 201, made.text
        assert http.put(f"{traces_path().rsplit('/', 1)[0]}", json={"spec": SPEC}, headers=headers["owner"]).is_success
        s, t = tables.agent_systems, tables.system_traces
        ((system_id, project_id, revision),) = sql(hub_db, select(s.c.id, s.c.project_id, s.c.revision))
        with http.stream("GET", f"{traces_path()}/stream", headers=headers["owner"]) as response:
            assert response.status_code == 200
            lines = response.iter_lines()
            wait_for(lambda: app.state.trace_streams.open_streams() == 1, what="the stream to subscribe")
            values = {
                "project_id": project_id,
                "system_id": system_id,
                "system_slug": SLUG,
                "system_revision": revision,
            }
            (trace_id,) = sql(hub_db, insert(t).values(**values).returning(t.c.id))[0]
            sql(hub_db, select(func.pg_notify(system_traces.CHANNEL, str(system_id))))
            event: dict = {}
            for line in lines:
                if line.startswith(":"):
                    continue
                if line == "" and event:
                    break
                field, _, value = line.partition(":")
                if field:
                    event[field] = value.removeprefix(" ")
            assert event["event"] == "trace"
            assert json.loads(event["data"])["id"] == trace_id


# A plan run in a system (plan run-plan-in-system): a1 the dispatch, a2 its trace holds the plan


def push_plan(client, headers, body: dict | None = None, **extra) -> dict:
    body = body or credentials_api.plan_body()
    pushed = client.put(f"/v1/projects/{PROJECT}/plans/{body['id']}", json={"body": body, **extra}, headers=headers)
    assert pushed.status_code == 200, pushed.text
    return pushed.json()


def system_dispatch(client, headers, system: str = SLUG, plan_id: str = credentials_api.PLAN):
    path = f"/v1/projects/{PROJECT}/plans/{plan_id}/system-dispatch"
    return client.post(path, json={"system": system}, headers=headers)


def listed_trace(client, headers) -> dict | None:
    """The trace GET .../plans shows for the plan."""
    listed = client.get(f"/v1/projects/{PROJECT}/plans", headers=headers)
    assert listed.status_code == 200, listed.text
    (plan,) = [plan for plan in listed.json() if plan["plan_id"] == credentials_api.PLAN]
    return plan["trace"]


def plan_traces(db) -> list[tuple]:
    t = tables.system_traces
    return sql(db, select(t.c.id, t.c.system_slug, t.c.plan_id, t.c.plan_revision).order_by(t.c.id))


def test_a_system_dispatch_writes_the_callers_message_to_the_entry_agent_and_its_trace_runs_the_plan(
    client, hub, hub_db
):
    system = put_system(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", slots=2)
    pushed = push_plan(client, hub["owner"])
    response = system_dispatch(client, hub["owner"])
    assert response.status_code == 201, response.text
    found = response.json()
    assert (found["system"], found["plan_id"], found["plan_revision"]) == (SLUG, credentials_api.PLAN, 1)
    assert found["system_revision"] == system["revision"]
    assert plan_traces(hub_db) == [(found["trace_id"], SLUG, credentials_api.PLAN, pushed["revision"])]
    assert invoked(hub_db, found["run_id"])["trace_id"] == found["trace_id"]

    m = tables.chat_messages
    ((author, text),) = sql(hub_db, select(m.c.author_user_id, m.c.body).where(m.c.id == found["message_id"]))
    assert author is not None
    assert f"Run plan {credentials_api.PLAN}, revision 1, in system {SLUG}: " in text
    assert text.splitlines()[0].endswith(f"/p/{PROJECT}/plans/{credentials_api.PLAN}")
    assert "- step 1: Push evo-agents" in text and "plan_show" in text and "plan_step" in text
    assert "mark it in_progress with plan_step" in text and "goes back to pending" in text
    mentions = tables.chat_mentions
    query = select(mentions.c.name, mentions.c.run_id).where(mentions.c.message_id == found["message_id"])
    assert sql(hub_db, query) == [("reviewer", found["run_id"])]  # the entry agent alone, as its direct chat's agent

    run = claim(client, studio)
    assert (run["id"], run["kind"]) == (found["run_id"], "chat")
    assert audit_rows(hub_db, "run") == [
        (
            "run.dispatch_system",
            f"{PROJECT}/{credentials_api.PLAN} run:{found['run_id']} system:{SLUG} trace:{found['trace_id']}",
            credentials_api.OWNER,
            PROJECT,
        )
    ]


def test_a_system_dispatch_is_refused_for_a_reader_an_unknown_system_no_entry_and_no_pending_step(client, hub, hub_db):
    put_system(client, hub["owner"])
    chat_worker(client, hub["owner"], "studio")
    push_plan(client, hub["owner"])
    reader = {"role": "reader", "max_level": "internal"}
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/stranger", json=reader, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    refused = system_dispatch(client, hub["stranger"])
    assert refused.status_code == 403 and "writer role" in refused.text, refused.text
    assert system_dispatch(client, hub["owner"], system="nowhere").status_code == 422
    assert system_dispatch(client, hub["owner"], plan_id="no-such-plan").status_code == 404

    s = tables.agent_systems
    ((entry,),) = sql(hub_db, select(s.c.entry_profile_id))
    sql(hub_db, update(s).values(entry_profile_id=None))
    refused = system_dispatch(client, hub["owner"])
    assert refused.status_code == 409 and "no entry agent" in refused.text, refused.text
    sql(hub_db, update(s).values(entry_profile_id=entry))

    done = credentials_api.plan_body()
    done["steps"] = [{**step, "status": "done", "evidence": "ok"} for step in done["steps"]]
    push_plan(client, hub["owner"], done, if_revision=1)
    refused = system_dispatch(client, hub["owner"])
    assert refused.status_code == 409 and "no pending step" in refused.text, refused.text
    assert plan_traces(hub_db) == [] and sql(hub_db, select(func.count()).select_from(tables.chat_messages)) == [(0,)]


def test_a_plan_trace_holds_the_plan_runs_and_step_runs_until_its_runs_end(client, hub, hub_db):
    put_system(client, hub["owner"])
    studio = chat_worker(client, hub["owner"], "studio", slots=2)
    default_node(client, hub, hub_db, chat_worker(client, hub["owner"], "step-node", slots=2, pool=None))
    push_plan(client, hub["owner"])
    found = system_dispatch(client, hub["owner"]).json()
    named = f"system {SLUG} in trace #{found['trace_id']}"
    plan = f"/v1/projects/{PROJECT}/plan-runs"
    for path, body in ((plan, {}), (f"/v1/projects/{PROJECT}/runs", {"steps": [1]})):
        refused = client.post(path, json={"plan_id": credentials_api.PLAN, **body}, headers=hub["other"])
        assert refused.status_code == 409 and named in refused.text, refused.text
    again = system_dispatch(client, hub["other"])
    assert again.status_code == 409 and named in again.text, again.text
    ready = client.get(f"/v1/projects/{PROJECT}/plans/{credentials_api.PLAN}/ready-steps", headers=hub["owner"]).json()
    trace = {"id": found["trace_id"], "system": SLUG, "run_id": found["run_id"], "state": "queued"}
    assert ready["trace"] == trace
    assert all(named in step["reason"] for step in ready["steps"])
    assert listed_trace(client, hub["owner"]) == trace  # the plans list shows it too: its chat runs name no plan

    assert claim(client, studio)["id"] == found["run_id"]
    moved(client, studio, found["run_id"], "running", session_id="sess-1")
    ended(client, studio, found["run_id"])
    ready = client.get(f"/v1/projects/{PROJECT}/plans/{credentials_api.PLAN}/ready-steps", headers=hub["owner"]).json()
    assert ready["trace"] is None and all(step["ready"] for step in ready["steps"])
    assert listed_trace(client, hub["owner"]) is None
    run = client.post(plan, json={"plan_id": credentials_api.PLAN}, headers=hub["owner"])
    assert run.status_code == 201, run.text
    held = system_dispatch(client, hub["owner"])  # and a plan run holds the plan from a system
    assert held.status_code == 409 and f"plan run #{run.json()['id']}" in held.text, held.text


def test_a_plan_trace_is_one_when_two_system_dispatches_race(client, hub, hub_db):
    put_system(client, hub["owner"])
    chat_worker(client, hub["owner"], "studio", slots=2)
    push_plan(client, hub["owner"])
    answers = race(
        client,
        hub_db,
        partial(system_dispatch, client, hub["owner"]),
        partial(system_dispatch, client, hub["other"]),
        plan_id=credentials_api.PLAN,
    )
    assert sorted(answer.status_code for answer in answers) == [201, 409], [answer.text for answer in answers]
    assert len(plan_traces(hub_db)) == 1
