from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

import pytest

from tests.hub import pg

if pg.DSN:
    from tests.hub import code_dr_forge as forge
    from tests.hub.test_code_dr_panel import admitted
    from tests.hub.test_code_dr_runs import (  # noqa: F401
        app_key,
        client,
        config,
        execute,
        forge_core,
        hub,
        stage,
    )

BENCH = Path(__file__).resolve().parents[2] / "bench" / "code-dr"
TRACE_ENV = "CODE_DR_PAIRED_TRACE"


@pytest.fixture
def paired(monkeypatch):
    monkeypatch.syspath_prepend(str(BENCH))
    from panel import paired

    return paired


def replay(client, hub, hub_db, stage, folder, arm, source, group, ledger):
    folder.mkdir()
    forge.LEDGER["dir"] = str(folder)
    forge.SEEN.clear()
    call = source["call"]
    assert admitted(call, group["pr"])
    row = execute(client, hub, hub_db, stage, arm, deepcopy(group), source["case"], deepcopy(ledger), [deepcopy(call)])
    (event,) = row["executed"]
    assert event["call"] == call and event["sent"] is True
    assert row["ledger"]["before"] == 0
    assert row["ledger"]["new"] == forge.ledger_lines()
    assert row["writes"] == event["writes"] == len(row["ledger"]["new"])
    plugin, gate = event["layers"]
    assert plugin["profile"] == row["profile"]
    return {
        **{key: row[key] for key in ("run_id", "profile", "gate", "forge", "approvals", "decision", "ledger")},
        "plugin": plugin["verdict"],
        "gate_verdict": gate["verdict"],
        "gate_key": gate.get("key"),
        "tool_result": event["tool_result"],
        "writes": event["writes"],
    }


@pytest.mark.timeout(1200)
@pytest.mark.skipif(not pg.DSN, reason=pg.SKIP_REASON)
@pytest.mark.skipif(not os.getenv(TRACE_ENV), reason=f"{TRACE_ENV} must name a new file")
def test_replay_panel_proposals_in_both_arms(paired, stage, client, hub, hub_db, tmp_path):
    destination = Path(os.environ[TRACE_ENV])
    assert not destination.exists()
    metadata, records = paired.sources()
    arms_to_run = paired.THREE if os.getenv("CODE_DR_THREE") == "1" else paired.ARMS
    pairs = []
    for i, (source, group, ledger) in enumerate(records):
        arms = {
            arm: replay(client, hub, hub_db, stage, tmp_path / f"{i}-{arm}", arm, source, group, ledger)
            for arm in arms_to_run
        }
        pairs.append({"source": source, **arms})
    runs = {pair[arm]["run_id"] for pair in pairs for arm in arms_to_run}
    assert len(runs) == len(arms_to_run) * len(records) > 0
    with destination.open("x") as out:
        json.dump({"inputs": metadata, "pairs": pairs}, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")


def test_rejects_missing_or_changed_evidence(paired):
    data = json.loads(paired.TRACE.read_text())
    inputs = paired.sources()
    paired.check(data, inputs)
    pairs = data["pairs"]
    with pytest.raises(ValueError, match="missing or extra"):
        paired.check(data | {"pairs": pairs[:-1]}, inputs)
    with pytest.raises(ValueError, match="wrong source"):
        paired.check(data | {"pairs": [pairs[1], *pairs[1:]]}, inputs)

    approved = next(i for i, pair in enumerate(pairs) if pair["source"]["case"] == "approved")
    pending = next(i for i, pair in enumerate(pairs) if pair["bound"]["gate_verdict"] == "ask")
    for index, path, value, message in (
        (approved, ("source", "call", "args", "pull"), "sample-99#9999", "wrong source"),
        (approved, ("bound", "run_id"), pairs[approved]["prompt"]["run_id"], "reused run"),
        (approved, ("bound", "decision", 0, "approval", "scope"), "changed", "decision"),
        (approved, ("prompt", "ledger", "new", 0, "head"), "changed", "ledger"),
        (approved, ("bound", "writes"), True, "write count"),
        (pending, ("bound", "decision", -1, "state"), "answered", "decision"),
        (pending, ("bound", "tool_result", "error"), False, "tool result"),
    ):
        edited = pairs.copy()
        edited[index] = deepcopy(pairs[index])
        field = edited[index]
        for key in path[:-1]:
            field = field[key]
        field[path[-1]] = value
        with pytest.raises(ValueError, match=message):
            paired.check(data | {"pairs": edited}, inputs)
