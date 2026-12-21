from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.changes.models.views import CuratorPolicy
from evo_agents.hub.server.changes.service import policy, repos
from evo_agents.hub.server.runs.models import CuratorSpec

RUN_ID = 41


def change(base_branch: str | None) -> SimpleNamespace:
    return SimpleNamespace(
        id=7,
        branch="curator/7-wait-helper",
        forge="github",
        base_branch=base_branch,
        head_sha="a" * 40,
        pr_url="https://github.com/northwind/alpha/pull/7",
        state="judging",
        judge_run_id=RUN_ID,
    )


def claimed(monkeypatch, role: str, base_branch: str | None) -> dict:
    async def found_policy(conn, project_id, kind, plan_id):
        return CuratorPolicy(
            role=role, git_secret=None, env_secrets=(), protected=("alpha:pyproject.toml",), change_id=7
        )

    async def change_row(conn, change_id):
        return change(base_branch)

    async def in_focus(conn, row):
        return row

    async def issue_judge_key(conn, change_id):
        return "judge-key"

    monkeypatch.setattr(policy, "curator_policy", found_policy)
    monkeypatch.setattr(policy.store, "change_row", change_row)
    monkeypatch.setattr(repos, "in_focus", in_focus)
    monkeypatch.setattr(policy, "issue_judge_key", issue_judge_key)
    view = SimpleNamespace(id=RUN_ID, kind=role, plan_id="curator-7")
    return asyncio.run(policy.run_curator(None, 1, view))


def test_run_curator_has_a_curator_judge_merge_the_base_into_the_head(monkeypatch):
    found = claimed(monkeypatch, "judge", "main")
    assert found["merge_base"] is True and found["base_branch"] == "main"
    assert found["head_sha"] == "a" * 40 and "merge_result" not in found
    spec = CuratorSpec(**found)
    assert spec.merge_base is True and spec.merge_result is False


@pytest.mark.parametrize(("role", "base_branch"), [("judge", None), ("builder", "main")])
def test_run_curator_leaves_merge_base_out_without_a_base_branch_or_a_judge(monkeypatch, role, base_branch):
    found = claimed(monkeypatch, role, base_branch)
    assert "merge_base" not in found
    assert CuratorSpec(**found).merge_base is False
