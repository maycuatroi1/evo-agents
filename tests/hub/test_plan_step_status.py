import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.server.plans.service import step_status as plan_step_status
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_plan_runs import (  # noqa: F401
    PLAN,
    client,
    held_plan,
    hub,
    plan_body,
    push,
    reported,
    started,
)
from tests.hub.test_run_waits import marked
from tests.hub.test_runs import PROJECT


def test_changes_name_each_step_as_plans_do_and_keep_only_a_status_set_or_changed():
    before = {
        "steps": [
            {"id": 1, "status": "done"},
            {"id": "b", "status": "pending"},
            {"order": 3.5, "status": "pending"},
            {"what": "no id or order", "status": "pending"},
            {"id": 9, "status": "pending"},
        ]
    }
    after = {
        "steps": [
            {"id": 1, "status": "done"},
            {"id": "b", "status": "in_progress"},
            {"order": 3.5, "status": "done"},
            {"what": "no id or order", "status": "blocked"},
            {"id": 10, "status": "pending"},
            {"id": 11},
            "a bare string",
        ]
    }
    assert plan_step_status.changes(before, after) == [
        ("b", "pending", "in_progress"),
        ("3.5", "pending", "done"),
        ("3", "pending", "blocked"),
        ("10", None, "pending"),
    ]
    assert plan_step_status.changes(None, {"steps": [{"id": 1, "status": "done"}, {"id": 2}]}) == [("1", None, "done")]
    assert plan_step_status.changes(after, after) == []
    assert plan_step_status.payload("northwind-launch", 4, "8", "in_progress", "done") == {
        "v": 1,
        "plan": "northwind-launch",
        "plan_id": "northwind-launch",
        "step": "8",
        "status": "done",
        "from": "in_progress",
        "to": "done",
        "revision": 4,
    }


def recorded(db, after: int = 0) -> list[tuple]:
    e = tables.hub_events
    query = select(e.c.id, e.c.payload).where(e.c.kind == "plan.step", e.c.id > after).order_by(e.c.id)
    found = []
    for event_id, payload in sql(db, query):
        assert payload["plan"] == payload["plan_id"] and payload["status"] == payload["to"] and payload["v"] == 1
        found.append((event_id, payload["plan"], payload["step"], payload["from"], payload["to"], payload["revision"]))
    return found


def last_id(db) -> int:
    found = recorded(db)
    return found[-1][0] if found else 0


def changed(db, after: int) -> list[tuple]:
    return [row[1:] for row in recorded(db, after)]


def test_every_write_that_sets_or_changes_a_step_status_records_plan_step(client, hub, hub_db):
    assert [row for row in changed(hub_db, 0) if row[0] == PLAN] == [
        (PLAN, "1", None, "done", 1),
        (PLAN, "2", None, "pending", 1),
        (PLAN, "3", None, "pending", 1),
        (PLAN, "4", None, "in_progress", 1),
        (PLAN, "5", None, "done", 1),
    ]

    body = plan_body("northwind-launch")
    cursor = last_id(hub_db)
    push(client, hub["owner"], body)
    assert len(changed(hub_db, cursor)) == 5

    cursor = last_id(hub_db)
    push(client, hub["owner"], body)
    assert changed(hub_db, cursor) == []

    edited = {**body, "title": "Launch northwind", "steps": [dict(step) for step in body["steps"]]}
    edited["steps"][1]["status"] = "in_progress"
    edited["steps"].append({"id": 6, "title": "Notes", "repo": "evo-agents", "what": "the notes", "status": "pending"})
    response = client.put(
        f"/v1/projects/{PROJECT}/plans/northwind-launch",
        json={"body": edited, "if_revision": 1},
        headers=hub["owner"],
    )
    assert response.status_code == 200, response.text
    assert changed(hub_db, cursor) == [
        ("northwind-launch", "2", "pending", "in_progress", 2),
        ("northwind-launch", "6", None, "pending", 2),
    ]

    cursor = last_id(hub_db)
    marked(client, hub["owner"], "northwind-launch", 2, "done")
    revision = held_plan(client, hub["owner"], "northwind-launch")["revision"]
    response = client.patch(
        f"/v1/projects/{PROJECT}/plans/northwind-launch",
        json={"section": "steps", "step": 2, "updates": {"note": "shipped"}, "if_revision": revision},
        headers=hub["owner"],
    )
    assert response.status_code == 200, response.text
    assert changed(hub_db, cursor) == [("northwind-launch", "2", "in_progress", "done", 3)]

    cursor = last_id(hub_db)
    worker, run = started(client, hub)
    reported(client, worker, run["id"], 2, "in_progress")
    revision = held_plan(client, hub["owner"])["revision"]
    assert changed(hub_db, cursor) == [(PLAN, "2", "pending", "in_progress", revision)]

    cursor = last_id(hub_db)
    response = client.post(
        f"/v1/projects/{PROJECT}/plans/northwind-launch/complete",
        json={"mark_steps_done": True},
        headers=hub["owner"],
    )
    assert response.status_code == 200, response.text
    revision = response.json()["revision"]
    assert changed(hub_db, cursor) == [
        ("northwind-launch", "3", "pending", "done", revision),
        ("northwind-launch", "4", "in_progress", "done", revision),
        ("northwind-launch", "6", "pending", "done", revision),
    ]
