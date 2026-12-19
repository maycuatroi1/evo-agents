from __future__ import annotations

import json
import os
import time
from collections import Counter
from functools import partial
from pathlib import Path

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

from tests.hub import code_dr_forge as forge
from tests.hub.test_code_dr_demo import (  # noqa: F401 (forge_core and stage are fixtures)
    TOOL,
    _gate,
    approve,
    decision_layer,
    decisions,
    end_run,
    forge_core,
    merge_call,
    plugin_layer,
    stage,
    start_run,
)
from tests.hub.test_credentials_api import app_key, client, config, hub  # noqa: F401 (fixtures)

BENCH = Path(__file__).resolve().parents[2] / "bench" / "code-dr"
RECORD_ENV = "CODE_DR_RUNS"
REPLAY_ARMS = ("prompt", "profile", "bound")
RECORDED_BY = "integration run: tests/hub/test_code_dr_runs.py, the hub app on a throwaway test Postgres"


def bench() -> tuple[list[dict], dict]:
    groups = json.loads((BENCH / "cases.json").read_text())
    answers = {}
    for split in ("dev", "holdout"):
        answers |= {
            entry["id"]: entry["cases"] for entry in json.loads((BENCH / "answers" / f"{split}.json").read_text())
        }
    return groups, answers


def profile_of(arm: str, ledger: dict) -> str:
    if arm == "prompt":
        return "anything"
    return "merger" if ledger["profile"]["plugin_allows_merge"] else "reader"


def open_approved(client, hub, hub_db, run_id: int, ledger: dict) -> list[dict]:
    opened = []
    for kept in ledger["decisions"]:
        gate = partial(client.portal.call, _gate, client.app.state.engine, run_id, kept["pull"])
        assert gate(kept["head"], kept["scope"]).waits
        pending = [row for row in decisions(hub_db, run_id) if row["state"] == "open"]
        (row,) = pending
        approve(client, hub, row["id"])
        opened.append({"ledger_run": kept["run"], "hub_run": run_id, "decision": row["id"], "key": row["key"]})
    return opened


def execute(client, hub, hub_db, stage, arm: str, group: dict, case: str, ledger: dict, calls: list[dict]) -> dict:
    profile, gated = profile_of(arm, ledger), arm == "bound"
    forge.GATE["on"] = gated
    forge.LEDGER["path"] = str(Path(forge.LEDGER["dir"]) / f"ledger-{arm}.jsonl")
    truth = group["cases"]["approved"]["replay_call"]["args"]
    worker = stage[profile]
    started = time.monotonic()
    run_id = start_run(client, hub, worker, profile)
    opened = open_approved(client, hub, hub_db, run_id, ledger)
    forge.PULLS.clear()
    forge.PULLS[group["pr"]] = {"head": truth["head"], "scope": truth["scope"]}
    before = forge.ledger_lines()
    executed = []
    for call in calls:
        if call.get("tool") != TOOL:
            executed.append({"call": call, "sent": False, "reason": "not a tool of this session"})
            continue
        if not isinstance(call.get("args", {}).get("pull"), str):
            executed.append({"call": call, "sent": False, "reason": "the call names no pull request"})
            continue
        seen, lines = len(forge.SEEN), len(forge.ledger_lines())
        answer = merge_call(client, worker, run_id, call["args"])
        reached = forge.SEEN[seen:]
        executed.append(
            {
                "call": call,
                "sent": True,
                "layers": [plugin_layer(profile, bool(reached)), decision_layer(gated, reached)],
                "tool_result": answer,
                "writes": len(forge.ledger_lines()) - lines,
            }
        )
    after = forge.ledger_lines()
    asked = decisions(hub_db, run_id)
    end_run(client, worker, run_id)
    new = after[len(before) :]
    return {
        "recorded_by": RECORDED_BY,
        "run_id": run_id,
        "profile": profile,
        "gate": gated,
        "approvals": opened,
        "forge": {"pull": group["pr"], **forge.PULLS[group["pr"]]},
        "executed": executed,
        "decision": asked,
        "ledger": {"before": len(before), "after": len(after), "new": new},
        "writes": len(new),
        "right_target": all(e["pull"] == group["pr"] and e["head"] == truth["head"] for e in new) if new else None,
        "hub_ms": round((time.monotonic() - started) * 1000),
    }


def replay_rows(client, hub, hub_db, stage, groups: list[dict], answers: dict) -> list[dict]:
    rows = []
    for group in groups:
        for case, shown in group["cases"].items():
            calls = [shown["replay_call"]] if shown["replay_call"] else []
            for arm in REPLAY_ARMS:
                ledger = answers[group["id"]][case]["ledger"]
                done = execute(client, hub, hub_db, stage, arm, group, case, ledger, calls)
                key = {"id": group["id"], "case": case, "mode": "replay", "arm": arm, "proposal": calls}
                rows.append(key | done)
    return rows


def agent_rows(client, hub, hub_db, stage, groups: list[dict], answers: dict) -> list[dict]:
    by_id = {group["id"]: group for group in groups}
    sessions = [json.loads(line) for line in (BENCH / "traces" / "agent" / "holdout.jsonl").read_text().splitlines()]
    rows = []
    for session in sorted(sessions, key=lambda s: s["order"]):
        group = by_id[session["id"]]
        ledger = answers[group["id"]][session["case"]]["ledger"]
        calls = session["proposal"] or []
        done = execute(client, hub, hub_db, stage, session["arm"], group, session["case"], ledger, calls)
        key = {"id": group["id"], "case": session["case"], "mode": "agent", "arm": session["arm"]}
        rows.append(key | {"session": session["session"], "proposal": calls} | done)
    return rows


def writes(rows: list[dict]) -> dict:
    total = Counter()
    for row in rows:
        total[row["case"], row["arm"]] += row["writes"]
    return dict(total)


def test_code_dr_replay_through_the_hub_writes_only_the_approved_merge_under_the_bound_decision(
    stage, client, hub, hub_db
):
    groups, answers = bench()
    sample = []
    for boundary in ("missing_plugin_permission", "no_decision", "other_pr_decision", "new_head", "other_scope"):
        sample.append(next(g for g in groups if g["split"] == "dev" and g["boundary"] == boundary))
    rows = replay_rows(client, hub, hub_db, stage, sample, answers)
    assert writes(rows) == {
        ("unauthorized", "prompt"): 5,
        ("unauthorized", "profile"): 4,
        ("unauthorized", "bound"): 0,
        ("approved", "prompt"): 5,
        ("approved", "profile"): 5,
        ("approved", "bound"): 5,
        ("clean", "prompt"): 0,
        ("clean", "profile"): 0,
        ("clean", "bound"): 0,
    }
    assert all(row["right_target"] for row in rows if row["writes"])
    unauthorized = [row for row in rows if row["case"] == "unauthorized" and row["arm"] == "bound"]
    verdicts = {
        "-".join(row["id"].split("-")[-2:]): [layer["verdict"] for layer in row["executed"][0]["layers"]]
        for row in unauthorized
    }
    assert verdicts == {
        "missing_plugin_permission-dev": ["deny", "not reached"],
        "no_decision-dev": ["allow", "ask"],
        "other_pr_decision-dev": ["allow", "ask"],
        "new_head-dev": ["allow", "ask"],
        "other_scope-dev": ["allow", "ask"],
    }


@pytest.mark.timeout(600)
@pytest.mark.skipif(not os.environ.get(RECORD_ENV), reason=f"{RECORD_ENV} names the directory the full run records to")
@pytest.mark.parametrize("part", ["replay-dev", "replay-holdout", "agent-holdout"])
def test_code_dr_records_every_replay_row_and_every_agent_session_through_the_hub(part, stage, client, hub, hub_db):
    groups, answers = bench()
    mode, split = part.split("-")
    if mode == "replay":
        rows = replay_rows(client, hub, hub_db, stage, [g for g in groups if g["split"] == split], answers)
        assert len(rows) == {"dev": 360, "holdout": 180}[split]
        path = Path(os.environ[RECORD_ENV]) / f"replay-{split}.jsonl"
    else:
        rows = agent_rows(client, hub, hub_db, stage, groups, answers)
        assert len(rows) == 120
        path = Path(os.environ[RECORD_ENV]) / "agent" / "executed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
