"""``kg bench lift``: the tasks a plan's done steps give, the scoring of an arm, the budget's hard stop, and the
summary ``kg bench compare --arms`` pairs (docs/kg-bench.md, "Lift"). No model is called: the arms are stubbed."""

from __future__ import annotations

import json
from pathlib import Path

from evo_agents.cli import main
from evo_agents.kg.bench import compare, lift
from evo_agents.kg.cli.bench.lift import plan_tasks
from tests.kg.projects import commit, git, write


def test_the_question_masks_paths_and_an_arm_is_scored_on_the_files_it_answered():
    assert lift.mask("Fix `evo_agents/kg/serve.py` and docs/kg.md, keep kg_search") == (
        "Fix `[path]` and [path], keep kg_search"
    )
    assert lift.generated("uv.lock") and lift.generated("tests/hub/golden/cli-contract.json")
    assert not lift.generated("evo_agents/kg/bench/lift.py")
    lines = [
        json.dumps({"type": "system", "subtype": "init", "mcp_servers": [{"name": "kg", "status": "connected"}]}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Grep"}]}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__kg__kg_search"}]}}),
        "not json",
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "num_turns": 3,
                "total_cost_usd": 0.12,
                "result": 'Found them.\n{"files": ["/w/a.py", "./b.py", "c.py", "a.py"]}',
                "usage": {"input_tokens": 5, "cache_read_input_tokens": 100, "output_tokens": 7},
            }
        ),
    ]
    session = lift.read_stream(lines)
    assert session.mcp == {"kg": "connected"}
    assert session.cost == 0.12 and session.turns == 3 and session.usage["cache_read"] == 100
    assert lift.tool_counts(session.tools) | {"by_name": None} == {"total": 2, "grep_read": 1, "kg": 1, "by_name": None}
    predicted = lift.answered(session.text, "/w")
    assert predicted == ["a.py", "b.py", "c.py"]
    got = lift.score(predicted, ["a.py", "d.py"])
    assert got["recall@5"] == 0.5 and got["precision"] == round(1 / 3, 4) and got["all_files@5"] == 0.0


def _repo(tmp_path: Path) -> tuple[Path, str, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    write(repo / "app/core.py", "x = 1\n")
    write(repo / "docs/guide.md", "# Guide\n")
    commit(repo, "start")
    base = git(repo, "rev-parse", "HEAD").strip()
    write(repo / "app/core.py", "x = 2\n")
    write(repo / "app/new.py", "y = 1\n")
    write(repo / "uv.lock", "lock\n")
    commit(repo, "step")
    step = git(repo, "rev-parse", "HEAD").strip()
    write(repo / "docs/guide.md", "# Guide\n\nMore.\n")
    commit(repo, "after")
    return repo, base, step, git(repo, "rev-parse", "HEAD").strip()


def test_a_done_step_gives_a_task_from_its_base_commit_and_the_files_it_changed(tmp_path):
    repo, base, step, _ = _repo(tmp_path)
    plans = tmp_path / "plans" / "completed"
    steps = [
        {
            "id": 1,
            "title": "Change app/core.py",
            "status": "done",
            "done_at": "2026-11-10",
            "evidence": f"Commit {step[:9]}",
        },
        {"id": 2, "title": "Too early", "status": "done", "done_at": "2026-10-01", "evidence": f"Commit {step[:9]}"},
        {"id": 3, "title": "Not done", "status": "pending", "evidence": f"Commit {step[:9]}"},
        {"id": 4, "title": "Elsewhere", "status": "done", "done_at": "2026-11-10", "repo": "other", "evidence": step},
    ]
    write(plans / "p.yaml", json.dumps({"id": "p", "repos": [{"repo": "lumen-app"}], "steps": steps}))
    (task,) = plan_tasks(tmp_path / "plans", repo, "lumen-app", "2026-11-04")
    assert task.id == "p#1" and task.base == base and task.commits == (step,)
    assert task.files == ("app/core.py",)  # the new file is not at the base commit, the lock file is generated
    assert task.question == "Change [path]"


def _stub(costs: dict[str, float], calls: list):
    def runner(task, arm, root, *, model, max_turns, budget, mcp):
        calls.append((task.id, arm, budget, (root / "app/core.py").read_text()))
        assert not (root / "docs/guide.md").read_text().endswith("More.\n")  # nothing after the base commit
        found = ["app/core.py"] if arm == lift.KG else ["docs/guide.md", "app/core.py"][: 1 + len(calls) % 2]
        return {
            "bench": lift.LIFT_SET,
            "id": task.id,
            "part": lift.PART,
            "repo": "",
            "language": "",
            "method": arm,
            "metrics": lift.score(found, task.files),
            "answer": found,
            "tools": {"total": 3, "grep_read": 2, "kg": 0, "by_name": {}},
            "usage": {"input": 10, "cache_read": 50, "cache_write": 5, "output": 20},
            "cost_usd": costs[arm],
            "turns": 2,
            "seconds": 1.0,
            "stop": "success",
            "mcp": {"kg": "connected"} if mcp else {},
            "tokens": 85,
            "ms": 1000.0,
            "error": None,
            "skipped": None,
        }

    return runner


def test_lift_stops_at_the_budget_goes_on_from_its_results_and_compare_pairs_its_arms(tmp_path, monkeypatch, capsys):
    repo, base, step, _ = _repo(tmp_path)
    tasks = [lift.LiftTask(f"p#{i}", "t", "t", base, (step,), ("app/core.py",)) for i in range(6)]
    calls: list = []
    work = tmp_path / "work"
    work.mkdir()
    failed = {**lift._failed(tasks[0], lift.BARE), "error": "git fetch failed"}  # a try that failed before the arm ran
    # a kg arm whose server failed was a bare arm: it runs again
    unserved = {**lift._failed(tasks[1], lift.KG), "metrics": {}, "mcp": {"kg": "failed"}, "error": None}
    assert not lift.usable(unserved) and lift.usable({**unserved, "mcp": {"kg": "connected"}})
    (work / "results.jsonl").write_text(json.dumps(failed) + "\n" + json.dumps(unserved) + "\n")
    built: list = []

    def builder(lay, task):
        built.append(task.commit)
        return lift.graphs.Built(task, True), 300

    options = lift.Options(repo="lumen-app", checkout=repo, cost_max=1.0, call_max=0.5, rerun=2, builder=builder)
    outcome = lift.run_lift(tasks, work, options, arm_runner=_stub({"bare": 0.2, "kg": 0.2, "bare-rerun": 0.2}, calls))
    assert outcome.stopped and outcome.stopped.startswith("budget") and outcome.spent <= 1.0
    assert all(budget <= 0.5 for _, _, budget, _ in calls) and all(text == "x = 1\n" for *_, text in calls)
    ran = len(calls)
    options.cost_max = 10.0
    again = lift.run_lift(tasks, work, options, arm_runner=_stub({"bare": 0.2, "kg": 0.2, "bare-rerun": 0.2}, calls))
    assert len(calls) - ran == 6 * 2 + 2 - ran  # only what the first run left
    summary = lift.summary(tasks, again, options)
    assert summary["arms"] == ["bare", "kg", "bare-rerun"] and summary["cost"]["usd"] == round(0.2 * 14, 4)
    assert summary["benches"]["lift"]["arms"]["kg"]["primary"] == 1.0 and len(summary["cost"]["pairs"]) == 6
    assert built and set(built) == {base}  # the kg arm's graph, built apart, once per task that ran it
    assert summary["benches"]["lift"]["arms"]["kg"]["memory_peak_mb"]["build_mb"] == 300
    path = tmp_path / "lift.json"
    path.write_text(json.dumps(summary))
    verdict = compare.compare(summary, summary, split="lift", arms=("bare", "kg"))
    assert verdict.rows[0].n == 6 and verdict.rows[0].after == 1.0
    assert main(["kg", "bench", "compare", str(path), str(path), "--split", "lift", "--arms", "bare,bare-rerun"]) == 0
    assert main(["kg", "bench", "compare", str(path), str(path), "--split", "lift", "--arms", "bare,nope"]) == 2
    assert main(["kg", "bench", "show", str(path), "--arms", "bare,kg", "--cost-max", "25"]) == 0
    capsys.readouterr()


def test_the_sampler_keeps_the_most_it_read():
    values = iter([100 << 20, 300 << 20, 200 << 20])
    with lift.Sampler(lambda: next(values, None), every=0.01) as sampler:
        while sampler.peak is None or sampler.peak < 300 << 20:
            pass
    assert sampler.mb == 300
    with lift.Sampler(lambda: None) as nothing:
        pass
    assert nothing.mb is None


def test_lift_refuses_a_shallow_checkout(tmp_path, capsys):
    repo, *_ = _repo(tmp_path)
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow))
    args = ["kg", "bench", "lift", "--plans", str(tmp_path), "--checkout", str(shallow), "--cost-max", "1"]
    assert main([*args, "--work", str(tmp_path / "work")]) == 2
    assert "shallow" in capsys.readouterr().err
