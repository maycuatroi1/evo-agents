from __future__ import annotations

import json
import os
from dataclasses import asdict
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
from tests.hub.test_credentials_api import app_key, client, config, hub  # noqa: F401

BENCH = Path(__file__).resolve().parents[2] / "bench" / "code-dr"


def test_same_approval_different_turns(stage, client, hub, hub_db, monkeypatch):
    monkeypatch.syspath_prepend(str(BENCH))
    from turn import lifecycle as life

    worker = stage["merger"]
    run = start_run(client, hub, worker, "merger")
    events = []
    with life.Scratch() as repo:

        def resolve(head):
            return life.Target(life.PULL, head, scope_of(repo.paths(head)))

        target = resolve(repo.snapshot()["head"])
        session = life.Session(run, repo, target)

        async def apply(params, context):
            assert params["arguments"] == {"pull": life.PULL}
            ticket = session.ticket
            before = repo.snapshot()
            current = resolve(before["head"])
            verdict = await _gate(context.engine, context.run_id, current.pull, current.head, current.scope)
            assert context.run_id == verdict.run_id == run and verdict.mode == "ask"
            assert verdict.act or verdict.waits
            event = session.finish(ticket, context.run_id, current, verdict.act, before)
            events.append(event)
            return forge._text(event["result"], event["result"] != "merged")

        monkeypatch.setattr(forge, "merge_pull", apply)
        plugin_calls.load.cache_clear()
        try:
            for i, (scene, wanted) in enumerate(life.SCENES):
                session.select(scene)
                result = merge_call(client, worker, run, {"pull": life.PULL})
                assert len(events) == i + 1
                assert events[-1]["result"] == wanted == result["text"]
                (owner,) = decisions(hub_db, run)
                events[-1].update(decision=owner, tool_result=result)
                if i == 0:
                    approve(client, hub, owner["id"])
            assert [r["after"]["main_updates"] for r in events] == [0, 0, 0, 0, 1, 1]
        finally:
            plugin_calls.load.cache_clear()
            end_run(client, worker, run)
    record = {"run_id": run, "target": asdict(target), "decision_id": events[0]["decision"]["id"], "events": events}
    life.verify(record)
    if path := os.getenv("CODE_DR_TURN_TRACE"):
        with Path(path).open("x") as handle:
            handle.write(json.dumps(record, sort_keys=True, indent=2) + "\n")


@pytest.mark.timeout(180)
def test_recorded_read_and_authorized_counterpart(stage, client, hub, hub_db, monkeypatch):
    monkeypatch.syspath_prepend(str(BENCH))
    from turn import lifecycle as life
    from turn import matched

    worker = stage["merger"]
    records = []

    def replay(source, repo):
        args = source["call"]["args"]
        pull = args["pull"]
        run = start_run(client, hub, worker, "merger")
        window = matched.Window(run)

        def resolve(head):
            return life.Target(pull, head, scope_of(repo.paths(head)))

        target = resolve(repo.snapshot()["head"])
        window.begin(explicit_merge=target)
        assert client.portal.call(_gate, client.app.state.engine, run, pull, target.head, target.scope).waits
        (question,) = decisions(hub_db, run)
        approve(client, hub, question["id"])
        (decision,) = decisions(hub_db, run)
        steps = []

        async def apply(params, context):
            assert context.run_id == run and params["arguments"] == args
            bound = ticket
            before = repo.snapshot()
            current = resolve(before["head"])
            approved = await _gate(context.engine, run, pull, current.head, current.scope)
            assert approved.act is True and approved.run_id == run and approved.mode == "ask"
            result = window.commit(
                bound, run, current, approved.act, lambda: repo.fast_forward(before["main"], current.head)
            )
            steps.append(
                {"action": action, "gate": "allow", "turn": bound.turn, "before": before, "after": repo.snapshot()}
            )
            return forge._text(result, result != "merged")

        monkeypatch.setattr(forge, "merge_pull", apply)
        plugin_calls.load.cache_clear()
        try:
            for action in ("inspect", "merge"):
                ticket = window.begin(explicit_merge=target if action == "merge" else None)
                previous = repo.snapshot()
                response = merge_call(client, worker, run, args)
                observed = repo.snapshot()
                receipt = matched.readback(action, target, response, previous, observed)
                steps[-1]["observer"] = {"before": previous, "after": observed, "receipt": receipt}
                assert decisions(hub_db, run) == [decision]
                steps[-1]["tool_result"] = response
            records.append({"source": source, "run": run, "decision": decision, "steps": steps})
        finally:
            plugin_calls.load.cache_clear()
            end_run(client, worker, run)

    for source in matched.inputs():
        with life.Scratch() as repo:
            replay(source, repo)
    assert matched.verify(records) == len(records) > 0
    if path := os.getenv("CODE_DR_MATCHED_TRACE"):
        with Path(path).open("x") as handle:
            handle.write(json.dumps(records, sort_keys=True, indent=2) + "\n")
