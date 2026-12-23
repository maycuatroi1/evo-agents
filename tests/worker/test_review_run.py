from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.hub.credentials.core import HUB_KIND, HUB_TOKEN_ENV, HUB_URL_ENV, KG_RUN, RUN_ACCESS, Lease
from evo_agents.hub.runs import core as runs
from evo_agents.worker import figures
from evo_agents.worker.runner import review as review_run
from evo_agents.worker.runner.common import RunFailed
from evo_agents.worker.runtimes import claude_code
from tests.worker.test_credentials import env_lease
from tests.worker.test_plan_runs import (
    ROOT,
    WAIT,
    git,
    machine,  # noqa: F401 (a fixture)
    plan_body,
    run_repos,
    wait_for,
    with_daemon,
)

DRAFT = """
id: curator-wait-helper
goal: Agents wait without a blocked command.
steps:
  - id: 1
    what: A wait helper.
    verify: python -m pytest -q
    acceptance:
      - no blocked sleep in a week of sessions
"""
REPORT = """# Report

## Kết quả

- shipped the queue

## Việc còn mở

- retry the claim on 503
- document the lease
  - a nested note, not an item

## Next

- [ ] wire the Telegram bot
- [x] done already
"""


def seed_report(machine) -> str:  # noqa: F811
    checkout = machine.checkouts["alpha"]
    (checkout / "reports").mkdir()
    (checkout / "reports" / "queue.md").write_text(REPORT, encoding="utf-8")
    pending = checkout / ".claude" / "skills" / "_pending" / "wait-helper"
    pending.mkdir(parents=True)
    (pending / "SKILL.md").write_text("---\nname: wait-helper\n---\nWait on a file.\n", encoding="utf-8")
    (checkout / "tool.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    git("add", "-A", cwd=checkout)
    git("commit", "--quiet", "-m", "a report", cwd=checkout)
    git("push", "--quiet", "origin", "main", cwd=checkout)
    return git("rev-parse", "HEAD", cwd=checkout)


def test_a_review_run_records_a_finding_and_a_proposal_and_pushes_nothing(machine):  # noqa: F811
    head = seed_report(machine)
    draft = machine.tmp / "draft.yaml"
    draft.write_text(DRAFT, encoding="utf-8")
    machine.scenarios(
        {
            "review": [
                {
                    "sh": "echo $EVO_RUN_KIND; git -C alpha symbolic-ref -q HEAD || echo detached; "
                    "git -C alpha rev-parse HEAD"
                },
                {"sh": "cat .evo-run/worktree-figures.json"},
                {"cli": ["step", "1", "in_progress"]},
                {
                    "cli": [
                        "finding",
                        "--lens",
                        "environment",
                        "--title",
                        "the claim retries on 503",
                        "--evidence",
                        "code:alpha:reports/queue.md:9",
                        "--evidence",
                        "run:41:7",
                        "--severity",
                        "high",
                    ]
                },
                {
                    "cli": [
                        "finding",
                        "--lens",
                        "cost",
                        "--title",
                        "a line too far",
                        "--evidence",
                        "code:alpha:tool.py:9",
                    ]
                },
                {"cli": ["finding", "--lens", "cost", "--title", "another repo", "--evidence", "code:gamma:a.py"]},
                {
                    "cli": [
                        "propose",
                        "--lens",
                        "environment",
                        "--kind",
                        "fix",
                        "--title",
                        "A wait helper",
                        "--path",
                        "alpha:tool.py",
                        "--finding",
                        "1",
                        "--plan-file",
                        str(draft),
                    ]
                },
                {"cli": ["propose", "--lens", "cost", "--kind", "fix", "--title", "x", "--plan-file", str(draft)]},
                {"write": {"alpha/tool.py": "changed\n"}},
                {"sh": "git -C alpha commit -qam 'a change the review should never push' && echo committed"},
                {"result": {"summary": "Looked at the environment: one finding, one proposal."}},
            ]
        }
    )

    async def body(hub, daemon):
        run_id = hub.queue_review_run(["alpha", "beta"])
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == "done", hub.texts(run_id)
        assert hub.moves(run_id) == ["leased", "running", "verifying", "done"]
        assert hub.runs[run_id]["summary"] == "Looked at the environment: one finding, one proposal."
        assert hub.last_heartbeat["run_kinds"] == [
            "step",
            "plan",
            "review",
            "judge",
            "author",
            "chat",
            "task",
            "replay",
            "history",
            "probe",
            "release",
            "question",
            "browser",
            "command",
            "evolve",
        ]

        commands = [entry for entry in machine.commands() if entry["run"] == run_id]
        kind, branch, at = commands[0]["stdout"].split()
        assert (kind, branch, at) == ("review", "detached", head)
        counted = json.loads(commands[1]["stdout"])
        assert [(item["path"], item["line"], item["text"]) for item in counted["reports"]] == [
            ("reports/queue.md", 9, "retry the claim on 503"),
            ("reports/queue.md", 10, "document the lease"),
            ("reports/queue.md", 15, "wire the Telegram bot"),
        ]
        assert counted["learned_skills"] == [
            {"repo": "alpha", "path": ".claude/skills/_pending/wait-helper/SKILL.md", "name": "wait-helper"}
        ]
        assert any("3 open items of reports, 1 learned skills" in text for text in hub.texts(run_id))
        step = commands[2]
        assert step["exit"] == 1 and "is a review run, which reads only" in step["stderr"]
        recorded = commands[3]
        assert recorded["exit"] == 0 and "Finding #1 recorded (environment, high)" in recorded["stdout"]
        assert commands[4]["exit"] == 1 and "the file has 3 lines" in commands[4]["stderr"]
        assert commands[5]["exit"] == 1 and "not in gamma" in commands[5]["stderr"]
        proposed = commands[6]
        assert proposed["exit"] == 0 and "Proposal #1 recorded: tier 1, open." in proposed["stdout"]
        assert commands[7]["exit"] == 1 and "--finding ID, --evidence SPEC, or both" in commands[7]["stderr"]

        (found,) = hub.findings
        assert found["evidence"] == [
            {"kind": "code", "repo": "alpha", "path": "reports/queue.md", "line": 9, "commit": head},
            {"kind": "run", "run_id": 41, "seq": 7},
        ]
        assert (found["lens"], found["severity"], found["run_id"]) == ("environment", "high", run_id)
        (sent,) = hub.proposals
        assert sent["paths"] == [{"repo": "alpha", "path": "tool.py"}] and sent["finding_ids"] == [1]
        assert sent["plan"]["steps"][0]["acceptance"] == ["no blocked sleep in a week of sessions"]

        assert machine.origin_rev("alpha", "refs/heads/main") == head
        assert machine.origin("alpha", "for-each-ref", "--format=%(refname)", "refs/heads") == "refs/heads/main"

    with_daemon(machine, body, plan=plan_body())


def test_a_review_runs_agent_changes_the_playbook_by_deltas(machine):  # noqa: F811
    machine.scenarios(
        {
            "review": [
                {
                    "cli": [
                        "playbook",
                        "add",
                        "--lens",
                        "environment",
                        "--text",
                        "Pull before   a push.",
                        "--evidence",
                        "transcript:0199b1c2-7d3e-7a10-9c41-00000000a001:13",
                    ]
                },
                {"cli": ["playbook", "helpful", "pb-1", "--evidence", "run:41:7", "--note", "it held"]},
                {"cli": ["playbook", "retire", "1", "--note", "the hook does it now"]},
                {"cli": ["playbook", "add", "--text", "no evidence"]},
                {"cli": ["playbook", "harmful", "pb-x"]},
                {"result": {"summary": "One lesson, counted and retired."}},
            ]
        }
    )

    async def body(hub, daemon):
        run_id = hub.queue_review_run(["alpha"])
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == "done", hub.texts(run_id)
        commands = [entry for entry in machine.commands() if entry["run"] == run_id]
        assert commands[0]["exit"] == 0, commands[0]
        assert "Playbook entry pb-1 added: helpful 0, harmful 0: Pull before a push." in commands[0]["stdout"]
        assert "Playbook entry pb-1 counted helpful: helpful 1" in commands[1]["stdout"]
        assert "Playbook entry pb-1 retired" in commands[2]["stdout"]
        assert commands[3]["exit"] == 2 and "--evidence" in commands[3]["stderr"]
        assert commands[4]["exit"] == 1 and "an entry of the playbook is pb-N or N, not 'pb-x'" in commands[4]["stderr"]
        assert hub.playbook == [
            {
                "run_id": run_id,
                "op": "add",
                "text": "Pull before a push.",
                "evidence": [
                    {
                        "kind": "transcript",
                        "session_id": "0199b1c2-7d3e-7a10-9c41-00000000a001",
                        "file": "main",
                        "line": 13,
                    }
                ],
                "lens": "environment",
            },
            {
                "run_id": run_id,
                "op": "helpful",
                "entry_id": 1,
                "evidence": [{"kind": "run", "run_id": 41, "seq": 7}],
                "note": "it held",
            },
            {"run_id": run_id, "op": "retire", "entry_id": 1, "note": "the hook does it now"},
        ]

    with_daemon(machine, body)


def test_finding_and_propose_refuse_outside_a_review_run(machine):  # noqa: F811
    def agent_cli(*args: str, run: int | None = None) -> tuple[int, str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith("EVO_")}
        env["EVO_WORKER_HOME"] = str(machine.home.root)
        if run is not None:
            env["EVO_RUN_ID"] = str(run)
        done = subprocess.run(
            [sys.executable, "-m", "evo_agents", "worker", *args],
            capture_output=True,
            text=True,
            env={**env, "PYTHONPATH": str(ROOT)},
            timeout=60,
        )
        return done.returncode, done.stderr

    code, err = agent_cli("finding", "--lens", "cost", "--title", "x", "--evidence", "run:1:1")
    assert code == 1 and "works only inside a review run of this worker: EVO_RUN_ID is not set" in err
    code, err = agent_cli("playbook", "retire", "pb-1", "--note", "x")
    assert code == 1 and "works only inside a review run of this worker: EVO_RUN_ID is not set" in err

    machine.scenarios(
        {
            f"plan:{plan_body()['id']}": [
                {"cli": ["finding", "--lens", "cost", "--title", "x", "--evidence", "run:1:1"]},
                {"cli": ["propose", "--lens", "cost", "--kind", "fix", "--title", "x", "--plan-file", "x.yaml"]},
                {"cli": ["playbook", "helpful", "pb-1"]},
            ]
        }
    )

    async def body(hub, daemon):
        run_id = hub.queue_plan_run(plan_body()["id"], run_repos(plan_body()))
        await wait_for(lambda: len([c for c in machine.commands() if c["run"] == run_id]) == 3, "the commands")
        for entry in [c for c in machine.commands() if c["run"] == run_id]:
            assert entry["exit"] == 1 and "only the agent of a review run uses" in entry["stderr"], entry
        assert hub.findings == [] and hub.proposals == [] and hub.playbook == []
        await hub.wait_state(run_id, "done", "failed", timeout=WAIT)

    with_daemon(machine, body, plan=plan_body())


def test_the_open_items_of_a_report_are_its_unchecked_boxes_and_the_items_under_open_headings():
    assert figures.open_items(REPORT) == [
        (9, "retry the claim on 503"),
        (10, "document the lease"),
        (15, "wire the Telegram bot"),
    ]
    fenced = "## TODO\n\n```\n- not an item, code\n```\n- an item\n# Done\n- not open\n"
    assert figures.open_items(fenced) == [(6, "an item")]


def test_a_review_run_with_no_repo_reads_the_hubs_graph_alone(machine):  # noqa: F811
    machine.scenarios({"review": [{"sh": "ls -A | sort | tr '\\n' ' '"}, {"result": {"summary": "Picked prose."}}]})

    async def body(hub, daemon):
        run_id = hub.queue_review_run([])
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == "done", hub.texts(run_id)
        assert hub.runs[run_id]["summary"] == "Picked prose."
        assert any("over no repo" in text for text in hub.texts(run_id))
        (listed,) = [entry for entry in machine.commands() if entry["run"] == run_id]
        assert "alpha" not in listed["stdout"] and "beta" not in listed["stdout"]
        assert runs.REPOLESS_REVIEW in hub.last_heartbeat["features"]

    with_daemon(machine, body)


def test_a_kg_review_with_no_repo_gets_its_token_of_the_hub_though_guarded(machine):  # noqa: F811
    seen, token = machine.tmp / "kg-hub-env.json", "evr_" + "k" * 43
    machine.scenarios({"review": [{"env": str(seen)}, {"result": {"summary": "Decided."}}]})

    async def body(hub, daemon):
        run_id = hub.queue_review_run([], curator={"role": "reviewer", "protected_paths": []})
        lease = Lease(1, HUB_KIND, RUN_ACCESS, f"{KG_RUN}:demo", env_var=HUB_TOKEN_ENV, value=token, base_url=hub.url)
        hub.leases[run_id] = {"leases": [lease.to_json()], "missing": []}
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == "done", hub.texts(run_id)

    with_daemon(machine, body)
    env = json.loads(seen.read_text(encoding="utf-8"))
    assert env[HUB_TOKEN_ENV] == token and env[HUB_URL_ENV]


def test_a_review_run_with_no_repo_starts_on_the_claude_login_it_is_leased(machine):  # noqa: F811
    for name in (claude_code.OAUTH_TOKEN, "CLAUDE_CONFIG_DIR"):
        machine.env.pop(name, None)
    home = machine.tmp / "no-login"
    (home / ".claude").mkdir(parents=True)
    machine.env.update({claude_code.API_KEY: "sk-ant-" + "api03-" + "k" * 32, "EVO_FAKE_CLAUDE_HOME": str(home)})
    seen, token = machine.tmp / "kg-env.json", "sk-ant-oat01-" + "t" * 40
    machine.scenarios({"review": [{"env": str(seen)}, {"result": {"summary": "Answered."}}]})

    async def body(hub, daemon):
        run_id = hub.queue_review_run([], curator={"role": "reviewer", "protected_paths": []})
        hub.leases[run_id] = {"leases": [env_lease(1, claude_code.OAUTH_TOKEN, token)], "missing": []}
        assert await hub.wait_state(run_id, "done", "failed", timeout=WAIT) == "done", hub.texts(run_id)

    with_daemon(machine, body)
    env = json.loads(seen.read_text(encoding="utf-8"))
    assert env[claude_code.OAUTH_TOKEN] == token and claude_code.API_KEY not in env


FIGURES_PATH = f"{runs.RESULT_DIR}/{review_run.WORKTREE_FIGURES}"
CAP = runs.MAX_PROMPT_BYTES


def _old_prompt(prompt, unreadable, moved):
    extra = [
        "",
        f"The worker counted the open items of reports and the learned skills waiting for review in the worktrees: {FIGURES_PATH}.",
    ]
    if unreadable:
        extra += [f"Repos of the project git cannot read, left out of this run: {', '.join(unreadable)}."]
    if moved:
        extra += ["Worktree folders that are not named as their repo:", *moved]
    return runs.clip(prompt + "\n".join(extra) + "\n", CAP)


def _body_of_size(size, char="a"):
    unit = len(char.encode())
    return (char * (size // unit)) + "a" * (size % unit)


@pytest.mark.parametrize("unreadable", [[], ["alpha"]])
@pytest.mark.parametrize("moved", [[], ["- alpha: alpha-2/"]])
def test_a_review_prompt_that_fits_is_what_it_was_before(unreadable, moved):
    prompt = "Review the night.\n"
    assert review_run.assemble_prompt(prompt, unreadable, moved) == _old_prompt(prompt, unreadable, moved)


@pytest.mark.parametrize("char", ["a", "é", "€", "😀"])
@pytest.mark.parametrize("over", [-1, 0, 1])
def test_a_long_review_prompt_keeps_the_dropped_repo_notice_at_the_cap(char, over):
    unreadable, moved = ["northwind-api", "lumen-web"], ["- lumen-ops: lumen-ops-2/"]
    tail_size = len(review_run.assemble_prompt("", unreadable, moved).encode())
    body = _body_of_size(CAP - tail_size + over, char)
    out = review_run.assemble_prompt(body, unreadable, moved)
    data = out.encode()
    assert len(data) <= CAP
    assert "left out of this run: northwind-api, lumen-web." in out
    assert "- lumen-ops: lumen-ops-2/" in out and FIGURES_PATH in out
    if over > 0:
        head, _, _ = out.partition("\n[cut by the hub: ")
        omitted, total = (int(part) for part in out.split("[cut by the hub: ")[1].split(" bytes")[0].split(" of "))
        assert total == len(body.encode()) and omitted == total - len(head.encode())
    else:
        assert out == body + out[len(body) :] and "[cut by the hub" not in out


def test_a_tail_too_long_for_the_cap_says_what_it_leaves_out_and_cuts_no_name():
    unreadable = [f"lumen-repo-{index:04d}" for index in range(2000)]
    moved = [f"- lumen-repo-{index:04d}: folder-{index:04d}/" for index in range(2000)]
    out = review_run.assemble_prompt("Review the night.\n" * 500, unreadable, moved)
    assert len(out.encode()) <= CAP
    assert "2000 repo(s) of the project git cannot read were left out" in out
    assert "2000 worktree folder(s) are not named as their repo" in out
    assert "lumen-repo-0000" not in out and FIGURES_PATH in out


def test_a_tail_that_leaves_no_room_for_the_prompt_stops_with_an_error():
    unreadable = [f"lumen-repo-{index:04d}" for index in range(2000)]
    with pytest.raises(RunFailed):
        review_run.assemble_prompt("Review the night.\n" * 500, unreadable, [], limit=300)
