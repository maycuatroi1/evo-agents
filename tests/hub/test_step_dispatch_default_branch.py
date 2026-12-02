"""A step run on the default branch of its repo is refused at dispatch (a3 of plan plan-runs-reach-done).

The worker never pushes a default branch for a step run, so the hub says so before it queues one: 422 naming the
repo and the branch, no run queued. The default branch is the one the project's repo records on the hub.
"""

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import update

from evo_agents.hub.tables import core as tables
from tests.hub.live import sql
from tests.hub.test_runs import PROJECT, client, count_runs, dispatch, hub  # noqa: F401 (client and hub are fixtures)


def set_default_branch(db, branch: str) -> None:
    repos = tables.project_repos
    sql(db, update(repos).values(default_branch=branch).where(repos.c.name == "evo-agents"))


def test_a_step_run_on_the_default_branch_is_refused_naming_repo_and_branch(client, hub, hub_db):
    set_default_branch(hub_db, "feat/queue")  # the branch plan rollout names for evo-agents
    refused = dispatch(client, hub["owner"], [2])
    assert refused.status_code == 422, refused.text
    message = refused.json()["message"]
    assert "feat/queue" in message and "evo-agents" in message and "default branch" in message
    assert count_runs(hub_db) == [(0,)]


def test_a_step_run_on_another_branch_still_queues(client, hub, hub_db):
    set_default_branch(hub_db, "main")
    assert dispatch(client, hub["owner"], [2]).status_code == 201
    assert count_runs(hub_db) == [(1,)]
