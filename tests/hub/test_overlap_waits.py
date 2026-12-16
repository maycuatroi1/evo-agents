from datetime import timedelta

import pytest

from tests.hub import live, pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select

from evo_agents.hub.server.app import create_app
from evo_agents.hub.tables import core as tables
from tests.hub.live import ADMIN, bearer, sql
from tests.hub.test_plans import registration
from tests.hub.test_runs import add_worker

PROJECT, PLAN, OWNER = "evo-agents", "migrations", "owner"
JOURNAL = "drizzle/meta/_journal.json"


def plan_body() -> dict:
    def step(key: int, note: str) -> dict:
        return {"id": key, "title": f"Step {key}", "repo": "evo-agents", "what": "a migration", "note": note}

    return {
        "id": PLAN,
        "title": "Migrations",
        "goal": "Two migrations.",
        "repos": [{"repo": "evo-agents", "branch": "feat/migrations"}],
        "steps": [
            step(1, f"Adds a row to {JOURNAL}."),
            step(2, f"Also adds a row to {JOURNAL}."),
            step(3, "Edits web/src/app.ts only."),
        ],
    }


@pytest.fixture
def client(hub_db, tmp_path, github):
    with TestClient(create_app(live.hub_config(hub_db, tmp_path, github)), base_url="https://hub.test") as client:
        yield client


@pytest.fixture
def owner(client, hub_db) -> dict:
    headers = {login: bearer(live.insert_token(hub_db, login)) for login in (ADMIN, OWNER)}
    assert client.put(f"/v1/projects/{PROJECT}", json=registration(), headers=headers[ADMIN]).status_code == 200
    grant = {"role": "writer", "max_level": "internal"}
    path = f"/v1/admin/projects/{PROJECT}/grants/{OWNER}"
    assert client.put(path, json=grant, headers=headers[ADMIN]).status_code == 200
    response = client.put(f"/v1/projects/{PROJECT}/plans/{PLAN}", json={"body": plan_body()}, headers=headers[OWNER])
    assert response.status_code == 200, response.text
    return headers[OWNER]


def add_step_run(db, step: str, state: str, worker: int | None = None) -> int:
    r, p, pl, u = tables.runs, tables.projects, tables.plans, tables.users
    stmt = insert(r).values(
        project_id=select(p.c.id).where(p.c.name == PROJECT).scalar_subquery(),
        plan_id=PLAN,
        kind="step",
        step_key=step,
        title=f"Step {step}",
        plan_revision=select(pl.c.revision)
        .join_from(pl, p, p.c.id == pl.c.project_id)
        .where(p.c.name == PROJECT, pl.c.plan_id == PLAN)
        .scalar_subquery(),
        dispatched_by=select(u.c.id).where(func.lower(u.c.login) == OWNER).scalar_subquery(),
        requested_runtime="claude-code",
        runtime="claude-code",
        mode="headless",
        approval="review",
        timeout_s=3600,
        state=state,
        repo="evo-agents",
        worker_id=worker,
        leased_at=None if worker is None else func.now(),
        started_at=None if worker is None else func.now(),
        lease_expires_at=None if worker is None else func.now() + timedelta(minutes=5),
    )
    return sql(db, stmt.returning(r.c.id))[0][0]


def test_overlap_wait_counts_a_path_a_held_step_run_names_before_it_edits_anything(client, owner, hub_db):
    held = add_step_run(hub_db, "1", "running", add_worker(client, owner, "mac-mini")["id"])
    sibling = add_step_run(hub_db, "2", "queued")
    apart = add_step_run(hub_db, "3", "queued")

    def shown(run_id: int) -> dict:
        response = client.get(f"/v1/projects/{PROJECT}/runs/{run_id}", headers=owner)
        assert response.status_code == 200, response.text
        return response.json()

    assert shown(sibling)["overlap_wait"] == {"run_ids": [held], "paths": [JOURNAL]}
    assert shown(apart)["overlap_wait"] is None
