from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="plan pulls need the hub-server extra, evo-ak[hub-server]")
pytest.importorskip("sqlalchemy", reason="plan pulls need the hub-server extra, evo-ak[hub-server]")

from fastapi import HTTPException  # noqa: E402

from evo_agents.hub.server.runs.service import plan_pulls  # noqa: E402

PLAN_BRANCH = "plan/own-branch"
ORIGIN = SimpleNamespace(origin="https://github.com/northwind/lumen-app.git", default_branch="main")


@pytest.fixture(autouse=True)
def records(monkeypatch):
    async def plan_body(conn, project_id, plan_id):
        return {"branches": {"lumen-app": PLAN_BRANCH}}

    async def repo_origin(conn, project_id, repo):
        return ORIGIN

    monkeypatch.setattr(plan_pulls.queue, "plan_body", plan_body)
    monkeypatch.setattr(plan_pulls.repository, "repo_origin", repo_origin)
    monkeypatch.setattr(plan_pulls.merge_gate, "plan_branch", lambda body, repo: body["branches"].get(repo))


def row(kind: str, repos: list[dict]):
    return SimpleNamespace(kind=kind, repos=repos, project_id=1, plan_id="p")


def branch_of(kind: str, repos: list[dict], repo: str = "lumen-app"):
    return asyncio.run(plan_pulls._branch_of(None, row(kind, repos), repo))


def test_a_chat_run_with_its_own_branch_takes_that_branch():
    branch, target, default = branch_of("chat", [{"repo": "lumen-app", "branch": "chat/7"}])
    assert (branch, target, default) == ("chat/7", ("northwind", "lumen-app"), "main")


@pytest.mark.parametrize("repos", [[], [{"repo": "lumen-web", "branch": "chat/7"}]])
def test_a_chat_run_without_the_repo_entry_is_refused_and_never_takes_the_plan_branch(repos):
    with pytest.raises(HTTPException) as refused:
        branch_of("chat", repos)
    assert refused.value.status_code == 422 and "no repo lumen-app" in refused.value.detail


@pytest.mark.parametrize(
    "entry", [{"repo": "lumen-app"}, {"repo": "lumen-app", "branch": ""}, {"repo": "lumen-app", "branch": None}]
)
def test_a_chat_run_whose_entry_has_no_branch_is_refused_and_never_takes_the_plan_branch(entry):
    with pytest.raises(HTTPException) as refused:
        branch_of("chat", [entry])
    assert refused.value.status_code == 422 and "no branch of its own" in refused.value.detail


def test_a_plan_run_without_a_branch_in_its_entry_keeps_the_plan_branch():
    assert branch_of("plan", [{"repo": "lumen-app"}])[0] == PLAN_BRANCH


def test_a_plan_run_without_the_repo_entry_is_refused():
    with pytest.raises(HTTPException) as refused:
        branch_of("plan", [])
    assert refused.value.status_code == 422
