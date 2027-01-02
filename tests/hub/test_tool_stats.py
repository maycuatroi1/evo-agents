from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, insert, select

from evo_agents.hub import jobs
from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as tables
from evo_agents.hub.worker import queue
from tests.hub.live import bearer, sql
from tests.hub.test_plans import registration
from tests.hub.test_runs import (
    PLAN,
    PROJECT,
    add_worker,
    claim,
    dispatched,
    expire,
    members,
    moved,
    recover,
    set_run,
    state_of,
)

MCP_HEADERS = {"Accept": "application/json", "Content-Type": "application/json", "MCP-Protocol-Version": "2025-11-25"}
BASH = {"gen_ai.tool.name": "Bash", "calls": 2, "errors": 1, "duration_ms": 2000}
READ = {"gen_ai.tool.name": "Read", "calls": 1, "errors": 1, "duration_ms": 200}
EDIT = {"gen_ai.tool.name": "Edit", "calls": 1, "errors": 0, "duration_ms": 0}


@pytest.fixture
def hub(hub_db, tmp_path, github):
    config = live.hub_config(hub_db, tmp_path, github, public_url="https://hub.test")
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        headers = members(client, github)
        headers["public"] = bearer(live.sign_in(client, github, "public-reader", 690)["token"])
        grant = {"role": "reader", "max_level": "public"}
        response = client.put(
            f"/v1/admin/projects/{PROJECT}/grants/public-reader", json=grant, headers=headers["admin"]
        )
        assert response.status_code == 200, response.text
        worker = add_worker(client, headers["owner"], "mac-mini", slots=2)
        yield SimpleNamespace(client=client, headers=headers, worker=worker, db=hub_db)


def started_run(hub, step: int = 2) -> int:
    run_id = dispatched(hub.client, hub.headers["owner"], [step])[0]["id"]
    assert claim(hub.client, hub.worker)["id"] == run_id
    moved(hub.client, hub.worker, run_id, "running")
    return run_id


def tool_events(start: datetime, first_seq: int = 1) -> list[dict]:
    timeline = [
        (0, "tool_call", {"toolCallId": "c1", "title": "Bash", "kind": "execute", "status": "pending"}),
        (1.5, "tool_call_update", {"toolCallId": "c1", "status": "completed"}),
        (1.6, "agent_message_chunk", {"content": {"type": "text", "text": "Reading the queue."}}),
        (2, "tool_call", {"toolCallId": "c2", "title": "Read", "kind": "read", "status": "pending"}),
        (2.2, "tool_call_update", {"toolCallId": "c2", "status": "failed"}),
        (3, "tool_call", {"toolCallId": "c3", "title": "Bash", "kind": "execute", "status": "pending"}),
        (3.5, "tool_call_update", {"toolCallId": "c3", "status": "failed"}),
        (4, "tool_call", {"toolCallId": "c4", "title": "Edit", "kind": "edit", "status": "pending"}),
    ]
    return [
        {"seq": seq, "at": (start + timedelta(seconds=offset)).isoformat(), "kind": kind, "body": body}
        for seq, (offset, kind, body) in enumerate(timeline, start=first_seq)
    ]


def send(hub, run_id: int, events: list[dict]) -> None:
    response = hub.client.post(
        f"/v1/worker/runs/{run_id}/events", json={"events": events}, headers=hub.worker["headers"]
    )
    assert response.status_code == 200, response.text
    assert response.json()["stored"] == len(events)


def of_run(hub, run_id: int, who: str = "reader", **headers):
    path = f"/v1/projects/{PROJECT}/runs/{run_id}/tool-stats"
    return hub.client.get(path, headers={**hub.headers[who], **headers})


def per_run(hub, run_id: int, who: str = "reader") -> dict:
    response = of_run(hub, run_id, who)
    assert response.status_code == 200, response.text
    return response.json()


def of_project(hub, who: str = "reader", headers=None, **params) -> dict:
    response = hub.client.get(
        f"/v1/projects/{PROJECT}/tool-stats", params=params, headers={**hub.headers[who], **(headers or {})}
    )
    assert response.status_code == 200, response.text
    return response.json()


def prune(hub) -> dict:
    state = hub.client.app.state
    found = SimpleNamespace(
        engine=state.engine, config=state.config, sealer=state.sealer, github_app=state.github_app, blobs=state.blobs
    )
    context = SimpleNamespace(additional_context={"hub": found})
    return hub.client.portal.call(queue.tasks[jobs.PRUNE_RUN_EVENTS].func, context)


def events_left(hub, run_id: int) -> int:
    e = tables.run_events
    return sql(hub.db, select(func.count()).select_from(e).where(e.c.run_id == run_id))[0][0]


def test_tool_stats_are_written_when_a_run_ends_and_outlive_its_events(hub):
    run_id = started_run(hub)
    start = datetime.now(UTC) - timedelta(hours=1)
    send(hub, run_id, tool_events(start))
    assert per_run(hub, run_id)["tools"] == [], "nothing until the run ends"
    moved(hub.client, hub.worker, run_id, "failed", error="the tests fail")
    shown = per_run(hub, run_id)
    assert (shown["run_id"], shown["runtime"], shown["state"]) == (run_id, "claude-code", "failed")
    assert shown["tools"] == [BASH, EDIT, READ]

    late = {"toolCallId": "c4", "status": "completed"}
    finished = {"seq": 9, "at": (start + timedelta(seconds=4.75)).isoformat(), "kind": "tool_call_update", "body": late}
    send(hub, run_id, [finished])
    assert per_run(hub, run_id)["tools"] == [BASH, {**EDIT, "duration_ms": 750}, READ]

    summed = of_project(hub)
    assert (summed["project"], summed["days"], summed["runs"]) == (PROJECT, 7, 1)
    assert summed["tools"][0] == {**BASH, "runtime": "claude-code", "runs": 1}
    assert [tool["gen_ai.tool.name"] for tool in summed["tools"]] == ["Bash", "Edit", "Read"]
    assert of_project(hub, runtime="codex")["tools"] == []
    assert of_project(hub, plan_id="another-plan") == {**summed, "runs": 0, "tools": []}

    set_run(hub.db, run_id, finished_at=func.now() - timedelta(days=31))
    assert prune(hub)["deleted"] == 13
    assert events_left(hub, run_id) == 0
    assert per_run(hub, run_id)["tools"] == [BASH, {**EDIT, "duration_ms": 750}, READ], "kept after the pruning"
    assert of_project(hub, days=32)["tools"][0]["calls"] == 2
    assert of_project(hub)["runs"] == 0


def test_a_run_that_ended_before_0013_gets_its_tool_stats_before_its_events_are_pruned(hub):
    run_id = started_run(hub)
    send(hub, run_id, tool_events(datetime.now(UTC) - timedelta(hours=1)))
    moved(hub.client, hub.worker, run_id, "cancelled")
    s = tables.run_tool_stats
    sql(hub.db, delete(s).where(s.c.run_id == run_id))
    set_run(hub.db, run_id, finished_at=func.now() - timedelta(days=31))
    prune(hub)
    assert events_left(hub, run_id) == 0
    assert per_run(hub, run_id)["tools"] == [BASH, EDIT, READ]


def test_a_run_the_reaper_ends_gets_its_tool_stats_too(hub):
    run_id = started_run(hub)
    send(hub, run_id, tool_events(datetime.now(UTC) - timedelta(minutes=5)))
    expire(hub.db, run_id)
    recover(hub.client)
    assert state_of(hub.db, run_id) == "lost"
    assert per_run(hub, run_id)["tools"] == [BASH, EDIT, READ]


def test_reading_tool_stats_follows_the_label_of_the_run_s_plan(hub):
    run_id = started_run(hub)
    send(hub, run_id, tool_events(datetime.now(UTC) - timedelta(hours=1)))
    moved(hub.client, hub.worker, run_id, "failed", error="the tests fail")
    assert per_run(hub, run_id, "owner")["tools"] == [BASH, EDIT, READ]
    assert of_run(hub, run_id, "public").status_code == 404
    assert of_project(hub, "public") == {**of_project(hub), "runs": 0, "tools": []}
    assert of_run(hub, run_id, "reader", **{"X-Evo-Sink": "undeclared@sink"}).status_code == 404
    assert of_run(hub, run_id, "stranger").status_code == 404
    assert of_run(hub, run_id, "admin").status_code == 403
    assert of_run(hub, run_id + 100).status_code == 404


def ended_run(hub, **values) -> int:
    run_id = started_run(hub)
    send(hub, run_id, tool_events(datetime.now(UTC) - timedelta(hours=1)))
    moved(hub.client, hub.worker, run_id, "failed", error="the tests fail")
    if values:
        set_run(hub.db, run_id, **values)
    return run_id


UNPLANNED = {
    "kind": "author",
    "request": "Write a plan.",
    "plan_id": None,
    "plan_revision": None,
    "step_key": None,
    "repo": None,
    "branch": None,
    "repos": [{"repo": "evo-agents", "branch": None}],
}


def test_project_tool_stats_count_the_runs_of_no_plan_the_caller_may_read(hub):
    ended_run(hub)
    ended_run(hub, **UNPLANNED)
    other = hub.client.put("/v1/projects/northwind", json=registration(), headers=hub.headers["admin"])
    assert other.status_code == 200, other.text
    northwind = sql(hub.db, select(tables.projects.c.id).where(tables.projects.c.name == "northwind"))[0][0]
    ended_run(hub, **UNPLANNED, project_id=northwind)
    ended_run(hub, **UNPLANNED, finished_at=func.now() - timedelta(days=8))
    running = started_run(hub)
    set_run(hub.db, running, **UNPLANNED)
    sql(
        hub.db, insert(tables.run_tool_stats).values(run_id=running, tool_name="Bash", calls=5, errors=5, duration_ms=1)
    )

    summed = of_project(hub)
    assert summed["runs"] == 2
    assert summed["tools"][0] == {
        **BASH,
        "calls": 4,
        "errors": 2,
        "duration_ms": 4000,
        "runtime": "claude-code",
        "runs": 2,
    }
    assert of_project(hub, plan_id=PLAN)["runs"] == 1
    assert of_project(hub, plan_id=PLAN)["tools"][0]["runs"] == 1
    assert of_project(hub, runtime="codex") == {**summed, "runs": 0, "tools": []}
    assert of_project(hub, days=9)["runs"] == 3

    assert of_project(hub, "public") == {**summed, "runs": 0, "tools": []}
    hidden = of_project(hub, headers={"X-Evo-Sink": "undeclared@sink"})
    assert hidden == {**summed, "runs": 0, "tools": []}

    days = call(hub, "reader", {"days": 3})
    assert "2 runs of project evo-agents ended" in days["content"][0]["text"]


def call(hub, who: str, arguments: dict) -> dict:
    message = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "run_tool_stats", "arguments": arguments},
    }
    headers = {**hub.headers[who], **MCP_HEADERS, "X-Evo-Project": PROJECT}
    response = hub.client.post("/mcp", json=message, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_the_mcp_tool_run_tool_stats_answers_for_a_run_and_for_the_last_days(hub):
    run_id = started_run(hub)
    send(hub, run_id, tool_events(datetime.now(UTC) - timedelta(hours=1)))
    moved(hub.client, hub.worker, run_id, "failed", error="the tests fail")

    one = call(hub, "reader", {"run_id": run_id})
    assert not one.get("isError"), one
    text = one["content"][0]["text"]
    assert f"run #{run_id} (claude-code, failed):" in text
    assert "Bash: 2 calls, 1 failed, 2.0 s" in text and "Read: 1 calls, 1 failed, 0.2 s" in text

    days = call(hub, "reader", {"days": 3, "runtime": "claude-code"})
    assert not days.get("isError"), days
    assert "1 runs of project evo-agents ended" in days["content"][0]["text"]
    assert "Bash: 2 calls, 1 failed, 2.0 s, claude-code, in 1 runs" in days["content"][0]["text"]

    both = call(hub, "reader", {"run_id": run_id, "days": 3})
    assert both["isError"] is True and "leave them out with run_id" in both["content"][0]["text"]
    hidden = call(hub, "public", {"run_id": run_id})
    assert hidden["isError"] is True and f"has no run {run_id}" in hidden["content"][0]["text"]


def skill_events(start: datetime, first_seq: int = 1) -> list[dict]:
    timeline = []
    for n, skill, status in (
        (1, "execute-plan", "completed"),
        (2, "no-such-skill", "failed"),
        (3, "execute-plan", "completed"),
    ):
        body = {
            "toolCallId": f"s{n}",
            "title": "Skill",
            "kind": "other",
            "status": "pending",
            "rawInput": {"skill": skill},
        }
        timeline += [(n, "tool_call", body), (n + 0.5, "tool_call_update", {"toolCallId": f"s{n}", "status": status})]
    return [
        {"seq": seq, "at": (start + timedelta(seconds=offset)).isoformat(), "kind": kind, "body": body}
        for seq, (offset, kind, body) in enumerate(timeline, start=first_seq)
    ]


def test_tool_stats_record_the_skills_the_skill_tool_of_a_run_loaded_and_keep_them_after_pruning(hub):
    run_id = started_run(hub)
    start = datetime.now(UTC) - timedelta(hours=1)
    send(hub, run_id, tool_events(start) + skill_events(start, first_seq=9))
    moved(hub.client, hub.worker, run_id, "failed", error="the tests fail")
    loaded = [{"skill": "execute-plan", "calls": 2, "errors": 0}, {"skill": "no-such-skill", "calls": 1, "errors": 1}]
    shown = per_run(hub, run_id)
    assert shown["skills"] == loaded
    assert {"gen_ai.tool.name": "Skill", "calls": 3, "errors": 1, "duration_ms": 1500} in shown["tools"]
    assert of_project(hub)["skills"] == [{**item, "runs": 1} for item in loaded]
    s = tables.run_tool_stats
    stored = sql(hub.db, select(s.c.tool_name, s.c.skills).where(s.c.run_id == run_id).order_by(s.c.tool_name))
    assert stored == [("Bash", None), ("Edit", None), ("Read", None), ("Skill", loaded)], "SQL NULL on the others"

    text = call(hub, "reader", {"run_id": run_id})["content"][0]["text"]
    assert "skill execute-plan: 2 loads, 0 failed" in text and "skill no-such-skill: 1 loads, 1 failed" in text

    set_run(hub.db, run_id, finished_at=func.now() - timedelta(days=31))
    prune(hub)
    assert events_left(hub, run_id) == 0 and per_run(hub, run_id)["skills"] == loaded, "kept after the pruning"


def test_tool_stats_migration_0087_goes_down_to_0086_and_up_again(hub):
    from tests.hub.test_migrate import move_to

    run_id = started_run(hub)
    send(hub, run_id, skill_events(datetime.now(UTC) - timedelta(hours=1)))
    moved(hub.client, hub.worker, run_id, "failed", error="the tests fail")
    s = tables.run_tool_stats
    move_to(hub.db, "0086", down=True)
    assert sql(hub.db, select(func.count()).select_from(s.c.run_id.table)) == [(1,)], "the rows stay, without skills"
    move_to(hub.db, "0087")
    assert sql(hub.db, select(s.c.tool_name, s.c.skills)) == [("Skill", None)], "not counted again"
    bad = s.update().values(skills={"execute-plan": 1})
    with pytest.raises(Exception, match="run_tool_stats_skills_check"):
        sql(hub.db, bad)
