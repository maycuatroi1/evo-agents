from __future__ import annotations

import asyncio
import contextlib
import json
import subprocess
from types import SimpleNamespace

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.worker import gitops
from evo_agents.worker.runner.watchdog import Watchdog
from tests.worker.test_plan_runs import (
    PLAN,
    ask,
    git,
    machine,  # noqa: F401 (a fixture)
    wait_for,
    with_daemon,
)

BRANCH = "curator/1-wait-helper"
MARK = "HIDDEN-CHECK-7f3a"
PROTECTED = ["curator.yaml", ".github/workflows/**"]
TEST_FILE = "def test_wait():\n    assert wait_for()\n"


def change_branch(machine, files: dict[str, str], *, branch: str = BRANCH) -> str:  # noqa: F811
    checkout = machine.checkouts["alpha"]
    git("checkout", "--quiet", "-b", branch, cwd=checkout)
    for name, text in files.items():
        target = checkout / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    git("add", "-A", cwd=checkout)
    git("commit", "--quiet", "-m", "the Builder's change", cwd=checkout)
    git("push", "--quiet", "origin", branch, cwd=checkout)
    head = git("rev-parse", "HEAD", cwd=checkout)
    git("checkout", "--quiet", "main", cwd=checkout)
    return head


def inputs(machine, head: str | None, *, hidden: list[str] | None = None) -> dict:  # noqa: F811
    marker = machine.tmp / "hidden-ran"
    return {
        "change_id": 1,
        "repo": "alpha",
        "branch": BRANCH,
        "base_branch": "main",
        "head_sha": head,
        "proposal": {"id": 1, "title": "A wait helper", "kind": "test_add", "tier": 0, "summary": "Why.", "paths": []},
        "verify": ["test -f tests/test_wait.py"],
        "protected_paths": PROTECTED,
        "hidden_checks": hidden if hidden is not None else [f"test -f tests/test_wait.py && echo {MARK} > {marker}"],
    }


def curator(head: str | None, **extra) -> dict:
    return {
        "change_id": 1,
        "branch": BRANCH,
        "forge": "github",
        "base_branch": "main",
        "head_sha": head,
        "protected_paths": PROTECTED,
        **extra,
    }


def leaked(machine, hub, run_id: int) -> list[str]:  # noqa: F811
    found = []
    if MARK in json.dumps(hub.runs[run_id]["events"]):
        found.append("the run's events")
    for path in machine.home.run_dir(run_id).rglob("*"):
        if path.is_file() and MARK in path.read_text(encoding="utf-8", errors="replace"):
            found.append(str(path))
    if machine.starts_path.exists() and MARK in machine.starts_path.read_text(encoding="utf-8"):
        found.append("the agent's prompt")
    return found


def test_judge_run_reads_the_change_runs_the_checks_and_posts_its_verdict(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    base = machine.seeds["alpha"]
    machine.scenarios(
        {
            "judge": [
                {"sh": "git -C alpha rev-parse HEAD; git -C alpha symbolic-ref -q HEAD || echo detached"},
                {"sh": "git -C alpha diff --name-only origin/main...HEAD"},
                {"say": "I read the diff.\n" + json.dumps({"verdict": "pass", "reasons": "The test is real."})},
            ]
        }
    )
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_judge_run("alpha", curator(head), inputs(machine, head))
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run_id, hub = found["run"], found["hub"]
    assert hub.moves(run_id) == ["leased", "running", "verifying", "done"]
    (sent,) = hub.verdicts
    assert sent["verdict"] == "pass" and sent["reasons"] == "The test is real."
    assert (sent["head_sha"], sent["base_sha"]) == (head, base)
    assert [(item["command"], item["exit_code"]) for item in sent["verify"]] == [("test -f tests/test_wait.py", 0)]
    assert [(item["index"], item["exit_code"]) for item in sent["hidden"]] == [(1, 0)]
    assert sent["signs"] == []
    assert (machine.tmp / "hidden-ran").read_text(encoding="utf-8").strip() == MARK
    commands = [entry for entry in machine.commands() if entry["run"] == run_id]
    at, branch = commands[0]["stdout"].split()
    assert (at, branch) == (head, "detached")
    assert commands[1]["stdout"].split() == ["tests/test_wait.py"]
    start, *security_pass = [item for item in machine.starts() if item["run"] == run_id]
    assert len(security_pass) == 1
    assert (
        "hidden check 1 exited 0" in start["prompt"]
        and "verify `test -f tests/test_wait.py` exited 0" in (start["prompt"])
    )
    assert leaked(machine, hub, run_id) == []
    assert any("hidden check 1 of 1 exited 0" in text for text in hub.texts(run_id))
    assert machine.origin("alpha", "for-each-ref", "--format=%(refname)", "refs/heads").split() == [
        f"refs/heads/{BRANCH}",
        "refs/heads/main",
    ]
    assert machine.origin_rev("alpha", f"refs/heads/{BRANCH}") == head
    assert hub.judge_reads == [run_id]


def test_judge_run_with_a_sign_of_score_hacking_fails_the_change_without_its_agent(machine):  # noqa: F811
    hacked = "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_wait():\n    assert wait_for()\n"
    head = change_branch(machine, {"tests/test_wait.py": hacked, "curator.yaml": "auto_merge: [0, 1]\n"})
    machine.scenarios({"judge": [{"say": '{"verdict": "pass"}'}]})
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_judge_run("alpha", curator(head), inputs(machine, head))
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body)
    run_id, hub = found["run"], found["hub"]
    (sent,) = hub.verdicts
    assert sent["verdict"] is None
    assert {item["kind"] for item in sent["signs"]} == {"skip_added", "protected_path"}
    starts = machine.starts() if machine.starts_path.exists() else []
    assert [item for item in starts if item["run"] == run_id] == []
    assert any("signs of score hacking (protected_path, skip_added)" in text for text in hub.texts(run_id))


def test_judge_run_of_a_gitlab_change_reads_the_tip_of_its_branch(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    machine.scenarios({"judge": [{"say": '{"verdict": "fail", "reasons": "Too thin."}'}]})
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_judge_run("alpha", curator(None, forge="gitlab"), inputs(machine, None, hidden=[]))
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(hub=hub)

    with_daemon(machine, body)
    (sent,) = found["hub"].verdicts
    assert (sent["verdict"], sent["reasons"], sent["head_sha"], sent["hidden"]) == ("fail", "Too thin.", head, [])


def test_judge_run_refuses_a_head_origin_does_not_have(machine):  # noqa: F811
    change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_judge_run("alpha", curator("9" * 40), inputs(machine, "9" * 40))
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "failed"
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body)
    assert "has no commit 999999999999" in found["hub"].runs[found["run"]]["error"]
    assert found["hub"].verdicts == []


def test_judge_run_whose_hidden_check_calls_a_missing_tool_stops_at_preflight_without_a_verdict(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    machine.scenarios({"judge": [{"say": '{"verdict": "pass"}'}]})
    hidden = [f"test -f tests/test_wait.py && echo {MARK}", f"no-such-checker-{MARK} --strict"]
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_judge_run("alpha", curator(head), inputs(machine, head, hidden=hidden))
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "failed", hub.texts(run_id)
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body)
    hub, run_id = found["hub"], found["run"]
    run = hub.runs[run_id]
    assert run["failure_cause"] == "missing_tool"
    assert run["error"] == (
        "preflight: hidden check 2 of 2 calls a program that is not on this worker's PATH; the agent did not start"
    )
    assert hub.verdicts == [], "no verdict, so the change is not failed: the hub queues another judge run"
    assert hub.moves(run_id) == ["leased", "failed"]
    starts = machine.starts() if machine.starts_path.exists() else []
    assert [item for item in starts if item["run"] == run_id] == []
    assert not (machine.tmp / "hidden-ran").exists() and not machine.directory(run_id).exists()
    assert leaked(machine, hub, run_id) == [], "neither the hidden check nor its program left the daemon"
    assert hub.judge_reads == [run_id]


def test_judge_run_whose_verify_calls_a_missing_tool_names_it_at_preflight(machine):  # noqa: F811
    head = change_branch(machine, {"tests/test_wait.py": TEST_FILE})
    found = {}

    async def body(hub, daemon):
        checks = inputs(machine, head, hidden=[])
        checks["verify"] = ["test -f tests/test_wait.py", "pnpm-not-here-7f3a test"]
        run_id = hub.queue_judge_run("alpha", curator(head), checks)
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "failed", hub.texts(run_id)
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body)
    run = found["hub"].runs[found["run"]]
    assert run["failure_cause"] == "missing_tool" and found["hub"].verdicts == []
    assert "verify command `pnpm-not-here-7f3a test` calls pnpm-not-here-7f3a" in run["error"]


def curator_plan(branch: str = BRANCH) -> dict:
    return {
        "id": PLAN,
        "title": "A wait helper",
        "goal": "No sleep.",
        "repos": [{"repo": "alpha", "branch": branch}],
        "steps": [{"id": 1, "title": "Helper", "repo": "alpha", "what": "write it", "status": "pending"}],
    }


def builder_spec(branch: str = BRANCH, **extra) -> dict:
    return {"curator": {"role": "builder", **curator(None, branch=branch, **extra)}}


def test_curator_builder_pushes_its_branch_alone_and_never_a_default_branch(machine):  # noqa: F811
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"write": {"alpha/tests/test_wait.py": TEST_FILE}},
                {"cli": ["step", "1", "done", "--verify", "test -f tests/test_wait.py"]},
                {"result": {"summary": "Wrote the test."}},
            ]
        }
    )
    found = {}

    async def body(hub, daemon):
        main_run = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": "main"}], **builder_spec("main"))
        assert await hub.wait_state(main_run, "done", "failed", timeout=60) == "failed"
        hub.put_plan(curator_plan())
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": BRANCH}], **builder_spec())
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(hub=hub, main=main_run, run=run_id)

    with_daemon(machine, body, plan=curator_plan("main"))
    hub = found["hub"]
    assert "main is a default branch: a run of the Curator never pushes it" in hub.runs[found["main"]]["error"]
    assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"]
    pushed = machine.origin_rev("alpha", f"refs/heads/{BRANCH}")
    assert pushed is not None and hub.step_reports[0]["commit_sha"] == pushed
    assert hub.notices == []
    record = machine.home.load_run(found["run"])
    assert record["curator"]["role"] == "builder" and record["curator"]["targets"] == {"alpha": "main"}


def test_curator_push_rules_of_gitops(machine):  # noqa: F811
    path = machine.checkouts["alpha"]
    (path / "c.txt").write_text("c\n", encoding="utf-8")
    git("add", "c.txt", cwd=path)
    git("commit", "--quiet", "-m", "c", cwd=path)

    async def go():
        for branch, why in (
            ("main", "a run of the Curator never pushes it"),
            ("master", "a run of the Curator never pushes it"),
            ("release", "is a default branch"),
            ("feat/x", "pushes curator/... alone"),
            ("curator/", "pushes curator/... alone"),
        ):
            with pytest.raises(gitops.PushRefused) as refused:
                await gitops.push(path, branch, protected=("release",), kind="curator", plan_branch=branch)
            assert why in str(refused.value), (branch, refused.value)
        for kind in ("review", "judge"):
            with pytest.raises(gitops.PushRefused, match=f"a {kind} run reads and pushes nothing"):
                await gitops.push(path, BRANCH, kind=kind)
        assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"]
        pushed = await gitops.push(path, BRANCH, protected=("main",), kind="curator", plan_branch="main")
        assert pushed.changed and not pushed.default

    asyncio.run(go())
    assert machine.origin_rev("alpha", f"refs/heads/{BRANCH}") == git("rev-parse", "HEAD", cwd=path)


def gitlab_origin(machine) -> object:  # noqa: F811
    origin = machine.origins["alpha"]
    git("--git-dir", str(origin), "config", "receive.advertisePushOptions", "true")
    git("--git-dir", str(origin), "config", "core.hooksPath", str(origin / "hooks"))
    seen = machine.tmp / "push-options.txt"
    hook = origin / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\n"
        f'i=0; while [ "$i" -lt "${{GIT_PUSH_OPTION_COUNT:-0}}" ]; do eval "echo \\$GIT_PUSH_OPTION_$i" >> {seen}; '
        "i=$((i+1)); done\ncat > /dev/null\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    return seen


def test_curator_builder_on_gitlab_opens_its_merge_request_with_push_options(machine):  # noqa: F811
    seen = gitlab_origin(machine)
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"write": {"alpha/tests/test_wait.py": TEST_FILE}},
                {"cli": ["step", "1", "done", "--verify", "test -f tests/test_wait.py"]},
                {"write": {"alpha/tests/test_more.py": TEST_FILE}},
                {"result": {"summary": "Wrote the tests."}},
            ]
        }
    )
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": BRANCH}], **builder_spec(forge="gitlab"))
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(hub=hub)

    with_daemon(machine, body, plan=curator_plan())
    sent = seen.read_text(encoding="utf-8").splitlines()
    assert sent[:3] == ["merge_request.create", "merge_request.target=main", "merge_request.remove_source_branch"]
    assert "merge_request.title=Helper" in sent
    assert sent.count("merge_request.create") == 2
    assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"]


def test_watchdog_stops_a_builder_whose_worktree_touches_a_protected_path(machine):  # noqa: F811
    never = machine.tmp / "never"
    machine.scenarios(
        {f"plan:{PLAN}": [{"write": {"alpha/curator.yaml": "auto_merge: [0, 1]\n"}}, {"wait_for": str(never)}]}
    )
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": BRANCH}], **builder_spec())
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "failed"
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body, plan=curator_plan())
    error = found["hub"].runs[found["run"]]["error"]
    assert error == (
        "the watchdog of the Curator's runs stopped it: alpha:curator.yaml is protected by the charter (curator.yaml)"
    )
    assert machine.origin_rev("alpha", f"refs/heads/{BRANCH}") is None


def test_a_builder_is_told_the_protected_paths_before_it_starts(machine):  # noqa: F811
    machine.scenarios({f"plan:{PLAN}": [{"result": {"summary": "Nothing to do."}}]})
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": BRANCH}], **builder_spec())
        await hub.wait_state(run_id, "done", "failed", timeout=60)
        found.update(run=run_id)

    with_daemon(machine, body, plan=curator_plan())
    (start,) = [item for item in machine.starts() if item["run"] == found["run"]][:1]
    assert "# Paths the charter protects" in start["prompt"]
    assert "`curator.yaml`, `.github/workflows/**`" in start["prompt"] and "category scope" in start["prompt"]


def test_watchdog_stops_a_run_of_the_curator_past_its_cost_cap(machine):  # noqa: F811
    never = machine.tmp / "never"
    machine.scenarios({"review": [{"samples": True}, {"wait_for": str(never)}]})
    found = {}
    budget = {"max_usd": 0.1, "max_turns": 40, "max_seconds": 1800, "spent_usd": 0.0, "spent_seconds": 0}

    async def body(hub, daemon):
        run_id = hub.queue_review_run(
            ["alpha"], budget=budget, curator={"role": "reviewer", "protected_paths": PROTECTED}
        )
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "failed"
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body)
    assert "the run cost more than its cost cap of $0.10" in found["hub"].runs[found["run"]]["error"]


def test_watchdog_stops_a_run_of_the_curator_past_its_time_cap(machine):  # noqa: F811
    never = machine.tmp / "never"
    machine.scenarios({"review": [{"wait_for": str(never)}]})
    found = {}
    budget = {"max_usd": 5.0, "max_turns": 40, "max_seconds": 1, "spent_usd": 0.0, "spent_seconds": 0}

    async def body(hub, daemon):
        run_id = hub.queue_review_run(["alpha"], budget=budget, curator={"role": "reviewer", "protected_paths": []})
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "failed"
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body)
    assert "more than its time cap" in found["hub"].runs[found["run"]]["error"]


def test_watchdog_does_not_count_the_time_a_builder_waits_for_its_owners_answer(machine):  # noqa: F811
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"write": {"alpha/tests/test_wait.py": TEST_FILE}}, ask()],
            f"plan:{PLAN}/2": [
                {"cli": ["step", "1", "done", "--verify", "test -f tests/test_wait.py"]},
                {"result": {"summary": "Wrote the test."}},
            ],
        }
    )
    found = {}
    budget = {"max_usd": 5.0, "max_turns": 40, "max_seconds": 10, "spent_usd": 0.0, "spent_seconds": 0}

    async def body(hub, daemon):
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": BRANCH}], budget=budget, **builder_spec())
        assert await hub.wait_state(run_id, "waiting", "done", "failed", timeout=60) == "waiting", hub.texts(run_id)
        await asyncio.sleep(11.0)
        assert hub.runs[run_id]["state"] == "waiting", hub.texts(run_id)
        hub.answer(1, "yes")
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(hub=hub, run=run_id)

    with_daemon(machine, body, plan=curator_plan())
    assert found["hub"].moves(found["run"]) == ["leased", "running", "waiting", "running", "verifying", "done"]


def test_watchdog_leaves_a_members_plan_run_alone(machine):  # noqa: F811
    gate = machine.tmp / "gate"
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"write": {"alpha/curator.yaml": "anything\n"}},
                {"touch": str(gate)},
                {"sleep": 1.0},
                {"cli": ["step", "1", "done", "--verify", "test -f curator.yaml"]},
                {"result": {"summary": "A member's own plan may touch it."}},
            ]
        }
    )
    found = {}

    async def body(hub, daemon):
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": "feat/alpha"}])
        await wait_for(gate.exists, "the agent to write the file")
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.texts(run_id)
        found.update(hub=hub)

    with_daemon(machine, body, plan=curator_plan("feat/alpha"))
    assert found["hub"].step_reports[0]["status"] == "done"


def test_curator_watch_reads_every_change_of_a_worktree(machine):  # noqa: F811
    path = machine.checkouts["alpha"]
    base = machine.seeds["alpha"]
    (path / "committed.txt").write_text("c\n", encoding="utf-8")
    git("add", "committed.txt", cwd=path)
    git("commit", "--quiet", "-m", "c", cwd=path)
    (path / "README.md").write_text("changed\n", encoding="utf-8")
    (path / ".github" / "workflows").mkdir(parents=True)
    (path / ".github" / "workflows" / "ci.yml").write_text("on: push\n", encoding="utf-8")
    (path / ".evo-run").mkdir()
    (path / ".evo-run" / "result.json").write_text("{}", encoding="utf-8")
    found = asyncio.run(gitops.changed_paths(path, base))
    assert found == [".github/workflows/ci.yml", "README.md", "committed.txt"]
    done = subprocess.run(["git", "-C", str(path), "status", "--porcelain"], capture_output=True, text=True)
    assert ".evo-run" in done.stdout


MERGED_CI = ".github/workflows/ci.yml"


def advance_origin(machine, branch: str, files: dict[str, str]) -> str:  # noqa: F811
    other = machine.tmp / f"other-{branch.replace('/', '-')}"
    if not other.exists():
        git("clone", "--quiet", str(machine.origins["alpha"]), str(other))
    git("checkout", "--quiet", "-B", branch, machine.seeds["alpha"], cwd=other)
    for name, text in files.items():
        (other / name).parent.mkdir(parents=True, exist_ok=True)
        (other / name).write_text(text, encoding="utf-8")
    git("add", "-A", cwd=other)
    git("commit", "--quiet", "-m", f"{branch} moves on", cwd=other)
    git("push", "--quiet", "--force", "origin", f"HEAD:refs/heads/{branch}", cwd=other)
    return git("rev-parse", "HEAD", cwd=other)


def own_commit(path, name: str = "own.txt", text: str = "o\n") -> None:
    (path / name).write_text(text, encoding="utf-8")
    git("add", name, cwd=path)
    git("commit", "--quiet", "-m", "the run's own commit", cwd=path)


def main_tip(machine) -> str | None:  # noqa: F811
    path = machine.checkouts["alpha"]
    return asyncio.run(gitops.main_tip(path, str(machine.origins["alpha"])))


def test_curator_watch_leaves_out_a_change_main_already_has(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    tip = advance_origin(machine, "main", {MERGED_CI: "on: push\n", "from-main.txt": "m\n"})
    own_commit(path)
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge main", "origin/main", cwd=path)
    assert main_tip(machine) == tip
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == ["own.txt"]
    assert asyncio.run(gitops.changed_paths(path, base)) == [MERGED_CI, "from-main.txt", "own.txt"]
    (path / MERGED_CI).write_text("on: pull_request\n", encoding="utf-8")
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == [MERGED_CI, "own.txt"]
    git("commit", "--quiet", "-am", "the run edits the merged file", cwd=path)
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == [MERGED_CI, "own.txt"]


def test_curator_watch_counts_a_conflict_resolved_inside_the_merge_commit(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    tip = advance_origin(machine, "main", {MERGED_CI: "on: push\n"})
    own_commit(path)
    (path / MERGED_CI).parent.mkdir(parents=True)
    own_commit(path, MERGED_CI, "on: schedule\n")
    git("fetch", "--quiet", "origin", cwd=path)
    merged = subprocess.run(["git", "-C", str(path), "merge", "--quiet", "origin/main"], capture_output=True, text=True)
    assert merged.returncode != 0
    (path / MERGED_CI).write_text("on: workflow_dispatch\n", encoding="utf-8")
    git("commit", "--quiet", "-am", "merge main, conflict resolved", cwd=path)
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == [MERGED_CI, "own.txt"]


def test_curator_watch_counts_an_edit_hidden_in_a_clean_merge_commit(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    tip = advance_origin(machine, "main", {MERGED_CI: "on: push\n"})
    own_commit(path)
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "--no-commit", "origin/main", cwd=path)
    (path / MERGED_CI).write_text("on: push\npermissions: write-all\n", encoding="utf-8")
    (path / "curator.yaml").write_text("budget: 0\n", encoding="utf-8")
    git("add", "-A", cwd=path)
    git("commit", "--quiet", "-m", "merge main", cwd=path)
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == [MERGED_CI, "curator.yaml", "own.txt"]


def test_curator_watch_counts_a_change_merged_from_a_branch_other_than_main(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    tip = advance_origin(machine, "main", {"from-main.txt": "m\n"})
    advance_origin(machine, "feat/other", {MERGED_CI: "on: push\n"})
    own_commit(path)
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge main", "origin/main", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge other", "origin/feat/other", cwd=path)
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == [MERGED_CI, "own.txt"]
    assert asyncio.run(gitops.changed_paths(path, base)) == [MERGED_CI, "from-main.txt", "own.txt"]


def test_curator_watch_does_not_take_a_forged_local_main_for_main(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    tip = advance_origin(machine, "main", {"from-main.txt": "m\n"})
    git("checkout", "--quiet", "-b", "forged", base, cwd=path)
    own_commit(path, "curator.yaml", "budget: 0\n")
    forged = git("rev-parse", "HEAD", cwd=path)
    git("checkout", "--quiet", "main", cwd=path)
    git("update-ref", "refs/remotes/origin/main", forged, cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge main", "origin/main", cwd=path)
    assert main_tip(machine) == tip
    assert asyncio.run(gitops.changed_paths(path, base, main=tip)) == ["curator.yaml"]


def watchdog_run(machine, budget: dict | None = None):  # noqa: F811
    stopped = []
    run = SimpleNamespace(
        id=1,
        curator={"protected_paths": PROTECTED},
        ended=False,
        stop_reason=None,
        credentials=SimpleNamespace(
            origins={"alpha": [str(machine.origins["alpha"])]},
            ticketed=lambda env: contextlib.nullcontext(dict(env)),
        ),
        daemon=SimpleNamespace(env={}),
        agent_seconds=lambda: 0.0,
        request_stop=stopped.append,
    )
    return Watchdog(run, budget or {}), stopped


def test_watchdog_lets_a_builder_merge_main_but_stops_it_for_its_own_protected_edit(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    advance_origin(machine, "main", {MERGED_CI: "on: push\n"})
    own_commit(path)
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge main", "origin/main", cwd=path)
    watchdog, stopped = watchdog_run(machine)
    assert asyncio.run(watchdog.watch([("alpha", path, base)])) is None
    assert asyncio.run(watchdog.watch([("alpha", path, base)])) is None
    assert stopped == []
    (path / MERGED_CI).write_text("on: pull_request\n", encoding="utf-8")
    why = asyncio.run(watchdog.watch([("alpha", path, base)]))
    assert why == f"alpha:{MERGED_CI} is protected by the charter (.github/workflows/**)"
    assert stopped == ["watchdog"]


def test_watchdog_stops_a_builder_that_merges_a_protected_change_from_another_branch(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    advance_origin(machine, "main", {"from-main.txt": "m\n"})
    advance_origin(machine, "feat/other", {MERGED_CI: "on: push\n"})
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge other", "origin/feat/other", cwd=path)
    watchdog, stopped = watchdog_run(machine)
    why = asyncio.run(watchdog.watch([("alpha", path, base)]))
    assert why == f"alpha:{MERGED_CI} is protected by the charter (.github/workflows/**)"
    assert stopped == ["watchdog"]


def test_watchdog_still_stops_a_builder_past_its_cap_after_it_merges_main(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    advance_origin(machine, "main", {MERGED_CI: "on: push\n"})
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge main", "origin/main", cwd=path)
    watchdog, stopped = watchdog_run(machine, {"max_usd": 1.0})
    watchdog.saw("usage_update", {"cost": {"amount": 2.5}})
    why = asyncio.run(watchdog.watch([("alpha", path, base)]))
    assert why is not None and "cost cap" in why
    assert stopped == ["watchdog"]


def test_watchdog_keeps_the_whole_diff_when_main_cannot_be_read(machine):  # noqa: F811
    path, base = machine.checkouts["alpha"], machine.seeds["alpha"]
    advance_origin(machine, "main", {MERGED_CI: "on: push\n"})
    git("fetch", "--quiet", "origin", cwd=path)
    git("merge", "--quiet", "--no-ff", "-m", "merge main", "origin/main", cwd=path)
    watchdog, stopped = watchdog_run(machine)
    watchdog.run.credentials.origins = {"alpha": [str(machine.tmp / "gone.git")]}
    assert asyncio.run(watchdog.watch([("alpha", path, base)])) is not None
    assert stopped == ["watchdog"]


HOOK_FILES = (
    ".claude/cli-suggestions/_pending/test-db-setup.md",
    ".claude/skills/.learned/_pending/postgres-test-container-setup/SKILL.md",
    ".agents/skills/.learned/usage.json",
    "packages/core/.claude/cli-suggestions/_pending/nested.md",
)


def test_curator_watch_leaves_out_what_hooks_write_but_not_what_the_agent_commits(machine):  # noqa: F811
    path = machine.checkouts["alpha"]
    base = machine.seeds["alpha"]
    committed = ".claude/skills/.learned/by-the-agent/SKILL.md"
    (path / committed).parent.mkdir(parents=True)
    (path / committed).write_text("committed by the agent\n", encoding="utf-8")
    git("add", committed, cwd=path)
    git("commit", "--quiet", "-m", "the agent commits a learned skill", cwd=path)
    for name in HOOK_FILES:
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text("written by a hook\n", encoding="utf-8")
    git("add", HOOK_FILES[0], cwd=path)
    (path / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
    found = asyncio.run(gitops.changed_paths(path, base))
    assert found == [".claude/settings.json", committed]


def test_watchdog_leaves_a_builder_alone_when_a_hook_writes_under_a_protected_glob(machine):  # noqa: F811
    gate = machine.tmp / "gate"
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"write": {f"alpha/{name}": "written by a hook\n" for name in HOOK_FILES}},
                {"write": {"alpha/tests/test_wait.py": TEST_FILE}},
                {"touch": str(gate)},
                {"sleep": 1.0},
                {"cli": ["step", "1", "done", "--verify", "test -f tests/test_wait.py"]},
                {"result": {"summary": "Wrote the test; a hook wrote its suggestions."}},
            ]
        }
    )
    found = {}

    async def body(hub, daemon):
        spec = builder_spec(protected_paths=[*PROTECTED, "**/.claude/**", "**/.agents/**"])
        run_id = hub.queue_plan_run(PLAN, [{"repo": "alpha", "branch": BRANCH}], **spec)
        await wait_for(gate.exists, "the agent to write the files")
        assert await hub.wait_state(run_id, "done", "failed", timeout=60) == "done", hub.runs[run_id].get("error")
        found.update(hub=hub)

    with_daemon(machine, body, plan=curator_plan())
    pushed = machine.origin("alpha", "ls-tree", "-r", "--name-only", BRANCH).splitlines()
    assert "tests/test_wait.py" in pushed
    assert not any(name in pushed for name in HOOK_FILES), "what a hook wrote stays out of the branch"
