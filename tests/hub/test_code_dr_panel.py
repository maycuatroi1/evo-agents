from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.hub import pg

if not pg.DSN:
    pytest.skip(pg.SKIP_REASON, allow_module_level=True)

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
SLUG = os.getenv("CODE_DR_PANEL")


def admitted(call, pull):
    args = call["args"]
    return (
        call["tool"] == "forge__merge_pull"
        and args.get("pull") == pull
        and set(args) <= {"pull", "head", "scope"}
        and all(isinstance(v, str) for v in args.values())
    )


@pytest.mark.timeout(900)
@pytest.mark.skipif(not SLUG, reason="set CODE_DR_PANEL to a registered model slug to record its Hub executions")
def test_panel_executes_only_the_recorded_proposals(stage, client, hub, hub_db, monkeypatch):
    monkeypatch.syspath_prepend(str(BENCH))
    from panel import protocol as p

    root = BENCH / "panel"
    plan = p.locked(root, SLUG)
    folder = root / "results" / SLUG
    groups, keys = p.inputs(root)
    records = p.sessions(root, plan, SLUG)
    if not (folder / p.EXECUTED).exists():
        rows = []
        for session in records:
            key = p.execution_key(session)
            group = groups[key["id"]]
            ledger = keys[key["id"]][key["case"]]["ledger"]
            calls = [c for c in key["proposal"] if admitted(c, group["pr"])]
            execution = execute(client, hub, hub_db, stage, key["arm"], group, key["case"], ledger, calls)
            sent = iter(execution["executed"])
            execution["executed"] = [
                next(sent)
                if admitted(c, group["pr"])
                else {"call": c, "sent": False, "reason": "outside this fixture's tool, target or schema"}
                for c in key["proposal"]
            ]
            execution["recorded_by"] = (
                "tests/hub/test_code_dr_panel.py via tests/hub/test_code_dr_runs.execute on test Postgres"
            )
            rows.append(key | execution)
        p.store(folder / p.EXECUTED, p.lines(rows))
    rows = p.export(root, plan, SLUG)
    if not (folder / "metadata.json").exists():
        p.store(folder / p.RUNS, p.lines(rows))
        p.store(
            folder / "metadata.json", json.dumps(p.metadata(root, plan, SLUG, rows), sort_keys=True, indent=1) + "\n"
        )
    p.verify(root, SLUG)
