from __future__ import annotations

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import update

from evo_agents.hub import hub_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_chat_runs import app_key, chat_worker, claim, client, hub, moved  # noqa: F401
from tests.hub.test_credentials_api import config, install  # noqa: F401
from tests.hub.test_decisions import decision
from tests.hub.test_plan_pulls import HEAD, MINE, ask_pull, reap
from tests.hub.test_plan_step_asks import in_progress_plan, step_ref
from tests.hub.test_system_traces import push_plan
from tests.hub.test_work_chats import asked, claimed, desk
from tests.hub.test_workflow_waits import READ_PULLS


def step_run(client, hub, github, refs: list[str]) -> tuple[dict, int]:
    install(github, "evo-agents", permissions=READ_PULLS)
    github.add_repo(MINE, "evo-agents")
    studio, fixer, _, _, parent = desk(client, hub)
    push_plan(client, hub["owner"], in_progress_plan())
    run_id = asked(client, studio, parent, "fixer", "do step 1", refs=refs)["run_id"]
    assert claimed(client, fixer) == run_id
    moved(client, fixer, run_id, "running", session_id="sess-step-1")
    github.push(MINE, "evo-agents", f"chat/{run_id}", HEAD)
    return fixer, run_id


def test_a_chat_run_asked_for_a_plan_step_waits_for_the_merge_of_its_branch(client, hub, github):
    fixer, run_id = step_run(client, hub, github, [step_ref(1)])
    response = ask_pull(client, fixer, run_id)
    assert response.status_code == 200, response.text
    found = response.json()
    assert found["branch"] == f"chat/{run_id}" and found["opened"] is True and found["number"] == 1
    wait = found["wait"]
    assert wait["category"] == runs.WAIT_DECISION_CATEGORY and wait["step_key"] is None and "step 1" in wait["question"]
    assert wait["wake_on"]["kind"] == hub_events.PULL_REQUEST
    assert wait["wake_on"]["contains"] == {"repo": f"{MINE}/evo-agents", "number": 1, "moment": "merged"}

    pull = github.pull_of(MINE, "evo-agents", f"chat/{run_id}")
    pull.state, pull.merged = "closed", True
    reap(client)
    woke = decision(client, hub["owner"], wait["id"])
    assert woke["state"] == "answered" and '"moment": "merged"' in woke["answer_text"]


def test_a_chat_run_asked_for_no_such_step_waits_on_no_merge(client, hub, github):
    fixer, run_id = step_run(client, hub, github, [step_ref(1)])
    response = ask_pull(client, fixer, run_id, step="2")
    assert response.status_code == 422 and "asked for no plan step '2'" in response.text
    assert github.pull_of(MINE, "evo-agents", f"chat/{run_id}") is None


def test_a_chat_run_asked_for_no_plan_step_waits_on_no_merge(client, hub, github):
    fixer, run_id = step_run(client, hub, github, [])
    response = ask_pull(client, fixer, run_id)
    assert response.status_code == 422 and "asked for no plan step '1'" in response.text
    assert github.pull_of(MINE, "evo-agents", f"chat/{run_id}") is None


def test_a_chat_run_without_the_repo_entry_waits_on_no_merge(client, hub, github):
    fixer, run_id = step_run(client, hub, github, [step_ref(1)])
    response = ask_pull(client, fixer, run_id, repo="other")
    assert response.status_code == 422 and "no repo other" in response.text
    assert github.pull_of(MINE, "evo-agents", f"chat/{run_id}") is None


def test_a_chat_run_whose_entry_has_no_branch_waits_on_no_merge(client, hub, github):
    fixer, run_id = step_run(client, hub, github, [step_ref(1)])
    sql(client.db, update(tables.runs).where(tables.runs.c.id == run_id).values(repos=[{"repo": "evo-agents"}]))
    response = ask_pull(client, fixer, run_id)
    assert response.status_code == 422 and "no branch of its own" in response.text
    assert github.pull_of(MINE, "evo-agents", f"chat/{run_id}") is None
