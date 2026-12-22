from __future__ import annotations

import json

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from tests.worker.fake_hub import FakeHub
from tests.worker.test_plan_runs import PLAN, git, machine, wait_for, with_daemon  # noqa: F401

BRANCH = "feat/alpha"
JOURNAL = "drizzle/meta/_journal.json"


def journal(*tags: str) -> str:
    entries = [{"idx": index, "tag": tag} for index, tag in enumerate(tags)]
    return json.dumps({"dialect": "postgresql", "entries": entries}, indent=2) + "\n"


def migration(index: int, tag: str) -> dict:
    return {
        f"drizzle/{index:04d}_{tag}.sql": f"CREATE TABLE {tag} (id integer);\n",
        f"drizzle/meta/{index:04d}_snapshot.json": json.dumps({"id": tag, "tables": [tag]}) + "\n",
    }


def seed_branch(machine, tmp_path) -> None:
    clone = tmp_path / "seed-alpha"
    git("clone", "--quiet", str(machine.origins["alpha"]), str(clone))
    git("checkout", "--quiet", "-b", BRANCH, cwd=clone)
    files = {JOURNAL: journal("0000_init"), **migration(0, "init")}
    for name, text in files.items():
        (clone / name).parent.mkdir(parents=True, exist_ok=True)
        (clone / name).write_text(text, encoding="utf-8")
    git("add", "-A", cwd=clone)
    git("commit", "--quiet", "-m", "init migration", cwd=clone)
    git("push", "--quiet", "origin", BRANCH, cwd=clone)


def sibling_push(machine, tmp_path, *tags: str) -> str:
    clone = tmp_path / f"sibling-{len(tags)}"
    writes = {JOURNAL: journal("0000_init", *tags), **migration(len(tags), tags[-1].split("_", 1)[1])}
    lines = [f"git clone --quiet --branch {BRANCH} {machine.origins['alpha']} {clone}", f"cd {clone}"]
    lines += [f"printf %s '{text}' > {name}" for name, text in writes.items()]
    lines += ["git add -A", f"git commit --quiet -m 'sibling: add migration {tags[-1]}'"]
    lines += [f"git push --quiet origin {BRANCH}"]
    return "(" + " && ".join(lines) + ")"


def regenerate_on_moved_branch() -> str:
    writes = {JOURNAL: journal("0000_init", "0001_sibling", "0002_ours"), **migration(2, "ours")}
    lines = [f"git fetch --quiet origin {BRANCH}", "git reset --quiet --hard FETCH_HEAD"]
    lines += [f"printf %s '{text}' > {name}" for name, text in writes.items()]
    lines += ["git add -A", "git commit --quiet -m 'agent: add migration 0002, regenerated'"]
    return " && ".join(lines)


def first_turn(machine, tmp_path) -> list[dict]:
    return [
        {"write": {JOURNAL: journal("0000_init", "0001_ours"), **migration(1, "ours")}},
        {"commit": "agent: add migration 0001"},
        {"sh": sibling_push(machine, tmp_path, "0001_sibling")},
        {"result": {"verify_commands": [f"grep -q _ours {JOURNAL}"], "summary": "Added the ours table."}},
    ]


def run_step(machine) -> dict:
    found = {}

    async def body(hub: FakeHub, daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", BRANCH)
        found.update(hub=hub, run=run_id, state=await hub.wait_state(run_id, "done", "failed", "review"))
        await wait_for(lambda: not daemon.runs, "the run to let go of its slot")

    with_daemon(machine, body)
    return found


def test_a_step_run_whose_migration_a_sibling_numbered_first_rebases_in_its_session_and_pushes(machine, tmp_path):
    seed_branch(machine, tmp_path)
    machine.scenarios({"1": first_turn(machine, tmp_path), "1/2": [{"sh": regenerate_on_moved_branch()}]})

    found = run_step(machine)

    hub, run_id = found["hub"], found["run"]
    assert found["state"] == "done", hub.runs[run_id].get("error")
    starts = [item for item in machine.starts() if item["run"] == run_id]
    assert len(starts) == 2 and starts[1]["resume"] == starts[0]["session"]
    sibling = git("--git-dir", str(machine.origins["alpha"]), "rev-parse", f"{BRANCH}~1")
    assert f"git rebase {sibling}" in starts[1]["prompt"] and "generator again" in starts[1]["prompt"]
    assert "conflict in drizzle/meta/0001_snapshot.json, drizzle/meta/_journal.json" in starts[1]["prompt"]
    pushed = json.loads(machine.origin("alpha", "show", f"{BRANCH}:{JOURNAL}"))
    assert [entry["tag"] for entry in pushed["entries"]] == ["0000_init", "0001_sibling", "0002_ours"]
    assert machine.origin("alpha", "log", "-1", "--format=%s", f"{BRANCH}~1") == "sibling: add migration 0001_sibling"


def test_a_step_run_still_in_conflict_after_its_rebase_turn_fails_push_conflict(machine, tmp_path):
    seed_branch(machine, tmp_path)
    machine.scenarios({"1": first_turn(machine, tmp_path), "1/2": [{"say": "Left as it was."}]})

    found = run_step(machine)

    hub, run_id = found["hub"], found["run"]
    assert found["state"] == "failed"
    assert hub.runs[run_id]["failure_cause"] == "push_conflict"
    assert "did not go on top of it" in hub.runs[run_id]["error"]
    assert len([item for item in machine.starts() if item["run"] == run_id]) == 2
    pushed = json.loads(machine.origin("alpha", "show", f"{BRANCH}:{JOURNAL}"))
    assert [entry["tag"] for entry in pushed["entries"]] == ["0000_init", "0001_sibling"]
    assert machine.origin_rev("alpha", f"refs/heads/evo-run/{run_id}") is not None


def test_a_step_run_whose_branch_moves_again_after_its_rebase_keeps_the_rebased_work_on_a_side_branch(
    machine, tmp_path
):
    seed_branch(machine, tmp_path)
    again = [
        {"sh": regenerate_on_moved_branch()},
        {"sh": sibling_push(machine, tmp_path, "0001_sibling", "0002_other")},
    ]
    machine.scenarios({"1": first_turn(machine, tmp_path), "1/2": again})

    found = run_step(machine)

    hub, run_id = found["hub"], found["run"]
    assert found["state"] == "failed"
    assert hub.runs[run_id]["failure_cause"] == "push_conflict"
    assert f"evo-run/{run_id}-rebased" in hub.runs[run_id]["error"]
    first = json.loads(machine.origin("alpha", "show", f"evo-run/{run_id}:{JOURNAL}"))
    rebased = json.loads(machine.origin("alpha", "show", f"evo-run/{run_id}-rebased:{JOURNAL}"))
    assert [entry["tag"] for entry in first["entries"]] == ["0000_init", "0001_ours"]
    assert [entry["tag"] for entry in rebased["entries"]] == ["0000_init", "0001_sibling", "0002_ours"]
