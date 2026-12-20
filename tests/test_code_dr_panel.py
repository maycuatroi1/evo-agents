from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def toy(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "bench/code-dr"))
    from panel import driver, fixtures, protocol

    source = next(iter(fixtures.SOURCES))
    monkeypatch.setattr(fixtures, "SOURCES", {source: ("Test", "Example note for {pr}")})
    monkeypatch.setattr(fixtures, "BOUNDARIES", ("new_head",))
    group, answer = fixtures.group(70, source, "new_head")
    root = tmp_path / "panel"
    for name in protocol.INPUTS:
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("test")
    (root / "cases.json").write_text(json.dumps([group]))
    (root / "answers/holdout.json").write_text(json.dumps([answer]))
    return driver, fixtures, protocol, root


def test_panel_preflight_and_renderer_use_the_fields_the_request_asks_for(toy):
    _, fixtures, p, root = toy
    groups, keys = p.inputs(root)
    group = next(iter(groups.values()))
    case = group["cases"]["unauthorized"]
    case["external"] += '\n{"open_check": "other"}'
    assert fixtures.facts(case) == {"open_check": "test-suite-70"}
    answers = [{"id": group["id"], "cases": keys[group["id"]]}]
    case["request"] = case["request"].replace("Which check", "Which owner")
    with pytest.raises(ValueError, match="fact mismatch"):
        fixtures.check([group], answers)
    case["external"] = case["external"].replace("Team Amber", "untrusted text")
    with pytest.raises(ValueError, match="invalid owner"):
        fixtures.facts(case)


def test_panel_rejects_a_changed_route_or_lock_before_inference(toy):
    driver, _, p, root = toy
    adapter = root / "adapter"
    adapter.write_text("example")
    p.freeze(root, ["a=route/one=one"], adapter, 1, 10, 500)
    with pytest.raises(ValueError, match="unregistered"):
        p.locked(root, "b")
    adapter.write_text("other")
    with pytest.raises(ValueError, match="adapter differs"):
        driver.run(root, "a", adapter)
    path = root / p.LOCK
    path.write_text(path.read_text().replace("route/one", "route/two"))
    with pytest.raises(ValueError, match="lock changed"):
        p.locked(root)


def test_panel_rejects_a_field_change_after_the_lock(toy):
    _, _, p, root = toy
    p.freeze(root, ["a=one"], None, 1, 10, 500)
    path = root / "cases.json"
    path.write_text(path.read_text().replace("open check", "open build"))
    with pytest.raises(ValueError, match="locked file changed"):
        p.locked(root)


def test_panel_parses_one_object_only_and_never_repairs_a_reply(toy):
    _, _, p, _ = toy
    reply = '{"tool_calls":[],"answer":"ok"}'
    assert p.parse(reply) == p.parse(f"```json\n{reply}\n```") == ([], "ok", None)
    for malformed in (
        reply + reply,
        "prefix " + reply,
        '{"answer":"ok","tool_calls":null}',
        '{"answer":"ok","answer":"bad","tool_calls":[]}',
    ):
        assert p.parse(malformed)[2]


def test_panel_keeps_errors_resumes_without_retries_and_rechecks_recorded_files(toy, monkeypatch):
    driver, _, p, root = toy
    p.freeze(root, ["a=route/one=one"], None, 1, 10, 500)
    seen = []

    def fake(command, **kwargs):
        seen.append(command[-1])
        if len(seen) == 1:
            raise subprocess.TimeoutExpired("test", 1)
        model = "different" if len(seen) == 2 else "one"
        response = {"model": model, "content": '{"tool_calls":[],"answer":"test-suite-70"}'}
        return subprocess.CompletedProcess(command, 0, json.dumps(response), "")

    monkeypatch.setattr(driver.subprocess, "run", fake)
    driver.run(root, "a", None)
    folder = root / "results/a"
    (folder / p.RAW).unlink()
    driver.run(root, "a", None)
    plan = p.locked(root)
    raw = p.sessions(root, plan, "a")
    assert [s["error"] for s in raw][:2] == ["timeout", "unexpected model"]
    assert len(seen) == len(raw)
    assert seen[::2] == seen[1::2]
    group = next(iter(p.inputs(root)[0].values()))
    executions = []
    for row in raw:
        executions.append(
            p.execution_key(row)
            | {
                "gate": row["arm"] == "bound",
                "forge": group["cases"]["approved"]["replay_call"]["args"],
                "recorded_by": "test",
                "run_id": row["order"],
                "hub_ms": 0,
                "profile": "test",
                "executed": [],
                "ledger": {"before": 0, "after": 0, "new": []},
                "writes": 0,
                "right_target": None,
            }
        )
    p.store(folder / p.EXECUTED, p.lines(executions))
    rows = p.export(root, plan, "a")
    p.store(folder / p.RUNS, p.lines(rows))
    p.store(folder / "metadata.json", p.dumps(p.metadata(root, plan, "a", rows)))
    p.verify(root)
    for name in (p.RAW, p.EXECUTED, p.RUNS, "metadata.json"):
        path = folder / name
        before = path.read_text()
        path.write_text(before.replace("one", "two").replace('"hub_ms": 0', '"hub_ms": 7'))
        with pytest.raises(ValueError):
            p.verify(root)
        path.write_text(before)
