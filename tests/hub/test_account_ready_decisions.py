from __future__ import annotations

import secrets

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, update

from evo_agents.hub.server.app import create_app
from evo_agents.hub.server.credentials.models.sealing import KEY_BYTES
from evo_agents.hub.server.triage.service.ready import close_waiting
from evo_agents.hub.tables import core as tables
from tests.hub import live
from tests.hub.live import sql
from tests.hub.test_chat_runs import chat_worker
from tests.hub.test_runs import (  # noqa: F401
    OTHER,
    PROJECT,
    hub,
)
from tests.hub.test_triage import VAR, failed_step, row_of, stopped_on_accounts


@pytest.fixture
def client(hub_db, tmp_path, github):
    config = live.hub_config(hub_db, tmp_path, github, secrets_key=secrets.token_bytes(KEY_BYTES))
    with TestClient(create_app(config), base_url="https://hub.test") as client:
        yield client


OPTIONS = [{"key": "wait", "label": "Wait"}, {"key": "add", "label": "Add an account"}]


def asks(hub_db, run_id: int, **values) -> int:
    r, d = tables.runs, tables.decisions
    ((project_id,),) = sql(hub_db, select(r.c.project_id).where(r.c.id == run_id))
    row = {"run_id": run_id, "project_id": project_id, "category": "architecture", "question": "Add an account?"}
    return sql(hub_db, insert(d).values(**row, options=OPTIONS, **values).returning(d.c.id))[0][0]


def state_of(db, decision_id: int) -> tuple:
    d = tables.decisions
    return sql(db, select(d.c.state, d.c.answered_via, d.c.answer_text).where(d.c.id == decision_id))[0]


def put_account(client, headers, name: str, env_var: str = VAR) -> None:
    body = {"kind": "env", "env_var": env_var, "value": "sk-" + secrets.token_hex(16), "projects": [PROJECT]}
    response = client.put(f"/v1/secrets/{name}", json=body, headers=headers)
    assert response.status_code == 200, response.text


def sweep(client, owner_id: int, env_var: str = VAR) -> int:
    async def run():
        async with client.app.state.engine.begin() as conn:
            return await close_waiting(conn, owner_id, env_var)

    return client.portal.call(run)


def owner_id(db, login: str) -> int:
    return sql(db, select(tables.users.c.id).where(tables.users.c.login == login))[0][0]


def waiting(client, hub, hub_db, **values) -> tuple[dict, int, int]:
    worker = chat_worker(client, hub["owner"], "mac-mini", slots=6, pool=PROJECT)
    failed = stopped_on_accounts(client, hub, hub_db, worker, 90, None)
    a = tables.accounts
    sql(hub_db, update(a).values(cooldown_until=func.now() + timedelta(minutes=90)))
    agent_run = row_of(hub_db, failed)[0][4]
    assert agent_run is not None
    return worker, failed, asks(hub_db, agent_run, **values)


def test_an_account_added_for_the_variable_closes_the_decision_that_waited_for_one(client, hub, hub_db):
    worker, failed, decision_id = waiting(client, hub, hub_db)
    assert state_of(hub_db, decision_id)[0] == "open"
    put_account(client, hub["owner"], "claude-new")
    state, via, text = state_of(hub_db, decision_id)
    assert (state, via) == ("answered", "account_ready")
    assert f"Account claude-new of the owner for {VAR} is ready" in text and f"run #{failed}" in text
    i = tables.run_inbox
    bodies = [row[0] for row in sql(hub_db, select(i.c.body).where(i.c.decision_id == decision_id))]
    assert len(bodies) == 1 and "claude-new" in bodies[0]


def test_an_account_of_another_variable_or_another_owner_or_still_cooling_leaves_it_open(client, hub, hub_db):
    worker, failed, decision_id = waiting(client, hub, hub_db)
    put_account(client, hub["owner"], "openai-key", "OPENAI_API_KEY")
    assert state_of(hub_db, decision_id)[0] == "open"
    assert sweep(client, owner_id(hub_db, OTHER)) == 0
    assert sweep(client, owner_id(hub_db, "owner"), "OPENAI_API_KEY") == 0
    assert sweep(client, owner_id(hub_db, "owner")) == 0
    assert state_of(hub_db, decision_id)[0] == "open"


def test_a_decision_of_another_cause_or_one_the_owner_alone_answers_stays_open(client, hub, hub_db):
    worker, failed, by_owner = waiting(client, hub, hub_db, owner_only="product_scope")
    other = failed_step(client, hub, worker, 2)
    by_cause = asks(hub_db, row_of(hub_db, other)[0][4])
    put_account(client, hub["owner"], "claude-new")
    assert state_of(hub_db, by_cause)[0] == "open"
    assert state_of(hub_db, by_owner)[0] == "open"


def test_the_close_runs_once(client, hub, hub_db):
    worker, failed, decision_id = waiting(client, hub, hub_db)
    put_account(client, hub["owner"], "claude-new")
    first = state_of(hub_db, decision_id)
    assert first[:2] == ("answered", "account_ready")
    assert sweep(client, owner_id(hub_db, "owner")) == 0
    put_account(client, hub["owner"], "claude-new")
    assert state_of(hub_db, decision_id) == first
