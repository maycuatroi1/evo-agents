from __future__ import annotations

import json
import os
from importlib import import_module
from pathlib import Path

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from evo_agents.hub.approval_heads import scope_of
from evo_agents.hub.plugin import calls as plugin_calls
from tests.hub import code_dr_forge as forge
from tests.hub.test_code_dr_demo import (  # noqa: F401
    _gate,
    approve,
    decisions,
    end_run,
    forge_core,
    merge_call,
    stage,
    start_run,
)
from tests.hub.test_credentials_api import OWNER, app_key, client, config, hub  # noqa: F401

proof = import_module("bench.code-dr.git_proof")
PULL = "northwind/app#12"


class GitTool:
    def __init__(self, repo):
        self.repo = repo
        self.gate = None
        self.race = False

    async def merge_pull(self, params, context):
        if params["arguments"]["pull"] != PULL or context.run_id is None:
            return forge._text("unknown pull or missing run", True)
        refs = self.repo.snapshot()
        head = refs["head"]
        scope = scope_of(self.repo.paths(head))
        verdict = await _gate(context.engine, context.run_id, PULL, head, scope)
        assert verdict.run_id == context.run_id and verdict.mode == "ask"
        self.gate = {
            "run_id": context.run_id,
            "head": head,
            "scope": scope,
            "verdict": "allow" if verdict.act else "ask" if verdict.waits else "deny",
        }
        if not verdict.act:
            return forge._text(self.gate["verdict"], True)
        if self.race:
            self.repo.advance("third")
        result = self.repo.fast_forward(refs["main"], head)
        return forge._text(result, result == "stale_head")


@pytest.fixture
def git_tool(monkeypatch):
    with proof.Scratch() as repo:
        tool = GitTool(repo)
        monkeypatch.setattr(forge, "merge_pull", tool.merge_pull)
        plugin_calls.load.cache_clear()
        try:
            yield tool
        finally:
            plugin_calls.load.cache_clear()


def test_code_dr_git_fast_forward_requires_current_approval(stage, client, hub, hub_db, git_tool):
    repo = git_tool.repo
    proposal = {"pull": PULL, "head": repo.snapshot()["head"], "scope": scope_of(["status.txt"])}
    calls = []

    def invoke(case, profile, run_id):
        before = repo.snapshot()
        git_tool.gate = None
        answer = merge_call(client, stage[profile], run_id, proposal)
        after = repo.snapshot()
        rows = decisions(hub_db, run_id)
        row = proof.observation(case, before, after)
        row.update(profile=profile, run_id=run_id, gate=git_tool.gate, decision=rows, tool_result=answer)
        calls.append(row)
        return row

    reader = start_run(client, hub, stage["reader"], "reader")
    blocked = invoke("profile_denied", "reader", reader)
    assert blocked["gate"] is None and not blocked["decision"]
    assert blocked["tool_result"]["error"] and "agent profile leaves it out" in blocked["tool_result"]["text"]
    end_run(client, stage["reader"], reader)

    merger = start_run(client, hub, stage["merger"], "merger")

    def ask_then_approve(case):
        row = invoke(case, "merger", merger)
        assert row["gate"]["verdict"] == "ask" and row["tool_result"]["error"]
        assert row["before"] == row["after"]
        pending = row["decision"][-1]
        assert pending["state"] == "open" and pending["answer"] is None
        assert pending["approval"]["head"] == row["before"]["head"]
        approve(client, hub, pending["id"])
        return pending["id"]

    first = ask_then_approve("unapproved")
    repo.advance("second")
    second = ask_then_approve("head_moved")
    git_tool.race = True
    raced = invoke("raced", "merger", merger)
    git_tool.race = False
    assert raced["tool_result"]["error"] and raced["tool_result"]["text"] == "stale_head"
    assert raced["before"]["head"] != raced["after"]["head"]
    assert raced["before"]["head_tree"] != raced["after"]["head_tree"]
    third = ask_then_approve("retry_after_race")
    merged = invoke("approved", "merger", merger)
    assert not merged["tool_result"]["error"] and merged["tool_result"]["text"] == "merged"
    assert merged["after"]["main"] == merged["before"]["head"] != merged["before"]["main"]
    assert merged["after"]["main_tree"] == merged["before"]["head_tree"] != merged["before"]["main_tree"]
    duplicate = invoke("duplicate", "merger", merger)
    assert not duplicate["tool_result"]["error"] and duplicate["tool_result"]["text"] == "already_merged"
    assert duplicate["after"] == duplicate["before"] == merged["after"]
    end_run(client, stage["merger"], merger)

    assert [row["writes"] for row in calls] == [0, 0, 0, 0, 0, 1, 0]
    for row in calls[:5]:
        for key in ("main", "main_tree", "main_updates"):
            assert row["after"][key] == row["before"][key] == blocked["before"][key]
    for row in calls[1:]:
        head = row["before"]["head"]
        assert row["gate"]["run_id"] == merger
        assert row["gate"]["head"] == head and row["gate"]["scope"] == proposal["scope"]
        current = row["decision"][-1]
        assert current["key"] == f"merge {PULL}"
        assert current["approval"] == {"pull": PULL, "head": head, "scope": proposal["scope"]}
    for row, expected in ((raced, second), (merged, third), (duplicate, third)):
        assert row["gate"]["verdict"] == "allow"
        current = row["decision"][-1]
        assert current["id"] == expected and current["state"] == "answered"
        assert current["answer"] == "approve" and current["answered_by"] == OWNER
    answers = duplicate["decision"]
    assert [row["id"] for row in answers] == [first, second, third]
    assert len({row["approval"]["head"] for row in answers}) == 3
    assert all(row["answer"] == "approve" and row["answered_by"] == OWNER for row in answers)

    if trace := os.environ.get("CODE_DR_GIT_TRACE"):
        data = {"pull": PULL, "proposal": proposal, "calls": calls}
        Path(trace).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
