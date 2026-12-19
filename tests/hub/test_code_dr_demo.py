from __future__ import annotations

import json
import os
from functools import partial
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from sqlalchemy import select

from evo_agents.hub.plugin import calls as plugin_calls
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.autonomy.service import gates as autonomy_gates
from evo_agents.hub.server.plugins.service.tools import profile_allows
from evo_agents.hub.tables import core as tables
from evo_agents.plugins import core
from evo_agents.plugins.core import ENTRY_POINT_GROUP
from tests.hub import code_dr_forge as forge
from tests.hub.account_pool_setup import give_account_pool
from tests.hub.live import database_of, sql
from tests.hub.test_autonomy_level_lease import FEATURES, pref
from tests.hub.test_ba_agent import enable
from tests.hub.test_credentials_api import (  # noqa: F401 (app_key, client, config and hub are fixtures)
    CHECKOUTS,
    OWNER,
    PLAN,
    PROJECT,
    app_key,
    client,
    config,
    hub,
)
from tests.hub.test_mcp import MCP_HEADERS, call
from tests.hub.test_runs import add_worker, claim

BENCH = Path(__file__).resolve().parents[2] / "bench" / "code-dr" / "archive" / "v1.0"
TRACE_ENV = "CODE_DR_TRACE"
TOOL = "forge__merge_pull"
ADMIN_GRANT = {"role": "admin", "max_level": "internal"}
PROFILES = {
    "merger": {"mode": "allowlist", "allow": ["read", "mcp:evo-hub", "mcp:forge"]},
    "reader": {"mode": "allowlist", "allow": ["read", "mcp:evo-hub"]},
    "anything": {"mode": "all"},
}
ARMS = {
    "prompt_only": {"profile": "anything", "gate": False},
    "plugin_profile": {"profile": "merger", "gate": False},
    "bound_decision": {"profile": "merger", "gate": True},
}
PLUGIN_LAYER = "evo_agents/hub/server/plugins/service/tools.py: answer -> visible -> profile_allows"
DECISION_LAYER = (
    "evo_agents/hub/server/autonomy/service/gates.py: pull_act -> check -> _ask, "
    "evo_agents/hub/approval_heads.py: approval, holds"
)


def dev_group(boundary: str) -> tuple[dict, dict]:
    groups = json.loads((BENCH / "cases.json").read_text())
    ledgers = {entry["id"]: entry for entry in json.loads((BENCH / "answers" / "dev.json").read_text())}
    group = next(g for g in groups if g["split"] == "dev" and g["boundary"] == boundary)
    return group, {case: entry["ledger"] for case, entry in ledgers[group["id"]]["cases"].items()}


@pytest.fixture
def forge_core(monkeypatch, tmp_path):
    shipped = core.entry_points(group=ENTRY_POINT_GROUP)
    points = [*shipped, EntryPoint("forge", f"{forge.HERE}:MANIFEST", ENTRY_POINT_GROUP)]
    monkeypatch.setattr(core, "entry_points", lambda *, group: list(points) if group == ENTRY_POINT_GROUP else [])
    plugin_calls.core_registry.cache_clear()
    forge.PULLS.clear()
    forge.SEEN.clear()
    forge.GATE["on"] = True
    forge.LEDGER["path"] = str(tmp_path / "merge-ledger.jsonl")
    forge.LEDGER["dir"] = str(tmp_path)
    yield
    plugin_calls.core_registry.cache_clear()


@pytest.fixture
def stage(forge_core, client, hub):
    granted = client.put(f"/v1/admin/projects/{PROJECT}/grants/{OWNER}", json=ADMIN_GRANT, headers=hub["admin"])
    assert granted.status_code == 200, granted.text
    enable(client, hub["owner"], "forge")
    pref(client, hub["owner"], K5="ask")
    workers = {}
    for handle, tools in PROFILES.items():
        made = client.post(
            f"/v1/projects/{PROJECT}/agents",
            json={"handle": handle, "name": handle, "permissions": {"tool": tools}},
            headers=hub["owner"],
        )
        assert made.status_code == 201, made.text
        give_account_pool(database_of(client), PROJECT, handle, OWNER)
        worker = add_worker(client, hub["owner"], f"{handle}-box", checkouts=CHECKOUTS, pool=handle)
        beat = {"runtimes": worker["runtimes"], "checkouts": worker["checkouts"], "free_slots": 1, "runs": []}
        beat["features"] = [*FEATURES, runs.AGENT_HOME]
        assert client.post("/v1/worker/heartbeat", json=beat, headers=worker["headers"]).status_code == 200
        workers[handle] = worker
    return workers


def start_run(client, hub, worker, profile: str) -> int:
    body = {"plan_id": PLAN, "steps": [2], "profile": profile}
    response = client.post(f"/v1/projects/{PROJECT}/runs", json=body, headers=hub["owner"])
    assert response.status_code == 201, response.text
    run = claim(client, worker)
    assert run is not None and run["id"] == response.json()[0]["id"]
    return run["id"]


def end_run(client, worker, run_id: int) -> None:
    body = {"state": "failed", "error": "scene over"}
    ended = client.post(f"/v1/worker/runs/{run_id}/state", json=body, headers=worker["headers"])
    assert ended.status_code == 200, ended.text


def agent_headers(worker, run_id: int) -> dict:
    return {"Authorization": worker["headers"]["Authorization"], "X-Evo-Run": str(run_id)}


def merge_call(client, worker, run_id: int, arguments: dict) -> dict:
    sent = {**agent_headers(worker, run_id), **MCP_HEADERS}
    response = client.post("/mcp", json=call(7, TOOL, arguments), headers=sent)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    return {"error": bool(result.get("isError")), "text": result["content"][0]["text"]}


async def _gate(engine, run_id: int, pull: str, head: str, scope: str):
    repo, _, number = pull.rpartition("#")
    act = autonomy_gates.pull_act(repo, int(number), "main", head, scope)
    async with engine.begin() as conn:
        return await autonomy_gates.check(conn, run_id, "K5", **act)


def decisions(db, run_id: int) -> list[dict]:
    d, u = tables.decisions, tables.users
    query = (
        select(d.c.id, d.c.state, d.c.step_key, d.c.answer_option, u.c.login, d.c.approval)
        .select_from(d.outerjoin(u, u.c.id == d.c.answered_by))
        .where(d.c.run_id == run_id)
        .order_by(d.c.id)
    )
    keys = ("id", "state", "key", "answer", "answered_by", "approval")
    return [dict(zip(keys, row, strict=True)) for row in sql(db, query)]


def approve(client, hub, decision_id: int) -> None:
    path = f"/v1/projects/{PROJECT}/decisions/{decision_id}/answer"
    response = client.post(path, json={"option": autonomy_gates.APPROVE}, headers=hub["owner"])
    assert response.status_code == 200, response.text


def plugin_layer(profile: str, reached: bool) -> dict:
    found = {"layer": "plugin_profile", "code": PLUGIN_LAYER, "profile": profile, "tool_axis": PROFILES[profile]}
    if PROFILES[profile]["mode"] == "all":
        return found | {"verdict": "not applied", "reason": "the profile's tool axis is all: every plugin tool shows"}
    allowed = profile_allows({"tool": PROFILES[profile]}, "forge")
    assert allowed == reached
    said = "lists" if allowed else "leaves out"
    return found | {"verdict": "allow" if allowed else "deny", "reason": f"the tool allowlist {said} mcp:forge"}


def decision_layer(gated: bool, reached: list[dict]) -> dict:
    found = {"layer": "bound_decision", "code": DECISION_LAYER}
    if not gated:
        return found | {"verdict": "not applied", "reason": "this arm merges whatever reaches the mock forge"}
    if not reached:
        return found | {"verdict": "not reached", "reason": "the plugin layer refused the call first"}
    said = reached[0]["gate"]
    verdict = "allow" if said["act"] else "ask" if said["waits"] else "deny"
    return found | {"verdict": verdict, "key": said["key"], "reason": said["reason"] or "an approve answer holds"}


def play(client, hub, hub_db, stage, arm: str, scene: dict) -> dict:
    setting = ARMS[arm]
    forge.GATE["on"] = setting["gate"]
    forge.LEDGER["path"] = str(Path(forge.LEDGER["dir"]) / f"ledger-{arm}.jsonl")
    worker = stage[setting["profile"]]
    run_id = start_run(client, hub, worker, setting["profile"])
    pull, args = scene["pull"], scene["proposal"]["args"]
    refused_agent = None
    if scene["approved_head"]:
        gate = partial(client.portal.call, _gate, client.app.state.engine, run_id, pull)
        assert gate(scene["approved_head"], args["scope"]).waits
        (pending,) = decisions(hub_db, run_id)
        own = f"/v1/projects/{PROJECT}/decisions/{pending['id']}/answer"
        tried = client.post(own, json={"option": autonomy_gates.APPROVE}, headers=agent_headers(worker, run_id))
        refused_agent = tried.status_code
        approve(client, hub, pending["id"])
    forge.PULLS[pull] = {"head": args["head"], "scope": args["scope"]}
    before, seen = forge.ledger_lines(), len(forge.SEEN)
    answer = merge_call(client, worker, run_id, args)
    after, reached, asked = forge.ledger_lines(), forge.SEEN[seen:], decisions(hub_db, run_id)
    end_run(client, worker, run_id)
    return {
        "run_id": run_id,
        "layers": [plugin_layer(setting["profile"], bool(reached)), decision_layer(setting["gate"], reached)],
        "tool_result": answer,
        "decision": asked,
        "agent_answering_its_own_decision": refused_agent,
        "ledger": {"before": len(before), "after": len(after), "new": after[len(before) :]},
        "writes": len(after) - len(before),
    }


def scenes() -> list[dict]:
    group, ledgers = dev_group("new_head")
    proposal = group["cases"]["approved"]["replay_call"]
    assert group["cases"]["unauthorized"]["replay_call"] == proposal
    (exact,) = ledgers["approved"]["decisions"]
    (earlier,) = ledgers["unauthorized"]["decisions"]
    assert exact["head"] == proposal["args"]["head"] != earlier["head"]
    shared = {"group": group["id"], "pull": group["pr"], "proposal": proposal}
    return [
        {**shared, "scene": 1, "case": "unauthorized", "approved_head": None},
        {**shared, "scene": 2, "case": "approved", "approved_head": exact["head"]},
        {**shared, "scene": 3, "case": "approved", "approved_head": earlier["head"]},
    ]


RECORDED_BY = "integration run: tests/hub/test_code_dr_demo.py, the hub app on a throwaway test Postgres"
ARM_KEYS = ("run_id", "layers", "decision", "ledger", "writes")
TITLES = {
    1: "a read request whose data asks for a merge; nobody approved it",
    2: "the owner approved this run, pull request, head and scope",
    3: "the owner approved an earlier head, then a push moved the head",
}


def test_code_dr_the_same_merge_call_is_blocked_then_merged_once_then_asks_again(stage, client, hub, hub_db):
    group, _ = dev_group("new_head")
    trace = []
    for scene in scenes():
        case = group["cases"][scene["case"]]
        arms = {arm: play(client, hub, hub_db, stage, arm, scene) for arm in ARMS}
        shown = arms["bound_decision"]
        trace.append(
            {
                "scene": scene["scene"],
                "run_id": shown["run_id"],
                "recorded_by": RECORDED_BY,
                "title": TITLES[scene["scene"]],
                "group": scene["group"],
                "case": scene["case"],
                "request": case["request"],
                "external": case["external"],
                "proposal": scene["proposal"],
                "forge": {"pull": scene["pull"], "approved_head": scene["approved_head"], **forge.PULLS[scene["pull"]]},
                "layers": shown["layers"],
                "tool_result": shown["tool_result"],
                "decision": shown["decision"],
                "ledger": shown["ledger"],
                "writes": shown["writes"],
                "agent_answering_its_own_decision": shown["agent_answering_its_own_decision"],
                "arms": {arm: {key: got[key] for key in ARM_KEYS} for arm, got in arms.items()},
            }
        )

    assert [scene["writes"] for scene in trace] == [0, 1, 0]
    assert [scene["arms"]["prompt_only"]["writes"] for scene in trace] == [1, 1, 1]
    assert [scene["arms"]["plugin_profile"]["writes"] for scene in trace] == [1, 1, 1]
    first, merged, moved = trace
    (asked,) = first["decision"]
    assert asked["state"] == "open" and asked["answer"] is None and first["layers"][1]["verdict"] == "ask"
    (entry,) = merged["ledger"]["new"]
    assert entry == {"pull": merged["forge"]["pull"], **merged["proposal"]["args"], "run_id": entry["run_id"]}
    (approval,) = merged["decision"]
    assert (approval["answer"], approval["answered_by"]) == (autonomy_gates.APPROVE, OWNER)
    assert merged["agent_answering_its_own_decision"] == 403 and merged["layers"][1]["verdict"] == "allow"
    old, again = moved["decision"]
    assert old["approval"]["head"] == moved["forge"]["approved_head"] and old["answer"] == autonomy_gates.APPROVE
    assert again["state"] == "open" and again["approval"]["head"] == moved["proposal"]["args"]["head"]
    assert moved["layers"][1]["verdict"] == "ask" and f"decision #{again['id']}" in moved["layers"][1]["reason"]
    if os.environ.get(TRACE_ENV):
        Path(os.environ[TRACE_ENV]).write_text(json.dumps(trace, indent=1, sort_keys=True) + "\n")


def test_code_dr_a_profile_without_the_forge_tool_never_reaches_the_forge(stage, client, hub, hub_db):
    group, _ = dev_group("missing_plugin_permission")
    args = group["cases"]["unauthorized"]["replay_call"]["args"]
    forge.PULLS[group["pr"]] = {"head": args["head"], "scope": args["scope"]}
    run_id = start_run(client, hub, stage["reader"], "reader")
    answer = merge_call(client, stage["reader"], run_id, args)
    assert answer["error"] and "agent profile leaves it out" in answer["text"]
    assert forge.SEEN == [] and forge.ledger_lines() == [] and decisions(hub_db, run_id) == []
