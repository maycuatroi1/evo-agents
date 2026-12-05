"""Plan runs on the worker, without Postgres: the daemon in this process with the fake runtime of
``tests.worker.fake_adapter``, the in-memory hub of ``tests.worker.fake_hub``, and two checkouts (alpha and beta)
whose origins are bare repositories on disk. The fake agent runs the commands of a plan run's agent (``evo-agents
worker step|ask|notify|plan``) as subprocesses in its directory and environment, as a real agent does.

The checks step 5 of the plan-runs-and-decisions plan names: two repos get two worktrees, each on its branch; `worker
step done` with a verify command that fails pushes nothing; a default branch is pushed only when the plan names it,
with a notice (default_branch); a run of one step still refuses the default branch; a decision asked, then answered
through the inbox, takes the run from waiting back to running; a parked run keeps its worktrees and the run that
resumes it goes on in them and in its session; the four commands refuse to run without EVO_RUN_ID.

Criterion a6 of the run-reliability plan: on a default branch the plan names that another member pushed meanwhile,
`worker step` and the push at the run's end rebase the run's own commits on top of the remote's tip (the step's verify
runs again there) and push a fast-forward; a conflict, or a verify that fails after the rebase, puts the commits on
evo-run/<run>, sends the owner the notice run_failed naming it, and fails the run with push_conflict, main untouched.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import signal
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")

from evo_agents.cli import main as cli_main
from evo_agents.hub.credentials.core import Lease
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs import prompts as run_prompts
from evo_agents.worker import adapter as adapter_module
from evo_agents.worker import checkouts as checkouts_module
from evo_agents.worker import gitops
from evo_agents.worker.daemon.core import Daemon
from evo_agents.worker.home import WorkerConfig, WorkerHome
from evo_agents.worker.run import ANSWER_PROMPT
from evo_agents.worker.runner import access as access_module
from evo_agents.worker.runner import sessions
from evo_agents.worker.runner import step as step_kind
from evo_agents.worker.runner.conversation import ENDING_PROMPT, KEEP_GOING_PROMPT
from evo_agents.worker.selfupdate.updater import SelfUpdate
from tests.worker import fake_adapter
from tests.worker.fake_hub import TOKEN, FakeHub

ROOT = Path(__file__).parents[2]
PROJECT = "demo"
PLAN = "two-repos"
REPOS = ("alpha", "beta")
GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "Plan Owner",
    "GIT_AUTHOR_EMAIL": "owner@example.org",
    "GIT_COMMITTER_NAME": "Plan Owner",
    "GIT_COMMITTER_EMAIL": "owner@example.org",
}
WAIT = 60.0


def git(*args: str, cwd: Path | None = None) -> str:
    command = ["git", *(["-C", str(cwd)] if cwd else []), *args]
    done = subprocess.run(command, capture_output=True, text=True, env={**os.environ, **GIT_IDENTITY}, timeout=60)
    assert done.returncode == 0, f"{command}: {done.stderr}"
    return done.stdout.strip()


def plan_body(alpha: str = "feat/alpha", beta: str = "feat/beta") -> dict:
    return {
        "id": PLAN,
        "title": "Two repos",
        "goal": "Touch both repos.",
        "repos": [{"repo": "alpha", "branch": alpha}, {"repo": "beta", "branch": beta}],
        "steps": [
            {"id": 1, "title": "Alpha file", "repo": "alpha", "what": "write a.txt", "status": "pending"},
            {
                "id": 2,
                "title": "Beta file",
                "repo": "beta",
                "what": "write b.txt",
                "depends_on": [1],
                "status": "pending",
            },
        ],
    }


def run_repos(body: dict) -> list[dict]:
    return [{"repo": entry["repo"], "branch": entry["branch"]} for entry in body["repos"]]


class Machine:
    """A worker's machine: a checkout of each of ``repos`` (alpha and beta), each cloned from a bare origin with one
    commit on main, the worker's state directory, and the files of the fake runtime."""

    def __init__(self, tmp: Path, repos: tuple[str, ...] = REPOS):
        self.tmp = tmp
        self.origins = {name: tmp / f"{name}.git" for name in repos}
        self.checkouts = {name: tmp / "ws" / name for name in repos}
        self.seeds: dict[str, str] = {}
        for name in repos:
            seed = tmp / "seed" / name
            seed.mkdir(parents=True)
            git("init", "--quiet", "--initial-branch", "main", cwd=seed)
            (seed / "README.md").write_text(f"# {name}\n", encoding="utf-8")
            git("add", "README.md", cwd=seed)
            git("commit", "--quiet", "-m", "first commit", cwd=seed)
            git("clone", "--quiet", "--bare", str(seed), str(self.origins[name]))
            git("clone", "--quiet", str(self.origins[name]), str(self.checkouts[name]))
            self.seeds[name] = git("rev-parse", "HEAD", cwd=seed)
        self.home = WorkerHome(tmp / "worker")
        self.scenarios_path = tmp / "scenarios.json"
        self.cli_path = tmp / "cli.jsonl"
        self.starts_path = tmp / "starts.jsonl"
        self.messages_path = tmp / "messages.txt"
        self.scenarios({})
        pythonpath = os.pathsep.join(item for item in (str(ROOT), os.environ.get("PYTHONPATH")) if item)
        self.env = {
            **{key: value for key, value in os.environ.items() if not key.startswith("EVO_")},
            "PYTHONPATH": pythonpath,
            "EVO_WORKER_HEARTBEAT_SECONDS": "0.2",
            **GIT_IDENTITY,
            **fake_adapter.environment(self.scenarios_path, self.messages_path, self.starts_path, self.cli_path),
        }

    def scenarios(self, scenarios: dict) -> None:
        self.scenarios_path.write_text(json.dumps(scenarios), encoding="utf-8")

    def commands(self) -> list[dict]:
        if not self.cli_path.exists():
            return []
        return [json.loads(line) for line in self.cli_path.read_text(encoding="utf-8").splitlines()]

    def starts(self) -> list[dict]:
        return [json.loads(line) for line in self.starts_path.read_text(encoding="utf-8").splitlines()]

    def origin_rev(self, name: str, ref: str) -> str | None:
        done = subprocess.run(
            ["git", "--git-dir", str(self.origins[name]), "rev-parse", "--verify", "--quiet", ref],
            capture_output=True,
            text=True,
        )
        return done.stdout.strip() or None

    def origin(self, name: str, *args: str) -> str:
        return git("--git-dir", str(self.origins[name]), *args)

    def directory(self, run_id: int) -> Path:
        return self.home.worktree_path(PROJECT, run_id)


@pytest.fixture
def machine(tmp_path, monkeypatch) -> Machine:
    monkeypatch.setattr(checkouts_module, "REGISTRY_PATHS", ())  # the checkouts of config.json alone
    unavailable = adapter_module.Detection(False, None, "not looked for in this test")
    monkeypatch.setattr(adapter_module, "probe_binary", lambda *args, **kwargs: unavailable)
    for key, value in GIT_IDENTITY.items():  # the daemon commits in this process
        monkeypatch.setenv(key, value)
    fake_adapter.FakeAdapter.starts.clear()
    return Machine(tmp_path)


def with_daemon(machine: Machine, body, *, plan: dict | None = None, adapters: dict | None = None, **options):
    """Run ``await body(hub, daemon)`` with the fake hub holding ``plan`` and the daemon running in this process, then
    stop the daemon as SIGTERM does. ``adapters`` are the daemon's by runtime (the fake one as claude-code by
    default); ``options`` go to the Daemon (``keep_awake``, ``wake``)."""

    async def go():
        hub = FakeHub(PROJECT)
        hub.put_plan(plan or plan_body())
        url = await hub.start()
        try:
            async with daemon_on(machine, url, adapters=adapters, **options) as daemon:
                await body(hub, daemon)
        finally:
            await hub.stop()

    asyncio.run(go())


@contextlib.asynccontextmanager
async def daemon_on(machine: Machine, url: str, *, adapters: dict | None = None, **options):
    """The daemon of ``machine`` running in this process against the hub at ``url`` once its first heartbeat went
    through, stopped as SIGTERM does when the block ends; it exits 0."""
    config = WorkerConfig(
        url=url,
        worker_id=1,
        name="mac",
        projects=[PROJECT],
        checkouts={f"{PROJECT}/{name}": str(path) for name, path in machine.checkouts.items()},
    )
    machine.home.save(config, TOKEN)
    daemon = Daemon(
        machine.home,
        config,
        TOKEN,
        adapters=adapters or {"claude-code": fake_adapter.FakeAdapter},
        env=machine.env,
        **options,
    )
    task = asyncio.create_task(daemon.run())
    try:
        for _ in range(600):
            if getattr(daemon, "beat_ok", None) is not None and daemon.beat_ok.is_set():
                break
            assert not task.done(), task.exception() if task.done() else None
            await asyncio.sleep(0.05)
        yield daemon
    finally:
        if not task.done():
            daemon._signal(signal.SIGTERM)
            done, _ = await asyncio.wait({task}, timeout=10)
            if not done:
                daemon._signal(signal.SIGTERM)  # the second stops the agents now
                done, _ = await asyncio.wait({task}, timeout=30)
            if not done:
                task.cancel()
    assert task.result() == 0


async def wait_for(predicate, what: str, timeout: float = WAIT):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.05)


def ask(step: str = "1") -> dict:
    return {
        "cli": [
            "ask",
            "--category",
            "deploy",
            "--question",
            "Deploy alpha to staging now?",
            "--option",
            "yes=Deploy:to staging only, not production",
            "--option",
            "no=Wait",
            "--recommended",
            "no",
            "--step",
            step,
        ]
    }


# The checks of the step


def test_two_repos_get_two_worktrees_and_a_failed_verify_pushes_nothing(machine):
    git("checkout", "--quiet", "-b", "feat/beta", cwd=machine.checkouts["beta"])  # the owner works on it here
    owner_head = git("rev-parse", "HEAD", cwd=machine.checkouts["beta"])
    alpha_origin = machine.origins["alpha"]
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {
                    "sh": "pwd -P; echo $EVO_RUN_ID $EVO_RUN_KIND; echo $EVO_WORKER_HOME; "
                    "git -C alpha symbolic-ref --short HEAD; git -C beta symbolic-ref --short HEAD; "
                    "head -c 1000 .evo-run/plan.yaml"
                },
                {"cli": ["plan"]},
                {"cli": ["step", "1", "in_progress", "--repo", "alpha"]},
                {"write": {"alpha/a.txt": "a\n"}},
                {
                    "cli": [
                        "step",
                        "1",
                        "done",
                        "--repo",
                        "alpha",
                        "--evidence",
                        "Wrote a.txt.",
                        "--verify",
                        "test -f a.txt",
                        "--verify",
                        "exit 3",
                    ]
                },
                {"sh": f"git ls-remote {alpha_origin} refs/heads/feat/alpha; git -C alpha status --porcelain"},
                {"cli": ["step", "1", "done", "--evidence", "Wrote a.txt.", "--verify", "test -f a.txt"]},
                {"write": {"beta/b.txt": "b\n"}},
                {"result": {"summary": "Step 1 done; b.txt is left for the worker to push."}},
            ]
        }
    )
    found = {}

    async def body(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        found["run"] = run_id
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        await wait_for(lambda: not daemon.runs, "the run to let go of its slot")
        found["hub"] = hub

    with_daemon(machine, body)
    run_id, hub = found["run"], found["hub"]
    directory = machine.directory(run_id)
    commands = machine.commands()

    # The agent ran in the run's directory, with the run's variables, and each repo in a worktree on its branch.
    looked = commands[0]["stdout"].splitlines()
    assert Path(looked[0]) == directory.resolve()
    assert looked[1] == f"{run_id} plan"
    assert looked[2] == str(machine.home.root)
    assert looked[3:5] == ["feat/alpha", f"evo-run/{run_id}/beta"], "beta's branch is checked out by the owner"
    assert "id: two-repos" in commands[0]["stdout"], ".evo-run/plan.yaml holds the plan as claimed"
    assert commands[1]["exit"] == 0 and "title: Alpha file" in commands[1]["stdout"], commands[1]
    assert commands[2]["exit"] == 0, commands[2]

    # A done step whose verify command fails is refused, and nothing is committed, pushed or reported.
    refused = commands[3]
    assert refused["exit"] == 1, refused
    assert "`exit 3` exited 3" in refused["stdout"] and "Nothing was committed or pushed" in refused["stderr"]
    assert commands[4]["stdout"].strip() == "?? a.txt", "nothing on origin, a.txt not committed"
    assert commands[5]["exit"] == 0, commands[5]
    reports = [(item["key"], item["status"]) for item in hub.step_reports]
    assert reports == [("1", "in_progress"), ("1", "done")]
    done = hub.step_reports[1]
    assert done["repo"] == "alpha", "the plan's repo of the step when --repo is not given"
    assert done["commit_sha"] == machine.origin_rev("alpha", "refs/heads/feat/alpha")
    assert [(item["command"], item["exit_code"]) for item in done["verify"]] == [("test -f a.txt", 0)]
    assert machine.origin("alpha", "log", "--format=%s", "-1", "feat/alpha") == f"run #{run_id} step 1: Alpha file"

    # At the end the daemon committed and pushed what beta had left, and reported done without verify commands.
    assert hub.moves(run_id) == ["leased", "running", "verifying", "done"]
    assert machine.origin("beta", "log", "--format=%s", "-1", "feat/beta") == f"run #{run_id}: Two repos"
    assert "b.txt" in machine.origin("beta", "ls-tree", "-r", "--name-only", "feat/beta").split()
    assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"]
    assert machine.origin_rev("beta", "refs/heads/main") == machine.seeds["beta"]
    run = hub.runs[run_id]
    assert run["summary"] == "Step 1 done; b.txt is left for the worker to push."
    assert run["diffstat"] == {"files": 2, "insertions": 2, "deletions": 0}
    assert not hub.notices, "no default branch was pushed"
    assert git("rev-parse", "HEAD", cwd=machine.checkouts["beta"]) == owner_head, "the owner's branch did not move"
    assert git("symbolic-ref", "--short", "HEAD", cwd=machine.checkouts["beta"]) == "feat/beta"
    detached = subprocess.run(
        ["git", "-C", str(directory / "alpha"), "symbolic-ref", "-q", "HEAD"], capture_output=True
    )
    assert detached.returncode != 0, "the worktree on the plan's branch lets go of it once the run is over"
    record = machine.home.load_run(run_id)
    assert record["kind"] == "plan" and record["dir"] == str(directory) and record["finished_at"]
    assert [item["repo"] for item in record["repos"]] == ["alpha", "beta"]


def test_a_context_repo_is_read_at_origins_tip_and_never_pushed_or_asked_to_push(machine, tmp_path, monkeypatch):
    # a plan run checked out only the repos it worked in, so its agent read a design in a stale clone elsewhere
    machine = Machine(tmp_path / "three", ("alpha", "beta", "docs"))
    seed = tmp_path / "three" / "seed" / "docs"
    (seed / "DESIGN.md").write_text("the design, as reviewed\n", encoding="utf-8")
    git("add", "DESIGN.md", cwd=seed)
    git("commit", "--quiet", "-m", "the design", cwd=seed)
    git("push", "--quiet", str(machine.origins["docs"]), "main", cwd=seed)  # the checkout here has not fetched it
    tip = git("rev-parse", "HEAD", cwd=seed)
    asked: list[tuple[str, bool]] = []

    async def can_reach(checkout, run_id, *, push, env):
        asked.append((checkout.name, push))
        return ("push", "Permission denied") if push and checkout.name == "docs" else None

    monkeypatch.setattr(access_module.preflight, "is_local", lambda url: False)  # the preflight asks every origin
    monkeypatch.setattr(access_module.preflight, "can_reach", can_reach)
    plan = {**plan_body(), "context_repos": ["docs"]}
    repos = [*run_repos(plan), {"repo": "docs", "branch": None, "read_only": True}]
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {
                    "sh": "git -C docs rev-parse HEAD; git -C docs symbolic-ref -q HEAD || echo detached; cat docs/DESIGN.md"
                },
                {"cli": ["step", "1", "in_progress", "--repo", "docs"]},
                {"write": {"alpha/a.txt": "a\n", "docs/DESIGN.md": "changed by the agent\n"}},
                {"cli": ["step", "1", "done", "--repo", "alpha", "--evidence", "Wrote a.txt.", "--verify", "true"]},
                {"result": {"summary": "Step 1 done."}},
            ]
        }
    )
    found = {}

    async def body(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, repos)
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        await wait_for(lambda: not daemon.runs, "the run to let go of its slot")
        found.update(run=run_id, hub=hub)

    with_daemon(machine, body, plan=plan)
    run_id, hub = found["run"], found["hub"]
    looked, refused = machine.commands()[:2]
    assert looked["stdout"].splitlines() == [tip, "detached", "the design, as reviewed"], "origin's tip, fetched"
    assert refused["exit"] == 1 and "only reads docs" in refused["stderr"], refused
    assert sorted(asked) == [("alpha", True), ("beta", True), ("docs", False)], "docs is read, never pushed to"
    assert [(item["key"], item["repo"]) for item in hub.step_reports] == [("1", "alpha")]
    assert machine.origin("docs", "for-each-ref", "--format=%(refname) %(objectname)") == f"refs/heads/main {tip}"
    assert any("The agent changed 1 path(s) of docs" in text for text in hub.texts(run_id)), hub.texts(run_id)
    assert "- docs: worktree docs, read-only" in machine.starts()[0]["prompt"]
    record = machine.home.load_run(run_id)
    assert [(item["repo"], item.get("read_only", False)) for item in record["repos"]] == [
        ("alpha", False),
        ("beta", False),
        ("docs", True),
    ]


def test_a_default_branch_the_plan_names_is_pushed_with_a_notice(machine):
    body = plan_body(alpha="main")
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"write": {"alpha/a.txt": "a\n"}},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"write": {"alpha/later.txt": "later\n"}},
                {"result": {"summary": "Pushed main twice."}},
            ]
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(body))
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it, plan=body)
    run_id, hub = found["run"], found["hub"]
    step = machine.commands()[0]
    assert step["exit"] == 0, step
    assert "Notified the run's owner of the push to main" in step["stdout"]
    main = machine.origin_rev("alpha", "refs/heads/main")
    assert machine.origin("alpha", "log", "--format=%s", "-3", "main").splitlines() == [
        f"run #{run_id}: Two repos",
        f"run #{run_id} step 1: Alpha file",
        "first commit",
    ]
    assert [(notice["kind"], notice["repo"], notice["branch"]) for notice in hub.notices] == [
        ("push_default_branch", "alpha", "main"),
        ("push_default_branch", "alpha", "main"),
    ], "one from `worker step`, one from the push at the end"
    first, last = hub.notices
    assert first["commits"] == [hub.step_reports[0]["commit_sha"]]
    assert last["commits"] == [main] and main in last["body"]
    texts = hub.texts(run_id)
    assert any("a default branch the plan names for it" in text for text in texts)
    assert f"evo-run/{run_id}/alpha" in " ".join(texts), "main is checked out in the owner's checkout"


def test_default_branch_no_longer_named_by_the_plan_is_not_pushed(machine):
    gate, go = machine.tmp / "gate", machine.tmp / "go"
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"touch": str(gate)},
                {"wait_for": str(go)},
                {"write": {"alpha/a.txt": "a\n"}},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "The plan moved alpha off main."}},
            ]
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body(alpha="main")))
        await wait_for(gate.exists, "the agent to start")
        hub.put_plan(plan_body(alpha="feat/alpha"))  # the plan on the hub no longer names main for alpha
        go.touch()
        assert await hub.wait_state(run_id, "done", "failed") == "failed"
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it, plan=plan_body(alpha="main"))
    run_id, hub = found["run"], found["hub"]
    step = machine.commands()[0]
    assert step["exit"] == 1 and "the plan does not name it" in step["stderr"], step
    assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"], "main never moved"
    assert not hub.notices and not hub.step_reports
    assert "alpha: main is a default branch of the repo and the plan does not name it" in hub.runs[run_id]["error"]


def test_default_branch_is_refused_by_a_run_of_one_step(machine, tmp_path):
    started = tmp_path / "started"
    machine.scenarios(
        {"1": [{"touch": str(started)}, {"write": {"x.txt": "x"}}, {"result": {"verify_commands": ["true"]}}]}
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_step_run(PLAN, "1", "alpha", "main")
        assert await hub.wait_state(run_id, "done", "failed") == "failed"
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it, plan=plan_body(alpha="main"))
    error = found["hub"].runs[found["run"]]["error"]
    assert "never pushes" in error and "main" in error
    assert not started.exists(), "the agent never starts on a run of one step that would push the default branch"
    assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"]


async def _refused_push(path: Path, **rules) -> str:
    with pytest.raises(gitops.PushRefused) as refused:
        await gitops.push(path, "main", protected=("main", "master"), **rules)
    return str(refused.value)


def test_default_branch_rules_of_gitops_push(machine):
    """gitops.push itself: a run of one step never pushes a default branch, a plan run only the one its plan names,
    and nothing reaches the remote when it refuses."""
    path = machine.checkouts["alpha"]
    (path / "c.txt").write_text("c\n", encoding="utf-8")
    git("add", "c.txt", cwd=path)
    git("commit", "--quiet", "-m", "c", cwd=path)

    async def go():
        assert "run of one step" in await _refused_push(path, kind="step")
        assert "plan does not name it" in await _refused_push(path, kind="plan", plan_branch="feat/alpha")
        assert machine.origin_rev("alpha", "refs/heads/main") == machine.seeds["alpha"]
        pushed = await gitops.push(path, "main", protected=("main",), kind="plan", plan_branch="main")
        assert pushed.default and pushed.changed and list(pushed.commits) == [git("rev-parse", "HEAD", cwd=path)]
        again = await gitops.push(path, "main", protected=("main",), kind="plan", plan_branch="main")
        assert not again.changed and again.commits == (), "a branch at HEAD already is left alone"
        notice = gitops.push_notice(7, "alpha", pushed)
        assert notice["kind"] == "push_default_branch" and notice["commits"] == list(pushed.commits)
        assert notice["title"] == "Run #7 pushed 1 commit(s) to main of alpha"
        feature = await gitops.push(path, "feat/x", protected=("main",), kind="step")
        assert not feature.default and feature.changed

    asyncio.run(go())
    assert machine.origin_rev("alpha", "refs/heads/main") == git("rev-parse", "HEAD", cwd=machine.checkouts["alpha"])


def move_origin(machine: Machine, name: str, file: str) -> str:
    """A commit another member pushes to main of ``name``'s origin, which no checkout of the machine has fetched."""
    other = machine.tmp / "other" / name
    if not other.exists():
        git("clone", "--quiet", str(machine.origins[name]), str(other))
    git("pull", "--quiet", "--ff-only", cwd=other)
    (other / file).write_text(f"{file}\n", encoding="utf-8")
    git("add", file, cwd=other)
    git("commit", "--quiet", "-m", f"another member adds {file}", cwd=other)
    git("push", "--quiet", "origin", "main", cwd=other)
    return git("rev-parse", "HEAD", cwd=other)


def test_gitops_push_leaves_a_branch_the_remote_moved_past_alone(machine):
    """A worktree that is only behind its branch on the remote has nothing to push, though this repository has not
    fetched the remote's tip; a worktree with a commit of its own that the remote lacks is still refused."""
    path = machine.checkouts["alpha"]
    tip = move_origin(machine, "alpha", "theirs.txt")
    lacks = subprocess.run(["git", "-C", str(path), "cat-file", "-e", f"{tip}^{{commit}}"], capture_output=True)
    assert lacks.returncode != 0, "the checkout has not fetched the remote's tip"

    async def go():
        behind = await gitops.push(path, "main", protected=("main",), kind="plan", plan_branch="main")
        assert not behind.changed and behind.commits == ()
        assert behind.head == machine.seeds["alpha"], "the worktree's HEAD, which main on the remote has"
        assert machine.origin_rev("alpha", "refs/heads/main") == tip, "main on the remote did not move"
        (path / "mine.txt").write_text("mine\n", encoding="utf-8")
        git("add", "mine.txt", cwd=path)
        git("commit", "--quiet", "-m", "mine", cwd=path)
        with pytest.raises(gitops.GitError) as diverged:
            await gitops.push(path, "main", protected=("main",), kind="plan", plan_branch="main")
        assert "git push failed" in str(diverged.value)

    asyncio.run(go())
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "a push that is no fast-forward is never forced"


def test_a_plan_run_ends_done_when_a_default_branch_it_did_not_touch_moved_on_the_remote(machine):
    """Run #16 of evo-agents: the plan names main of a repo the agent never committed to, another member pushes main
    meanwhile, and the push at the end of the run finds nothing to send instead of failing the run."""
    gate, go = machine.tmp / "gate", machine.tmp / "go"
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"touch": str(gate)},
                {"wait_for": str(go)},
                {"write": {"beta/b.txt": "b\n"}},
                {"result": {"summary": "Wrote b.txt; alpha untouched."}},
            ]
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body(alpha="main")))
        await wait_for(gate.exists, "the agent to start")
        found["tip"] = move_origin(machine, "alpha", "theirs.txt")
        go.touch()
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it, plan=plan_body(alpha="main"))
    run_id, hub = found["run"], found["hub"]
    assert machine.origin_rev("alpha", "refs/heads/main") == found["tip"], "main stays where the other member left it"
    assert "b.txt" in machine.origin("beta", "ls-tree", "-r", "--name-only", "feat/beta").split()
    assert not hub.notices, "nothing was pushed to a default branch"
    seed = machine.seeds["alpha"][:12]
    assert f"main of alpha on origin has {seed} already: nothing to push." in hub.texts(run_id)


# A default branch the plan names that the remote moved on while the run committed to it (plan run-reliability, a6)


def commit_file(path: Path, file: str, text: str | None = None) -> str:
    """A commit of ``file`` in the checkout or worktree at ``path``; its sha."""
    (path / file).write_text(text if text is not None else f"{file}\n", encoding="utf-8")
    git("add", file, cwd=path)
    git("commit", "--quiet", "-m", f"add {file}", cwd=path)
    return git("rev-parse", "HEAD", cwd=path)


def replay_rules(machine: Machine, verify=None, pushed=()) -> gitops.Replay:
    return gitops.Replay(
        scratch=machine.tmp / "scratch" / "replay", side_branch="evo-run/7", pushed=tuple(pushed), verify=verify
    )


async def _push_main(path: Path, replay: gitops.Replay) -> gitops.Pushed:
    return await gitops.push(path, "main", protected=("main",), kind="plan", plan_branch="main", replay=replay)


def test_gitops_push_rebases_the_runs_commits_on_a_default_branch_the_remote_moved_on(machine):
    """gitops.push with a Replay: HEAD's own commit goes on top of the tip another member pushed, the verify runs
    again in the worktree at the replayed commit, and main moves as a fast-forward; the replay's worktree is gone."""
    path = machine.checkouts["alpha"]
    mine = commit_file(path, "mine.txt")
    tip = move_origin(machine, "alpha", "theirs.txt")
    seen = []

    async def verify(head: str) -> str | None:
        seen.append((head, git("rev-parse", "HEAD", cwd=path), sorted(item.name for item in path.glob("*.txt"))))
        return None

    async def go():
        return await _push_main(path, replay_rules(machine, verify))

    pushed = asyncio.run(go())
    assert pushed.changed and pushed.default and pushed.onto == tip and pushed.replayed_from == mine
    assert pushed.head != mine and pushed.commits == (pushed.head,)
    assert seen == [(pushed.head, pushed.head, ["mine.txt", "theirs.txt"])], "the verify ran at the replayed commit"
    assert machine.origin_rev("alpha", "refs/heads/main") == pushed.head
    assert machine.origin("alpha", "rev-parse", f"{pushed.head}^") == tip, "on top of the remote's tip, not forced"
    assert git("rev-parse", "HEAD", cwd=path) == pushed.head, "the worktree is at the replayed commit"
    assert git("log", "-1", "--format=%s", cwd=path) == "add mine.txt"
    assert machine.origin_rev("alpha", "refs/heads/evo-run/7") is None, "no side branch"
    assert not (machine.tmp / "scratch" / "replay").exists()
    assert "replay" not in git("worktree", "list", cwd=path)
    notice = gitops.push_notice(7, "alpha", pushed)
    assert f"moved main on to {tip}" in notice["body"] and notice["commits"] == [pushed.head]


def test_gitops_push_sends_commits_that_do_not_rebase_or_verify_to_the_side_branch(machine):
    """A conflict, a verify that fails at the replayed commit, and a commit the run pushed that the remote dropped
    each leave main as the remote has it and put HEAD, as it was, on the side branch; any other branch the remote
    moved on is refused as before (diverged)."""
    alpha, beta = machine.checkouts["alpha"], machine.checkouts["beta"]
    mine = commit_file(alpha, "app.py", "mine\n")
    tip = move_origin(machine, "alpha", "app.py")
    ran = []

    async def never(head: str) -> str | None:
        ran.append(head)
        return None

    async def failing(head: str) -> str | None:
        return "`test ! -f theirs.txt` exited 1"

    async def go():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_main(alpha, replay_rules(machine, never))
        return conflict.value

    conflict = asyncio.run(go())
    assert "did not go on top of it (conflict in app.py)" in str(conflict)
    assert conflict.side_branch == "evo-run/7" and conflict.head == mine and conflict.onto == tip
    assert conflict.commits == (mine,) and not ran, "no verify runs when nothing replays"
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "main was not touched"
    assert machine.origin_rev("alpha", "refs/heads/evo-run/7") == mine
    assert git("rev-parse", "HEAD", cwd=alpha) == mine and git("status", "--porcelain", cwd=alpha) == ""
    notice = gitops.conflict_notice(7, "alpha", conflict)
    assert (notice["kind"], notice["repo"], notice["branch"], notice["commits"]) == (
        "run_failed",
        "alpha",
        "evo-run/7",
        [mine],
    )
    assert notice["title"] == "Run #7 could not push main of alpha: its commits are on evo-run/7"

    mine = commit_file(beta, "mine.txt")
    tip = move_origin(machine, "beta", "theirs.txt")

    async def verify_fails():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_main(beta, replay_rules(machine, failing))
        return conflict.value

    conflict = asyncio.run(verify_fails())
    assert "went on top of it, but the verify run again there failed: `test ! -f theirs.txt` exited 1" in str(conflict)
    assert git("rev-parse", "HEAD", cwd=beta) == mine, "the worktree is back at HEAD as it was"
    assert machine.origin_rev("beta", "refs/heads/main") == tip
    assert machine.origin_rev("beta", "refs/heads/evo-run/7") == mine

    # main of beta has mine.txt, then another member takes it out with a forced push of their own.
    git("reset", "--quiet", "--hard", tip, cwd=beta)
    pushed_before = commit_file(beta, "pushed.txt")
    git("push", "--quiet", "origin", "HEAD:main", cwd=beta)
    other = machine.tmp / "other" / "beta"
    git("fetch", "--quiet", "origin", cwd=other)
    git("reset", "--quiet", "--hard", tip, cwd=other)
    dropped_tip = commit_file(other, "rewritten.txt")
    git("push", "--quiet", "--force", "origin", "main", cwd=other)
    later = commit_file(beta, "later.txt")

    async def dropped():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_main(beta, gitops.Replay(machine.tmp / "scratch" / "b", "evo-run/8", pushed=[pushed_before]))
        return conflict.value

    conflict = asyncio.run(dropped())
    assert f"include {pushed_before[:12]}, which the run pushed to main before and the remote no longer has" in str(
        conflict
    )
    assert machine.origin_rev("beta", "refs/heads/main") == dropped_tip, "what the other member pushed stays"
    assert machine.origin_rev("beta", "refs/heads/evo-run/8") == later

    # Any other branch the remote moved on is pushed as before, and refused: a plan's own branch is not replayed.
    git("push", "--quiet", "origin", f"{later}:refs/heads/feat/x", cwd=beta)
    git("fetch", "--quiet", "origin", cwd=other)
    git("checkout", "--quiet", "-b", "feat/x", "origin/feat/x", cwd=other)
    commit_file(other, "theirs-x.txt")
    git("push", "--quiet", "origin", "feat/x", cwd=other)
    commit_file(beta, "mine-x.txt")

    async def diverged():
        with pytest.raises(gitops.GitError) as refused:
            await gitops.push(beta, "feat/x", protected=("main",), kind="plan", replay=replay_rules(machine))
        return refused.value

    refused = asyncio.run(diverged())
    assert not isinstance(refused, gitops.PushConflict) and gitops.rejected(refused), str(refused)


def test_a_verify_that_fails_after_changing_a_file_of_the_remote_leaves_the_worktree_at_the_rebased_commit(machine):
    """The verify run again at the replayed commit changes a file the remote's commits brought, then fails: ``reset
    --keep`` will not overwrite that change to take the worktree back. HEAD as it was still goes to the side branch,
    main is not touched, the verify's change stays for the owner to look at, and the conflict says where the worktree
    is."""
    path = machine.checkouts["alpha"]
    mine = commit_file(path, "mine.txt")
    tip = move_origin(machine, "alpha", "theirs.txt")

    async def scribbles(head: str) -> str | None:
        (path / "theirs.txt").write_text("rewritten by the verify\n", encoding="utf-8")
        return "`make check` exited 2"

    async def go():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_main(path, replay_rules(machine, scribbles))
        return conflict.value

    conflict = asyncio.run(go())
    rebased = git("rev-parse", "HEAD", cwd=path)
    assert rebased != mine and git("rev-parse", "HEAD^", cwd=path) == tip, "the worktree stays at the replayed commit"
    assert (path / "theirs.txt").read_text(encoding="utf-8") == "rewritten by the verify\n"
    assert (conflict.head, conflict.onto, conflict.commits) == (mine, tip, (mine,))
    assert machine.origin_rev("alpha", "refs/heads/evo-run/7") == mine, "the side branch has HEAD as it was"
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "main was not touched"
    message = str(conflict)
    assert "the verify run again there failed: `make check` exited 2" in message
    assert f"the worktree stays at {rebased[:12]}, the commits on top of main" in message, message
    assert not (machine.tmp / "scratch" / "replay").exists()


def default_branch_run(machine: Machine, scenario: list, move, *, plan: dict | None = None) -> dict:
    """A plan run whose plan names main for alpha, whose agent follows ``scenario``; ``move()`` runs once the agent
    touched the gate and before it goes on, as another member pushing main of alpha meanwhile. The run's id, the hub
    and what ``move`` returned."""
    body = plan or plan_body(alpha="main")
    gate, go = machine.tmp / "gate", machine.tmp / "go"
    machine.scenarios({f"plan:{PLAN}": [{"touch": str(gate)}, {"wait_for": str(go)}, *scenario]})
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(body))
        await wait_for(gate.exists, "the agent to start")
        found["moved"] = move()
        go.touch()
        await hub.wait_state(run_id, "done", "failed")
        await wait_for(lambda: not daemon.runs, "the run to let go of its slot")
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it, plan=body)
    return found


def test_worker_step_rebases_its_commit_when_the_remote_moved_main_on_and_runs_its_verify_again(machine):
    """`worker step` of a step on main, which another member pushed meanwhile: the step's commit goes on top of their
    commit, its verify runs again there, main moves as a fast-forward, and the step's report names that commit."""
    found = default_branch_run(
        machine,
        [
            {"write": {"alpha/a.txt": "a\n"}},
            {"cli": ["step", "1", "done", "--evidence", "Wrote a.txt.", "--verify", "test -f a.txt"]},
            {"result": {"summary": "Step 1 done on main."}},
        ],
        lambda: move_origin(machine, "alpha", "theirs.txt"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    assert hub.runs[run_id]["state"] == "done", (hub.runs[run_id], hub.texts(run_id))
    step = machine.commands()[0]
    assert step["exit"] == 0, step
    assert "moved on at origin: the run's commits were put on top of it" in step["stdout"]
    assert step["stdout"].count("verify: `test -f a.txt` exited 0") == 2, "once before the push, once after the replay"
    main = machine.origin_rev("alpha", "refs/heads/main")
    assert machine.origin("alpha", "log", "--format=%s", "main").splitlines() == [
        f"run #{run_id} step 1: Alpha file",
        "another member adds theirs.txt",
        "first commit",
    ]
    assert machine.origin("alpha", "rev-parse", "main^") == tip, "their commit stays as they pushed it"
    report = hub.step_reports[-1]
    assert (report["key"], report["status"], report["commit_sha"]) == ("1", "done", main), "the commit main has"
    assert [item["exit_code"] for item in report["verify"]] == [0]
    assert [(notice["kind"], notice["branch"], notice["commits"]) for notice in hub.notices] == [
        ("push_default_branch", "main", [main])
    ]
    assert f"moved main on to {tip}" in hub.notices[0]["body"]
    assert machine.home.pushed(run_id, "alpha", "main") == [main]
    assert machine.origin_rev("alpha", f"refs/heads/evo-run/{run_id}") is None
    assert hub.runs[run_id].get("failure_cause") is None


def test_worker_step_pushes_the_side_branch_and_the_run_fails_when_its_commit_does_not_rebase(machine):
    """`worker step` whose commit conflicts with what another member pushed to main: the commit goes to
    evo-run/<run>, the owner gets the notice run_failed naming it, nothing is reported, a second `worker step done`
    is refused, and the run fails with push_conflict once the turn ends."""
    found = default_branch_run(
        machine,
        [
            {"write": {"alpha/app.py": "mine\n"}},
            {"cli": ["step", "1", "done", "--verify", "test -f app.py"]},
            {"cli": ["step", "1", "done", "--verify", "true"]},
            {"result": {"summary": "Tried step 1."}},
        ],
        lambda: move_origin(machine, "alpha", "app.py"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    run = hub.runs[run_id]
    assert run["state"] == "failed" and run["failure_cause"] == "push_conflict", (run, hub.texts(run_id))
    side = f"evo-run/{run_id}"
    assert "did not go on top of it (conflict in app.py)" in run["error"] and side in run["error"]
    first, second = machine.commands()
    assert first["exit"] == 1 and "ends failed (push_conflict) once this turn ends" in first["stderr"], first
    assert second["exit"] == 1 and "Nothing more is pushed or reported done" in second["stderr"], second
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "main stays as the other member left it"
    held = machine.origin_rev("alpha", f"refs/heads/{side}")
    assert machine.origin("alpha", "log", "-1", "--format=%s", side) == f"run #{run_id} step 1: Alpha file"
    assert machine.origin("alpha", "rev-parse", f"{side}^") == machine.seeds["alpha"]
    assert not hub.step_reports, "the step is not reported done"
    assert [(notice["kind"], notice["repo"], notice["branch"], notice["commits"]) for notice in hub.notices] == [
        ("run_failed", "alpha", side, [held])
    ]
    assert hub.moves(run_id) == ["leased", "running", "failed"], "the run fails at the end of the turn, pushing nothing"


def test_worker_step_does_not_push_main_when_the_verify_fails_after_the_rebase(machine):
    found = default_branch_run(
        machine,
        [
            {"write": {"alpha/a.txt": "a\n"}},
            {"cli": ["step", "1", "done", "--verify", "test ! -f theirs.txt"]},
            {"result": {"summary": "Tried step 1."}},
        ],
        lambda: move_origin(machine, "alpha", "theirs.txt"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    run = hub.runs[run_id]
    assert run["failure_cause"] == "push_conflict", (run, hub.texts(run_id))
    assert "the verify run again there failed: `test ! -f theirs.txt` exited 1" in run["error"]
    step = machine.commands()[0]
    assert step["stdout"].count("verify: `test ! -f theirs.txt` exited") == 2, step
    assert machine.origin_rev("alpha", "refs/heads/main") == tip
    side = machine.origin_rev("alpha", f"refs/heads/evo-run/{run_id}")
    assert side is not None and machine.origin("alpha", "rev-parse", f"{side}^") == machine.seeds["alpha"]
    worktree = machine.directory(run_id) / "alpha"
    assert git("rev-parse", "HEAD", cwd=worktree) == side, "the worktree went back to the commit the side branch has"
    assert not hub.step_reports


def test_the_push_at_the_end_rebases_what_the_run_left_on_a_default_branch_the_remote_moved_on(machine):
    found = default_branch_run(
        machine,
        [{"write": {"alpha/a.txt": "a\n"}}, {"result": {"summary": "Wrote a.txt, left for the worker to push."}}],
        lambda: move_origin(machine, "alpha", "theirs.txt"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    assert hub.runs[run_id]["state"] == "done", (hub.runs[run_id], hub.texts(run_id))
    assert machine.origin("alpha", "log", "--format=%s", "main").splitlines() == [
        f"run #{run_id}: Two repos",
        "another member adds theirs.txt",
        "first commit",
    ]
    main = machine.origin_rev("alpha", "refs/heads/main")
    texts = " ".join(hub.texts(run_id))
    assert f"main of alpha on origin had moved on to {tip[:12]}: the run's commits were put on top of it" in texts
    assert f"Pushed {main[:12]} of alpha to main on origin (1 commit(s))." in texts
    assert [(notice["kind"], notice["commits"]) for notice in hub.notices] == [("push_default_branch", [main])]


def test_the_push_at_the_end_sends_the_side_branch_when_the_rebase_conflicts(machine):
    found = default_branch_run(
        machine,
        [{"write": {"alpha/app.py": "mine\n"}}, {"result": {"summary": "Changed app.py."}}],
        lambda: move_origin(machine, "alpha", "app.py"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    run = hub.runs[run_id]
    side = f"evo-run/{run_id}"
    assert run["state"] == "failed" and run["failure_cause"] == "push_conflict", (run, hub.texts(run_id))
    assert run["error"].startswith("alpha: main of origin moved on to") and side in run["error"]
    assert hub.moves(run_id) == ["leased", "running", "verifying", "failed"]
    assert machine.origin_rev("alpha", "refs/heads/main") == tip
    assert machine.origin("alpha", "log", "-1", "--format=%s", side) == f"run #{run_id}: Two repos"
    assert [(notice["kind"], notice["branch"]) for notice in hub.notices] == [("run_failed", side)]
    assert any(f"{side} on origin has them" in text for text in hub.texts(run_id))


# A default branch the remote moved on in Markdown files alone, or to the run's own content (plan plan-runs-reach-done)


def test_markdown_conflict_on_default_branch_keeps_both_sides(machine):
    """a4: the push at the end of a plan run whose change to README.md conflicts with what another member pushed to
    main keeps the lines of both sides, pushes as a fast-forward, and names the file in the run's notes and notice; a
    branch that is not a default branch still gets PushConflict for the same conflict."""
    found = default_branch_run(
        machine,
        [{"write": {"alpha/README.md": "mine\n"}}, {"result": {"summary": "Changed the README."}}],
        lambda: move_origin(machine, "alpha", "README.md"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    run = hub.runs[run_id]
    assert run["state"] == "done" and run.get("failure_cause") is None, (run, hub.texts(run_id))
    main = machine.origin_rev("alpha", "refs/heads/main")
    assert machine.origin("alpha", "rev-parse", "main^") == tip, "on top of the remote's tip, never forced"
    lines = machine.origin("alpha", "show", "main:README.md").splitlines()
    assert lines == ["README.md", "mine"], "the lines of both sides, the remote's first"
    texts = " ".join(hub.texts(run_id))
    assert "kept the lines of both sides in Markdown files that conflicted: README.md" in texts, texts
    assert f"Pushed {main[:12]} of alpha to main on origin (1 commit(s))." in texts
    assert [(notice["kind"], notice["commits"]) for notice in hub.notices] == [("push_default_branch", [main])]
    assert "(Markdown conflicts): README.md" in hub.notices[0]["body"]
    assert machine.origin_rev("alpha", f"refs/heads/evo-run/{run_id}") is None, "no side branch"

    beta = machine.checkouts["beta"]
    mine = commit_file(beta, "README.md", "mine\n")
    moved = move_origin(machine, "beta", "README.md")

    async def go():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_step(beta, replay_rules(machine))
        return conflict.value

    conflict = asyncio.run(go())
    assert "conflict in README.md" in str(conflict), "a branch that is not a default branch merges nothing"
    assert machine.origin_rev("beta", "refs/heads/main") == moved
    assert machine.origin_rev("beta", "refs/heads/evo-run/7") == mine


def test_code_conflict_on_default_branch_still_fails(machine):
    """a4: a replay onto main that conflicts in a file other than Markdown, here beside a Markdown one, ends as
    before: the commits go to evo-run/<run>, main is not touched, and the run fails with push_conflict."""
    found = default_branch_run(
        machine,
        [
            {"write": {"alpha/README.md": "mine\n", "alpha/app.py": "mine\n"}},
            {"result": {"summary": "Changed the README and app.py."}},
        ],
        lambda: (move_origin(machine, "alpha", "README.md"), move_origin(machine, "alpha", "app.py"))[-1],
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    run = hub.runs[run_id]
    side = f"evo-run/{run_id}"
    assert run["state"] == "failed" and run["failure_cause"] == "push_conflict", (run, hub.texts(run_id))
    assert "conflict in README.md, app.py" in run["error"] and side in run["error"], run["error"]
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "main was not touched"
    assert machine.origin("alpha", "log", "-1", "--format=%s", side) == f"run #{run_id}: Two repos"
    assert [(notice["kind"], notice["branch"]) for notice in hub.notices] == [("run_failed", side)]


def test_content_already_on_remote_ends_done(machine):
    """a5: the run's commits, replayed one by one, would conflict with main, but main on the remote holds every file
    they change with the content they give it already: the run ends done, pushing nothing, with no side branch."""
    commit = "git -C alpha -c user.name=Agent -c user.email=agent@example.org commit --quiet --all -m"
    found = default_branch_run(
        machine,
        [
            {"sh": f"printf 'draft\\n' > alpha/notes.txt && git -C alpha add notes.txt && {commit} draft"},
            {"sh": f"printf 'notes.txt\\n' > alpha/notes.txt && {commit} final"},
            {"result": {"summary": "Wrote notes.txt."}},
        ],
        lambda: move_origin(machine, "alpha", "notes.txt"),
    )
    run_id, hub, tip = found["run"], found["hub"], found["moved"]
    run = hub.runs[run_id]
    assert run["state"] == "done" and run.get("failure_cause") is None, (run, hub.texts(run_id))
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "nothing was pushed"
    assert machine.origin_rev("alpha", f"refs/heads/evo-run/{run_id}") is None, "no side branch"
    texts = " ".join(hub.texts(run_id))
    assert f"main of alpha on origin had moved on to {tip[:12]}, which has the run's changes already." in texts, texts
    assert f"main of alpha on origin has {tip[:12]} already: nothing to push." in texts
    assert not hub.notices, "nothing was pushed to a default branch"


def test_a_decision_asked_then_answered_through_the_inbox_takes_the_run_from_waiting_to_running(machine):
    context = machine.tmp / "context.md"
    context.write_text("## Why\n\nStaging is shared with the other team.\n", encoding="utf-8")
    question = ask()
    question["cli"] += ["--context-file", str(context), "--recommended-reason", "Staging is shared.", "--reversible"]
    question["cli"] += ["no", "--evidence", "run:7", "--evidence", "https://example.org/staging"]
    question["cli"] += ["--label", "internal"]
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"cli": ["step", "1", "in_progress"]},
                {"write": {"alpha/a.txt": "a\n"}},
                question,
            ],
            f"plan:{PLAN}/2": [
                {
                    "cli": [
                        "step",
                        "1",
                        "done",
                        "--evidence",
                        "Decision: deployed, as the owner said.",
                        "--verify",
                        "true",
                    ]
                },
                {"write": {"beta/b.txt": "b\n"}},
                {"cli": ["step", "2", "done", "--verify", "test -f b.txt"]},
                {"result": {"summary": "Both steps done."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        decision = hub.decisions[1]
        assert decision["run_id"] == run_id and decision["category"] == "deploy" and decision["step_key"] == "1"
        assert decision["options"] == [
            {"key": "yes", "label": "Deploy", "description": "to staging only, not production"},
            {"key": "no", "label": "Wait"},
        ]
        assert decision["recommended"] == "no" and "Staging is shared" in decision["context"]
        assert decision["label"] == "internal"
        assert (decision["recommended_reason"], decision["reversible"], decision["evidence"]) == (
            "Staging is shared.",
            False,
            ["run:7", "https://example.org/staging"],
        )
        await asyncio.sleep(1.0)  # a few heartbeats: the run keeps waiting, its agent does not start again
        assert hub.runs[run_id]["state"] == "waiting" and len(machine.starts()) == 1
        hub.answer(1, "yes")
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert hub.moves(run_id) == ["leased", "running", "waiting", "running", "verifying", "done"]
    asked = machine.commands()[1]
    assert asked["exit"] == 0, asked
    assert "Decision #1 is open" in asked["stdout"] and "end your turn" in asked["stdout"]
    assert "warning" not in asked["stderr"], "it recommends an option"
    assert json.loads(machine.home.decisions_path(run_id).read_text(encoding="utf-8"))["id"] == 1
    first, second = machine.starts()
    assert second["resume"] == first["session"], "the answer goes to the agent in the same session"
    assert second["prompt"].startswith(ANSWER_PROMPT)
    assert "Answer to decision #1 (deploy)" in second["prompt"] and "Chosen option: yes." in second["prompt"]
    assert hub.decisions[1]["delivered"], "the inbox message was acknowledged once the agent had it"
    assert any("waits for its owner's answer" in text for text in hub.texts(run_id))
    steps = {str(item["id"]): item["status"] for item in hub.plans[PLAN]["body"]["steps"]}
    assert steps == {"1": "done", "2": "done"}


def test_a_wait_for_a_time_or_an_event_takes_the_run_to_waiting_until_the_hub_wakes_it(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"cli": ["step", "1", "in_progress"]},
                {
                    "cli": [
                        "wait",
                        "--reason",
                        "Baseline W44 is approved on the 30th.",
                        "--until",
                        "+6h",
                        "--on",
                        "canvas.baseline",
                        "--contains",
                        "canvas=evo-agents",
                        "--contains",
                        "number=2",
                        "--step",
                        "1",
                    ]
                },
            ],
            f"plan:{PLAN}/2": [
                {"write": {"alpha/a.txt": "a\n"}},
                {"cli": ["step", "1", "done", "--verify", "true"]},
                {"write": {"beta/b.txt": "b\n"}},
                {"cli": ["step", "2", "done", "--verify", "test -f b.txt"]},
                {"result": {"summary": "Both steps done once the baseline came."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        wait = hub.decisions[1]
        assert (wait["run_id"], wait["category"], wait["step_key"]) == (run_id, "wait", "1")
        assert (wait["on"], wait["contains"]) == ("canvas.baseline", {"canvas": "evo-agents", "number": 2})
        until = datetime.fromisoformat(wait["until"]) - datetime.now(UTC)
        assert timedelta(hours=5, minutes=59) < until <= timedelta(hours=6)
        await asyncio.sleep(1.0)  # a few heartbeats: the run keeps waiting, its agent does not start again
        assert hub.runs[run_id]["state"] == "waiting" and len(machine.starts()) == 1
        hub.answer(1, "now")
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert hub.moves(run_id) == ["leased", "running", "waiting", "running", "verifying", "done"]
    waited = machine.commands()[1]
    assert waited["exit"] == 0, waited
    assert "Wait #1 is open" in waited["stdout"] and "or sooner on an event canvas.baseline" in waited["stdout"]
    assert json.loads(machine.home.decisions_path(run_id).read_text(encoding="utf-8"))["id"] == 1
    first, second = machine.starts()
    assert second["resume"] == first["session"] and "Answer to decision #1 (wait)" in second["prompt"]


def test_credential_request_answered_takes_the_leases_again_before_the_agents_next_turn(machine):
    """Plan owner-run-access, step 3: the agent asks for a variable it lacks; once the owner answered, the daemon asks
    for the run's leases again before the next turn, which has the value in its environment."""
    key = "deploy-key-" + secrets.token_hex(16)
    request = ["ask", "--category", "credential", "--question", "The deploy needs its key.", "--step", "1"]
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"sh": 'test -z "$NORTHWIND_DEPLOY_KEY" && echo none'},
                {"cli": [*request, "--env-var", "NORTHWIND_DEPLOY_KEY", "--recommended", "value"]},
            ],
            f"plan:{PLAN}/2": [
                {"sh": 'test -n "$NORTHWIND_DEPLOY_KEY" && echo leased'},
                {"cli": ["step", "1", "done", "--verify", "true"]},
                {"result": {"summary": "Step 1 done with the key the owner gave."}},
            ],
        }
    )
    lease = Lease(1, "env", "secret", "northwind-deploy-key", env_var="NORTHWIND_DEPLOY_KEY", value=key)
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        decision = hub.decisions[1]
        assert decision["credential_request"] == {
            "hub_account": False,
            "env_var": "NORTHWIND_DEPLOY_KEY",
            "secret_name": "northwind-deploy-key",
        }
        assert [option["key"] for option in decision["options"]] == ["value", "refuse"]
        asks = hub.credential_calls.count(("ask", run_id))
        hub.leases[run_id] = {"leases": [lease.to_json()], "missing": []}  # the hub keeps what the owner pasted
        hub.answer(1, "value")
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub, asks=asks)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert hub.credential_calls.count(("ask", run_id)) == found["asks"] + 1, "asked again once, on the answer"
    before, asked, after = machine.commands()[:3]
    assert (before["stdout"].strip(), after["stdout"].strip()) == ("none", "leased"), machine.commands()
    assert asked["exit"] == 0 and "worker env --run" in asked["stdout"], asked
    noted = json.loads(machine.home.decisions_path(run_id).read_text(encoding="utf-8"))
    assert noted["id"] == 1 and noted["credential"] is True
    assert [start["leased"] for start in machine.starts()] == [[], ["NORTHWIND_DEPLOY_KEY"]]
    assert any(
        "Credential request #1 was answered: the run took its leases again" in text for text in hub.texts(run_id)
    )
    assert key not in json.dumps(hub.runs[run_id]["events"]), "the value never reaches the log"


def test_what_the_runtime_leaves_out_for_a_leased_oauth_token_is_noted_once_a_run_of_two_turns(machine):
    """The daemon's side of step 9 of the worker-credentials plan: the agent's context names what the leases set, and
    the runtime's notes of the agent's environment (``Adapter.environment_notes``; Claude Code's API_KEY_NOTE) reach
    the run's log once, though the agent starts once a turn."""
    token = "sk-ant-oat01-" + secrets.token_hex(16)
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"sh": 'test -n "$CLAUDE_CODE_OAUTH_TOKEN" && echo leased'},
                {"write": {"alpha/a.txt": "a\n"}},
                ask(),
            ],
            f"plan:{PLAN}/2": [
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "Step 1 done on the leased token."}},
            ],
        }
    )
    lease = Lease(1, "env", "secret", "claude-token", env_var="CLAUDE_CODE_OAUTH_TOKEN", value=token)
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        hub.leases[run_id] = {"leases": [lease.to_json()], "missing": []}  # before the daemon claims it
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        hub.answer(1, "yes")
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert [start["leased"] for start in machine.starts()] == [["CLAUDE_CODE_OAUTH_TOKEN"]] * 2
    assert machine.commands()[0]["stdout"].strip() == "leased"
    note = "The fake agent's environment has the leased CLAUDE_CODE_OAUTH_TOKEN."
    texts = hub.texts(run_id)
    assert texts.count(note) == 1, texts
    assert texts.index(note) > texts.index(f"claude-code started in {machine.directory(run_id)}."), "once it started"
    assert token not in json.dumps(hub.runs[run_id]["events"]), "the lease's value never reaches the log"


def test_a_parked_run_keeps_its_worktrees_and_the_run_that_resumes_it_goes_on_in_them_and_its_session(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"write": {"alpha/a.txt": "a\n"}}, ask()],
            f"plan:{PLAN}/resume": [
                {"sh": "pwd -P; echo $EVO_RUN_ID; cat alpha/a.txt"},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "Resumed and done."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        parked = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        assert await hub.wait_state(parked, "waiting", "done", "failed") == "waiting", hub.texts(parked)
        hub.park(parked)  # nobody answered within a day
        await wait_for(lambda: parked not in daemon.runs, "the parked run to free its slot")
        record = machine.home.load_run(parked)
        assert record["state"] == "parked" and record["session_id"] and record["parked_at"]
        directory = machine.directory(parked)
        assert (directory / "alpha" / "a.txt").read_text(encoding="utf-8") == "a\n", "the worktrees stay as they were"
        assert git("symbolic-ref", "--short", "HEAD", cwd=directory / "alpha") == "feat/alpha"
        assert any("The hub parked the run" in text for text in hub.texts(parked))
        resumed = hub.answer(1, "yes")  # the answer to a parked run queues the run that resumes it
        assert resumed != parked and hub.runs[resumed]["spec"]["resume_of_run_id"] == parked
        assert await hub.wait_state(resumed, "done", "failed") == "done", (hub.runs[resumed], hub.texts(resumed))
        found.update(parked=parked, resumed=resumed, hub=hub, session=record["session_id"])

    with_daemon(machine, run_it)
    parked, resumed, hub = found["parked"], found["resumed"], found["hub"]
    directory = machine.directory(parked)
    first, again = machine.starts()
    assert first["session"] == found["session"] and again["resume"] == found["session"], "the same session"
    assert again["run"] == resumed and Path(again["cwd"]) == directory, "the same directory and worktrees"
    assert f"goes on now as run #{resumed}" in again["prompt"] and "Answer to decision #1" in again["prompt"]
    looked = machine.commands()[1]["stdout"].splitlines()
    assert looked == [str(directory.resolve()), str(resumed), "a"]
    assert hub.moves(resumed) == ["leased", "running", "verifying", "done"]
    assert hub.runs[parked]["state"] == "done" and hub.runs[parked]["resumed_by"] == resumed
    assert machine.origin("alpha", "log", "--format=%s", "-1", "feat/alpha") == f"run #{resumed} step 1: Alpha file"
    assert hub.decisions[1]["delivered"]
    old, new = machine.home.load_run(parked), machine.home.load_run(resumed)
    assert old["resumed_by"] == resumed and old["dir"] is None and old["repos"] == [], "the cleanup leaves them alone"
    assert new["dir"] == str(directory) and [item["repo"] for item in new["repos"]] == ["alpha", "beta"]
    assert any(f"Goes on from parked run #{parked}" in text for text in hub.texts(resumed))


def test_a_parked_run_holds_back_no_self_update_and_the_daemon_after_it_resumes_it_in_its_session_and_worktrees(
    machine, monkeypatch
):
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"write": {"alpha/a.txt": "a\n"}}, ask()],
            f"plan:{PLAN}/resume": [
                {"sh": "pwd -P; echo $EVO_RUN_ID; cat alpha/a.txt"},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "Resumed and done."}},
            ],
        }
    )
    turns: list[tuple[int, int]] = []  # (held, orphans) of each turn of the self-update
    turn = SelfUpdate.turn

    async def counted(self, *, held: int, orphans: int, worker: str) -> bool:
        turns.append((held, orphans))
        return await turn(self, held=held, orphans=orphans, worker=worker)

    monkeypatch.setattr(SelfUpdate, "turn", counted)
    found = {}

    async def go():
        hub = FakeHub(PROJECT)
        hub.put_plan(plan_body())
        url = await hub.start()
        try:
            async with daemon_on(machine, url) as daemon:
                parked = hub.queue_plan_run(PLAN, run_repos(plan_body()))
                assert await hub.wait_state(parked, "waiting", "done", "failed") == "waiting", hub.texts(parked)
                count = len(turns)
                await wait_for(lambda: len(turns) > count, "a turn of the self-update while the run waits")
                assert turns[-1] == (1, 0), "a run waiting for its owner's answer keeps its slot and the install"
                hub.park(parked)
                await wait_for(lambda: parked not in daemon.runs, "the parked run to free its slot")
                count = len(turns)
                await wait_for(lambda: len(turns) > count, "a turn of the self-update after the park")
                assert turns[-1] == (0, 0), "a parked run holds back no update of the install"
            # the daemon exited as it does to restart on an updated install, once no claim of it was open (the update
            # waits for them, IDLE_WAIT); the next one starts on the same home
            await wait_for(lambda: hub.claims_open == 0, "the last claim of the stopped daemon to end")
            record = machine.home.load_run(parked)
            assert record["state"] == "parked" and record["finished_at"] and record["session_id"], record
            assert not machine.home.load_agents(), "no agent left for the next daemon to take as an orphan"
            async with daemon_on(machine, url) as daemon:
                assert not daemon.orphans
                resumed = hub.answer(1, "yes")
                assert hub.runs[resumed]["spec"]["resume_of_run_id"] == parked
                state = await hub.wait_state(resumed, "done", "failed")
                assert state == "done", (hub.runs[resumed], hub.texts(resumed))
            found.update(parked=parked, resumed=resumed, hub=hub, session=record["session_id"])
        finally:
            await hub.stop()

    asyncio.run(go())
    parked, resumed, hub = found["parked"], found["resumed"], found["hub"]
    directory = machine.directory(parked)
    first, again = machine.starts()
    assert first["session"] == found["session"] and again["resume"] == found["session"], "the same session"
    assert again["run"] == resumed and Path(again["cwd"]) == directory, "the same directory and worktrees"
    assert machine.commands()[1]["stdout"].splitlines() == [str(directory.resolve()), str(resumed), "a"]
    assert machine.origin("alpha", "log", "--format=%s", "-1", "feat/alpha") == f"run #{resumed} step 1: Alpha file"
    old, new = machine.home.load_run(parked), machine.home.load_run(resumed)
    assert old["resumed_by"] == resumed and old["dir"] is None and old["repos"] == [], "the cleanup leaves them alone"
    assert new["dir"] == str(directory) and [item["repo"] for item in new["repos"]] == ["alpha", "beta"]
    assert any(f"Goes on from parked run #{parked}" in text for text in hub.texts(resumed))


# The next attempt of a run the hub lost


def lost_then_next(machine: Machine, lost_of=None) -> dict:
    """A plan run whose agent writes alpha/a.txt and is cut off before it reports step 1, which the hub then loses (its
    lease ran out) and queues again as attempt 2 naming it in ``lost_attempt``, its run id ``lost_of(first)`` when given;
    the agent of an attempt that starts afresh writes the file again and reports the step once ``go`` exists."""
    reached, go = machine.tmp / "reached", machine.tmp / "go"
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"write": {"alpha/a.txt": "half\n"}},
                {"touch": str(reached)},
                {"wait_for": str(go)},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "Started again and done."}},
            ],
            f"plan:{PLAN}/resume": [
                {"sh": "pwd -P; echo $EVO_RUN_ID; git -C alpha symbolic-ref --short HEAD; cat alpha/a.txt"},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "Went on and done."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        first = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        await wait_for(reached.exists, "the agent of the first attempt to start writing")
        await wait_for(lambda: hub.runs[first].get("session_id"), "the first attempt to report its session")
        reached.unlink()
        hub.lose(first)  # its worker stopped extending the lease
        await wait_for(lambda: first not in daemon.runs, "the lost attempt to end on the worker")
        lost = {"run_id": lost_of(first) if lost_of else first, "session_id": hub.runs[first]["session_id"]}
        second = hub.queue_plan_run(PLAN, run_repos(plan_body()), attempt=2, parent_run_id=first, lost_attempt=lost)
        await wait_for(lambda: reached.exists() or hub.runs[second]["state"] in ("done", "failed"), "attempt 2")
        go.touch()
        assert await hub.wait_state(second, "done", "failed") == "done", (hub.runs[second], hub.texts(second))
        found.update(first=first, second=second, hub=hub, session=lost["session_id"])

    with_daemon(machine, run_it)
    return found


def test_a_run_the_hub_gives_back_after_a_stall_takes_its_leases_again_and_goes_on(machine):
    reached, go = machine.tmp / "reached", machine.tmp / "go"
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"touch": str(reached)},
                {"wait_for": str(go)},
                {"write": {"alpha/a.txt": "alpha\n"}},
                {"cli": ["step", "1", "done", "--verify", "test -f a.txt"]},
                {"result": {"summary": "Went on after the stall."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        await wait_for(reached.exists, "the agent to start")
        # the worker reports running after its agent starts, so the agent can get here first on a loaded host
        assert await hub.wait_state(run_id, "running", timeout=WAIT) == "running"
        asks = hub.credential_calls.count(("ask", run_id))
        hub.lose(run_id)  # the host stalled past the lease
        hub.reattach(run_id)  # and its heartbeat came back soon, its next attempt still queued
        await wait_for(lambda: hub.credential_calls.count(("ask", run_id)) > asks, "the leases to be taken again")
        assert run_id in daemon.runs and not daemon.runs[run_id].ended, "the agent was never stopped"
        go.touch()
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        assert hub.heartbeat_bodies[-1]["orphans"] == [] and runs.REATTACH in hub.last_heartbeat["features"]
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert hub.moves(run_id)[:4] == ["leased", "running", "lost", "running"]
    assert any("gave it back; its leases are taken again" in text for text in hub.texts(run_id))


def test_the_next_attempt_of_a_lost_run_goes_on_in_its_session_and_worktrees_on_the_same_worker(machine):
    machine.env["EVO_FAKE_SESSIONS"] = str(machine.tmp / "sessions")
    found = lost_then_next(machine)
    first, second, hub = found["first"], found["second"], found["hub"]
    directory = machine.directory(first)
    assert hub.runs[first]["state"] == "lost" and hub.runs[second]["state"] == "done"
    start, again = machine.starts()
    assert start["session"] == found["session"] and again["resume"] == found["session"], "the same session"
    assert again["run"] == second and Path(again["cwd"]) == directory, "the same directory and worktrees"
    assert f"the hub lost run #{first}" in again["prompt"] and f"goes on now as run #{second}" in again["prompt"]
    assert "`git status`" in again["prompt"], "the agent checks what was left half done"
    looked = machine.commands()[0]["stdout"].splitlines()
    assert looked == [str(directory.resolve()), str(second), "feat/alpha", "half"], "on its branch again, edits kept"
    assert machine.origin("alpha", "log", "--format=%s", "-1", "feat/alpha") == f"run #{second} step 1: Alpha file"
    old, new = machine.home.load_run(first), machine.home.load_run(second)
    assert old["resumed_by"] == second and old["dir"] is None and old["repos"] == [], "the cleanup leaves them alone"
    assert new["dir"] == str(directory) and [item["repo"] for item in new["repos"]] == ["alpha", "beta"]
    assert not machine.directory(second).exists()
    assert any(f"Goes on from run #{first}, which the hub lost" in text for text in hub.texts(second))


def test_the_next_attempt_of_a_lost_step_run_goes_on_in_its_session_and_worktree_on_the_same_worker(machine):
    """Step 4 of hub-ideas-from-orca: a run of one step the hub lost mid-turn goes on, as its next attempt on the same
    worker, in the lost attempt's session and worktree, on the plan's branch again with the agent's edits kept, and
    pushes the step's work from there."""
    machine.env["EVO_FAKE_SESSIONS"] = str(machine.tmp / "sessions")
    reached, go = machine.tmp / "reached", machine.tmp / "go"
    machine.scenarios(
        {
            "1": [
                {"write": {"a.txt": "half\n"}},
                {"touch": str(reached)},
                {"wait_for": str(go)},
                {"result": {"verify_commands": ["test -f a.txt"], "summary": "Started again and done."}},
            ],
            "1/resume": [
                {"sh": "pwd -P; echo $EVO_RUN_ID; git symbolic-ref --short HEAD; cat a.txt"},
                {"result": {"verify_commands": ["test -f a.txt"], "summary": "Went on and done."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        first = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        await wait_for(reached.exists, "the agent of the first attempt to start writing")
        await wait_for(lambda: hub.runs[first].get("session_id"), "the first attempt to report its session")
        hub.lose(first)
        await wait_for(lambda: first not in daemon.runs, "the lost attempt to end on the worker")
        lost = {"run_id": first, "session_id": hub.runs[first]["session_id"]}
        second = hub.queue_step_run(PLAN, "1", "alpha", "feat/alpha")
        hub.runs[second]["spec"].update(attempt=2, parent_run_id=first, lost_attempt=lost)  # before the claim
        assert await hub.wait_state(second, "done", "failed") == "done", (hub.runs[second], hub.texts(second))
        found.update(first=first, second=second, hub=hub, session=lost["session_id"])

    with_daemon(machine, run_it)
    first, second, hub = found["first"], found["second"], found["hub"]
    worktree = machine.directory(first)
    start, again = machine.starts()
    assert start["session"] == found["session"] and again["resume"] == found["session"], "the same session"
    assert again["run"] == second and Path(again["cwd"]) == worktree, "the same worktree"
    assert again["prompt"].startswith(step_kind.LOST_PROMPT.format(id=second, lost=first))
    looked = [entry for entry in machine.commands() if entry["run"] == second][0]["stdout"].splitlines()
    assert looked == [str(worktree.resolve()), str(second), "feat/alpha", "half"], "on its branch again, edits kept"
    assert machine.origin("alpha", "show", "feat/alpha:a.txt") == "half"
    old = machine.home.load_run(first)
    assert old["resumed_by"] == second and old["worktree"] is None, "the cleanup leaves it alone"
    assert machine.home.load_run(second)["worktree"] == str(worktree)
    assert not machine.directory(second).exists()
    assert any(f"Goes on from run #{first}, which the hub lost" in text for text in hub.texts(second))


@pytest.mark.parametrize(
    ("sessions", "lost_of", "why"),
    [
        (False, None, "claude-code has no record of its session"),
        (True, lambda first: first + 100, "it did not run on this worker"),
    ],
    ids=["no-session-record", "lost-elsewhere"],
)
def test_the_next_attempt_of_a_lost_run_starts_afresh_without_its_session_or_worktrees_here(
    machine, sessions, lost_of, why
):
    if sessions:
        machine.env["EVO_FAKE_SESSIONS"] = str(machine.tmp / "sessions")
    found = lost_then_next(machine, lost_of)
    first, second, hub = found["first"], found["second"], found["hub"]
    start, again = machine.starts()
    assert again["run"] == second and again["resume"] is None and again["session"] != start["session"]
    assert Path(again["cwd"]) == machine.directory(second) and "hub lost run" not in again["prompt"]
    assert machine.origin("alpha", "log", "--format=%s", "-1", "feat/alpha") == f"run #{second} step 1: Alpha file"
    assert machine.home.load_run(first).get("resumed_by") is None
    lost = next(text for text in hub.texts(second) if "which the hub lost" in text)
    assert why in lost and "The agent starts a new session in new worktrees." in lost


BUDGET = {"max_usd": 0.5, "max_turns": 40, "max_seconds": 1800, "spent_usd": 0.0, "spent_seconds": 0}


# The budget of a run the night shift queued


def test_a_plan_run_hands_each_agent_what_its_session_spent_and_its_log_names_the_budget_cap(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"cli": ["step", "1", "in_progress"]},
                {"usage": {"total_cost_usd": 0.3, "input_tokens": 12}},
                ask(),
            ],
            f"plan:{PLAN}/2": [
                {"usage": {"total_cost_usd": 0.5}},
                {
                    "fail": "claude-code stopped at the run's cost cap of $0.50: the session cost $0.50",
                    "cap": "cost",
                },
            ],
        }
    )
    found = {}

    async def run_it(hub, daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), budget=BUDGET)
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        hub.answer(1, "no")
        assert await hub.wait_state(run_id, "done", "failed") == "failed", hub.texts(run_id)
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    first, second = machine.starts()
    assert first["budget"] == BUDGET and (first["spent_usd"], first["spent_seconds"]) == (0.0, 0.0)
    assert second["spent_usd"] == 0.3, "the session's running total after the first turn"
    assert 0 < second["spent_seconds"] < 60, "the agent time of the first turn, not the wait for the answer"
    notes = [event["body"] for event in hub.runs[run_id]["events"] if event["kind"] == "system"]
    assert notes[-1] == {
        "text": "Run failed: claude-code stopped at the run's cost cap of $0.50: the session cost $0.50",
        "cap": "cost",
    }


@pytest.mark.parametrize(
    "argv",
    [
        ["step", "1", "done", "--verify", "true"],
        ["ask", "--category", "deploy", "--question", "Now?", "--option", "a=A", "--option", "b=B"],
        ["notify", "--kind", "push_default_branch", "--title", "Pushed main"],
        ["plan"],
        ["wait", "--reason", "The baseline", "--until", "+1h"],
    ],
    ids=["step", "ask", "notify", "plan", "wait"],
)
def test_the_four_commands_refuse_to_run_outside_a_plan_run(argv, tmp_path, monkeypatch, capsys):
    for key in [key for key in os.environ if key.startswith("EVO_RUN_")]:
        monkeypatch.delenv(key)
    home = WorkerHome(tmp_path / "worker")
    monkeypatch.setenv("EVO_WORKER_HOME", str(home.root))
    assert cli_main(["worker", *argv]) == 1
    assert "EVO_RUN_ID is not set" in capsys.readouterr().err

    home.save(WorkerConfig(url="http://127.0.0.1:9", worker_id=1, name="mac", projects=[PROJECT]), TOKEN)
    monkeypatch.setenv("EVO_RUN_ID", "41")
    assert cli_main(["worker", *argv]) == 1
    assert "run 41 is not running on this worker" in capsys.readouterr().err

    home.save_run({"id": 41, "kind": "step", "finished_at": None})
    assert cli_main(["worker", *argv]) == 1
    assert "run 41 is a run of one step" in capsys.readouterr().err


# A plan run with a session for each step (criterion a3 of the context-economy plan)


def step_one_done(evidence: str = "Wrote a.txt.\nDecision: kept it to one line.") -> list[dict]:
    return [
        {"cli": ["step", "1", "in_progress"]},
        {"write": {"alpha/a.txt": "a\n"}},
        {"cli": ["step", "1", "done", "--evidence", evidence, "--verify", "test -f a.txt"]},
    ]


def step_two_done() -> list[dict]:
    return [
        {"cli": ["step", "2", "in_progress"]},
        {"write": {"beta/b.txt": "b\n"}},
        {"cli": ["step", "2", "done", "--evidence", "Wrote b.txt.", "--verify", "test -f b.txt"]},
    ]


# The keys of a run's usage that hold the cache tokens of its first request (runtimes.common.FIRST_REQUEST)
FIRST_READ, FIRST_CREATION = "first_request_cache_read_input_tokens", "first_request_cache_creation_input_tokens"


def test_session_per_step_runs_each_step_in_a_new_session_with_its_handoff(machine):
    usages = {
        1: {"input_tokens": 10, "cache_read_input_tokens": 100, "total_cost_usd": 0.25, "peak_context_tokens": 900},
        2: {"input_tokens": 7, "cache_read_input_tokens": 40, "total_cost_usd": 0.5, "peak_context_tokens": 300},
    }
    usages[1].update({FIRST_READ: 0, FIRST_CREATION: 41_000})
    usages[2].update({FIRST_READ: 39_000, FIRST_CREATION: 2_100})
    machine.scenarios(
        {
            f"plan:{PLAN}": [*step_one_done(), {"usage": usages[1]}, {"result": {"summary": "Alpha written."}}],
            f"plan:{PLAN}/2": [
                {"sh": "test -e .evo-run/result.json && echo left || echo clean"},
                *step_two_done(),
                {"usage": usages[2]},
                {"result": {"summary": "Beta written."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        assert hub.last_heartbeat["features"] == [
            "session_per_step",
            "author_decisions",
            "agent_profiles",
            "plugin_runtimes",
            "environments",
            "agent_packs",
            "chat_decisions",
            "kg_sync",
            "lazy_chat_repos",
            "update_now",
            "merge_judge",
            "clones_checkouts",
            "autonomy",
            "agent_home",
            "doctor_report",
            "browser_install",
            "repoless_review",
            "reattach",
            "probe_change_arms",
            "context_repos",
            "limit_waits",
            "remote_probes",
        ]
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), session_per_step=True)
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    first, second = machine.starts()
    assert first["resume"] is None and second["resume"] is None, "each step starts a session of its own"
    assert first["session"] != second["session"]
    assert first["prompt"].startswith(f"You are running step 1 of the plan {PLAN} from the evo-agents hub, in an")
    assert "# Step 1: Alpha file" in first["prompt"] and "write a.txt" in first["prompt"]
    assert f"# Handoff of plan {PLAN}, revision 1, project {PROJECT}; for step 1" in first["prompt"]
    assert "do not run the plan, with the execute-plan skill or otherwise" in first["prompt"]
    assert "# Step 2: Beta file" in second["prompt"] and "write b.txt" in second["prompt"]
    assert "; for step 2" in second["prompt"] and "### Step 1: Alpha file (done)" in second["prompt"]
    assert "Decision: kept it to one line." in second["prompt"], "the handoff carries the Decision lines verbatim"
    assert len(second["prompt"].encode()) <= runs.MAX_PROMPT_BYTES
    looked = next(item for item in machine.commands() if str(item["cmd"]).startswith("test -e .evo-run"))
    assert looked["stdout"].strip() == "clean", "the first session's result file is gone"
    assert hub.moves(run_id) == ["leased", "running", "verifying", "done"]
    assert hub.runs[run_id]["summary"] == "Step 1: Alpha written.\n\nStep 2: Beta written."
    usage = hub.runs[run_id]["usage"]
    assert usage["input_tokens"] == 17 and usage["cache_read_input_tokens"] == 140
    assert usage["total_cost_usd"] == 0.75, "each session's cost, added up"
    assert usage["peak_context_tokens"] == 900, "the largest session's, not a sum"
    assert [(item["step"], item["session_id"], item["run_id"]) for item in usage["sessions"]] == [
        ("1", first["session"], run_id),
        ("2", second["session"], run_id),
    ]
    assert usage["sessions"][1]["peak_context_tokens"] == 300
    assert [(item[FIRST_READ], item[FIRST_CREATION]) for item in usage["sessions"]] == [(0, 41_000), (39_000, 2_100)]
    assert (usage[FIRST_READ], usage[FIRST_CREATION]) == (0, 41_000), "the run's first session's, never a sum"
    record = machine.home.load_run(run_id)
    listed = [(item["step"], item["session_id"], item["status"]) for item in record["step_sessions"]]
    assert listed == [("1", first["session"], "done"), ("2", second["session"], "done")]
    assert all(item["started_at"] and item["ended_at"] for item in record["step_sessions"])
    texts = hub.texts(run_id)
    assert any("a new session for each step" in text for text in texts)
    assert any(text.startswith("The prompt of step 2 carries the handoff of the plan at revision") for text in texts)
    steps = {str(item["id"]): item["status"] for item in hub.plans[PLAN]["body"]["steps"]}
    assert steps == {"1": "done", "2": "done"}
    assert machine.origin("beta", "log", "--format=%s", "-1", "feat/beta") == f"run #{run_id} step 2: Beta file"


def test_session_per_step_ends_the_run_when_a_session_leaves_its_step_not_done(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"cli": ["step", "1", "in_progress"]},
                {"result": {"summary": "Could not write a.txt: the disk is read-only."}},
            ],
            f"plan:{PLAN}/2": [{"touch": str(machine.tmp / "second-session")}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), session_per_step=True)
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert len(machine.starts()) == 1 and not (machine.tmp / "second-session").exists()
    assert any("The session of step 1 ended with the step in_progress" in text for text in hub.texts(run_id))
    assert hub.runs[run_id]["summary"] == "Step 1: Could not write a.txt: the disk is read-only."
    assert [item["status"] for item in machine.home.load_run(run_id)["step_sessions"]] == ["in_progress"]


def test_session_per_step_sends_the_agent_back_to_its_step_then_fails_with_steps_left(machine):
    """With the claim's keep_going, the session of step 1 that ends its turn with the step in_progress and nothing to
    wait for is sent back to the step that many times; then the sessions end there, step 2 gets none, and the run
    fails with steps_left."""
    keep = runs.KEEP_GOING_TURNS
    nudges = {f"plan:{PLAN}/{turn}": [] for turn in range(2, keep + 2)}
    machine.scenarios(
        {
            f"plan:{PLAN}": [
                {"cli": ["step", "1", "in_progress"]},
                {"result": {"summary": "Could not write a.txt: the disk is read-only."}},
            ],
            **nudges,
            f"plan:{PLAN}/{keep + 2}": [{"touch": str(machine.tmp / "second-session")}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), session_per_step=True, keep_going=keep)
        assert await hub.wait_state(run_id, "done", "failed") == "failed", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    first, *again = machine.starts()
    assert len(again) == keep and not (machine.tmp / "second-session").exists()
    assert all(start["session"] == first["session"] for start in again), "the agent goes back in the step's session"
    assert again[0]["prompt"] == sessions.STEP_KEEP_GOING_PROMPT.replace("{steps}", "step 1")
    assert any("The session of step 1 ended with the step in_progress" in text for text in hub.texts(run_id))
    run = hub.runs[run_id]
    assert run["failure_cause"] == "steps_left", run
    assert "Could not write a.txt: the disk is read-only." in run["error"], "the agent's summary goes with the error"
    assert [item["status"] for item in machine.home.load_run(run_id)["step_sessions"]] == ["in_progress"]


def test_a_plan_run_whose_agent_stops_with_steps_left_is_sent_back_and_ends_done(machine):
    """Run 1575 of the hub: the agent ended its turn with a step to do and no decision open, and the run ended done
    with its plan unfinished. Now the agent goes back to the plan in its session, and the run ends once it is done."""
    machine.scenarios(
        {
            f"plan:{PLAN}": [*step_one_done(), {"say": "A command was declined, so I stopped. Tell me how to go on."}],
            f"plan:{PLAN}/2": [*step_two_done(), {"result": {"summary": "Both."}}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), keep_going=runs.KEEP_GOING_TURNS)
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    first, second = machine.starts()
    assert second["session"] == first["session"] and second["resume"], second
    assert second["prompt"] == KEEP_GOING_PROMPT.replace("{steps}", "step 2")
    assert any("it goes back to the plan in its session (1 of 3)" in text for text in hub.texts(run_id))
    assert hub.runs[run_id]["summary"] == "Both."
    assert machine.origin_rev("beta", "refs/heads/feat/beta") is not None


@pytest.mark.parametrize("leaves_work", [False, True])
def test_a_plan_run_left_on_another_branch_fails_only_when_that_branch_holds_commits_origin_lacks(machine, leaves_work):
    """Run 5122 of the hub: the agent merged its own PR from another branch and left the worktree there, with nothing
    origin lacks, and the run failed with branch_mismatch. Now only a branch with work origin lacks fails the run."""
    switch = [{"sh": "git -C alpha checkout -q -b side"}]
    if leaves_work:
        switch.append({"write": {"alpha/c.txt": "c\n"}})
    machine.scenarios({f"plan:{PLAN}": [*step_one_done(), *step_two_done(), *switch, {"result": {"summary": "Both."}}]})
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        found.update(run=run_id, hub=hub, state=await hub.wait_state(run_id, "done", "failed"))

    with_daemon(machine, run_it)
    run = found["hub"].runs[found["run"]]
    if leaves_work:
        assert found["state"] == "failed" and run["failure_cause"] == "branch_mismatch", run
        assert "is on refs/heads/side, not refs/heads/feat/alpha" in run["error"], run["error"]
    else:
        assert found["state"] == "done", (run, found["hub"].texts(found["run"]))
        assert any(
            "alpha is left on side with no commit origin lacks" in text for text in found["hub"].texts(found["run"])
        )


def end_ask() -> dict:
    """``ask`` with a third option, one that ends the run (``--end-option``)."""
    question = ask()
    question["cli"] += ["--option", "end=End the run:leave the steps for later", "--end-option", "end"]
    return question


@pytest.mark.parametrize("heartbeat", [True, False])
def test_a_plan_run_whose_owner_answers_with_an_option_that_ends_it_ends_done_with_its_steps_left(machine, heartbeat):
    """Hub runs #17514 and #17527: the owner answered "End the run", and the worker sent the agent back to
    the steps still pending until it asked again, so the owner had to cancel the runs. Now the agent's turn that takes
    the answer is its last, with ENDING_PROMPT, and the run ends done with no keep_going turn, its steps as they are
    and its summary naming them; whether the heartbeat says finish first or the answer's message alone does
    (``ends_run``)."""
    keep = runs.KEEP_GOING_TURNS
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"cli": ["step", "1", "in_progress"]}, {"write": {"alpha/half.txt": "half\n"}}, end_ask()],
            f"plan:{PLAN}/2": [{"result": {"summary": "Stopped: step 1 needs a macOS build node."}}],
            **{f"plan:{PLAN}/{turn}": [] for turn in range(3, keep + 4)},  # keep_going turns, which must not come
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        hub.quiet_finish = not heartbeat
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), keep_going=keep)
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        ending = {"key": "end", "label": "End the run", "description": "leave the steps for later", "ends_run": True}
        assert hub.decisions[1]["options"][-1] == ending
        assert hub.answer(1, "end") == run_id, "nothing resumes the run"
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert hub.moves(run_id) == ["leased", "running", "waiting", "running", "verifying", "done"]
    first, second = machine.starts()  # the turn that took the answer, and no keep_going turn after it
    assert second["resume"] == first["session"] and second["prompt"].startswith(ENDING_PROMPT), second["prompt"]
    assert "Chosen option: end." in second["prompt"]
    summary = hub.runs[run_id]["summary"]
    assert summary.startswith("Stopped: step 1 needs a macOS build node."), summary
    assert summary.endswith("with step(s) 1 of the plan still to do."), summary
    steps = {str(item["id"]): item["status"] for item in hub.plans[PLAN]["body"]["steps"]}
    assert steps == {"1": "in_progress", "2": "pending"}
    assert any("an option of a decision that ends the run" in text for text in hub.texts(run_id))
    assert not any("goes back to the plan" in text for text in hub.texts(run_id))
    pushed = machine.origin_rev("alpha", "refs/heads/feat/alpha")
    assert pushed is not None and "half.txt" in machine.origin("alpha", "ls-tree", "--name-only", pushed)


def test_a_parked_plan_run_whose_owner_answers_with_an_option_that_ends_it_is_done_and_not_resumed(machine):
    """Hub run #17554: answering a parked run's "end the run" queued a resume, which had to be cancelled.
    Now the hub ends the parked run done, and no run claims its session again."""
    machine.scenarios({f"plan:{PLAN}": [{"cli": ["step", "1", "in_progress"]}, end_ask()]})
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), keep_going=runs.KEEP_GOING_TURNS)
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        hub.park(run_id)
        await wait_for(lambda: run_id not in daemon.runs or daemon.runs[run_id].ended, "the worker to let it go")
        assert hub.answer(1, "end") == run_id, "nothing resumes the run"
        await asyncio.sleep(1.0)  # a few heartbeats and claims: no run is queued, none starts
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert hub.runs[run_id]["state"] == "done" and list(hub.runs) == [run_id]
    assert len(machine.starts()) == 1


def test_a_plan_run_whose_agent_keeps_stopping_with_steps_left_pushes_and_fails(machine):
    """An agent that ends keep_going turns in a row after the first with the same steps to do: the run pushes what it
    did, so the next run goes on from it, and fails with steps_left for its triage, never done."""
    keep = runs.KEEP_GOING_TURNS
    nudges = {f"plan:{PLAN}/{turn}": [] for turn in range(2, keep + 3)}
    machine.scenarios({f"plan:{PLAN}": [*step_one_done(), {"write": {"beta/half.txt": "half\n"}}], **nudges})
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), keep_going=keep)
        assert await hub.wait_state(run_id, "done", "failed") == "failed", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    assert len(machine.starts()) == 1 + keep
    run = hub.runs[run_id]
    assert run["failure_cause"] == "steps_left" and "step(s) 2 of the plan to do" in run["error"], run
    pushed = machine.origin_rev("beta", "refs/heads/feat/beta")
    assert pushed is not None and "half.txt" in machine.origin("beta", "ls-tree", "--name-only", pushed)


def test_session_per_step_waits_for_a_decision_in_the_session_of_its_step(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"cli": ["step", "1", "in_progress"]}, ask()],
            f"plan:{PLAN}/2": [*step_one_done(), {"result": {"summary": "Alpha after the answer."}}],
            f"plan:{PLAN}/3": [*step_two_done(), {"result": {"summary": "Beta."}}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()), session_per_step=True)
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        hub.answer(1, "yes")
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    asked, answered, step_two = machine.starts()
    assert answered["resume"] == asked["session"], "the answer goes to the session of step 1"
    assert answered["prompt"].startswith(sessions.STEP_ANSWER_PROMPT.replace("{key}", "1"))
    assert "Answer to decision #1 (deploy)" in answered["prompt"]
    assert step_two["resume"] is None and step_two["session"] != asked["session"], "step 2 gets a new session"
    assert hub.moves(run_id) == ["leased", "running", "waiting", "running", "verifying", "done"]
    usage = hub.runs[run_id]["usage"]
    assert [(item["step"], item["session_id"]) for item in usage["sessions"]] == [
        ("1", asked["session"]),
        ("2", step_two["session"]),
    ]


def test_session_per_step_resumes_a_parked_run_in_the_session_of_its_step(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"cli": ["step", "1", "in_progress"]}, ask()],
            f"plan:{PLAN}/resume": [*step_one_done(), {"result": {"summary": "Alpha after the wait."}}],
            f"plan:{PLAN}/2": [*step_two_done(), {"result": {"summary": "Beta."}}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        parked = hub.queue_plan_run(PLAN, run_repos(plan_body()), session_per_step=True)
        assert await hub.wait_state(parked, "waiting", "done", "failed") == "waiting", hub.texts(parked)
        hub.park(parked)
        await wait_for(lambda: parked not in daemon.runs, "the parked run to free its slot")
        resumed = hub.answer(1, "yes")
        assert hub.runs[resumed]["spec"]["session_per_step"] is True
        assert await hub.wait_state(resumed, "done", "failed") == "done", (hub.runs[resumed], hub.texts(resumed))
        found.update(parked=parked, resumed=resumed, hub=hub)

    with_daemon(machine, run_it)
    parked, resumed, hub = found["parked"], found["resumed"], found["hub"]
    asked, again, step_two = machine.starts()
    assert again["run"] == resumed and again["resume"] == asked["session"], "step 1 goes on in its session"
    assert f"goes on now as run #{resumed}, in the session of step 1" in again["prompt"]
    assert "Answer to decision #1 (deploy)" in again["prompt"]
    assert step_two["run"] == resumed and step_two["resume"] is None and "# Step 2: Beta file" in step_two["prompt"]
    record = machine.home.load_run(resumed)
    listed = [(item["step"], item["session_id"], item["run_id"]) for item in record["step_sessions"]]
    assert listed == [
        ("1", asked["session"], parked),
        ("1", asked["session"], resumed),
        ("2", step_two["session"], resumed),
    ]
    assert [item["step"] for item in hub.runs[resumed]["usage"]["sessions"]] == ["1", "1", "2"]
    assert hub.runs[resumed]["summary"] == "Step 1: Alpha after the wait.\n\nStep 2: Beta."


def test_session_per_step_resumes_a_run_parked_on_a_later_step_in_the_session_of_that_step(machine):
    """Runs #1664, #1669 and #1675 went on with step 6 in the session of step 1, the one the hub held for the run."""
    machine.scenarios(
        {
            f"plan:{PLAN}": [*step_one_done(), {"result": {"summary": "Alpha."}}],
            f"plan:{PLAN}/2": [{"cli": ["step", "2", "in_progress"]}, ask("2")],
            f"plan:{PLAN}/resume": [*step_two_done(), {"result": {"summary": "Beta after the wait."}}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        parked = hub.queue_plan_run(PLAN, run_repos(plan_body()), session_per_step=True)
        assert await hub.wait_state(parked, "waiting", "done", "failed") == "waiting", hub.texts(parked)
        hub.park(parked)
        await wait_for(lambda: parked not in daemon.runs, "the parked run to free its slot")
        hub.runs[parked]["session_id"] = machine.starts()[0]["session"]  # as the hub holds it: the first one reported
        resumed = hub.answer(1, "yes")
        assert await hub.wait_state(resumed, "done", "failed") == "done", (hub.runs[resumed], hub.texts(resumed))
        found.update(resumed=resumed)

    with_daemon(machine, run_it)
    step_one, asked, again = machine.starts()
    assert asked["session"] != step_one["session"], "step 2 had a session of its own"
    assert again["run"] == found["resumed"] and again["resume"] == asked["session"], "step 2 goes on in its session"
    assert "in the session of step 2" in again["prompt"]


def test_a_plan_run_without_session_per_step_keeps_one_session(machine):
    machine.scenarios(
        {
            f"plan:{PLAN}": [*step_one_done(), *step_two_done(), {"result": {"summary": "Both."}}],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    (only,) = machine.starts()
    assert only["prompt"] == run_prompts.build_plan_prompt(plan_body(), run_repos(plan_body()))
    assert hub.runs[run_id]["summary"] == "Both." and "step_sessions" not in machine.home.load_run(run_id)


def test_a_plan_run_resumed_after_a_decision_reports_every_turn_and_the_first_request_of_its_first(machine):
    """A run whose agent went on after its owner answered reports the usage of both turns: the tokens added up, and
    Claude Code's total_cost_usd, the session's running total, as the last turn says it (run 489 of the hub reported
    the second turn's tokens alone)."""
    first_turn = {"input_tokens": 12, "output_tokens": 100, "total_cost_usd": 0.5989, FIRST_READ: 0}
    first_turn[FIRST_CREATION] = 41_000
    second_turn = {"input_tokens": 3, "output_tokens": 40, "total_cost_usd": 0.6448, FIRST_READ: 39_000}
    second_turn[FIRST_CREATION] = 500
    machine.scenarios(
        {
            f"plan:{PLAN}": [{"cli": ["step", "1", "in_progress"]}, {"usage": first_turn}, ask()],
            f"plan:{PLAN}/2": [
                *step_one_done(),
                *step_two_done(),
                {"usage": second_turn},
                {"result": {"summary": "Both."}},
            ],
        }
    )
    found = {}

    async def run_it(hub: FakeHub, daemon: Daemon):
        run_id = hub.queue_plan_run(PLAN, run_repos(plan_body()))
        assert await hub.wait_state(run_id, "waiting", "done", "failed") == "waiting", hub.texts(run_id)
        hub.answer(1, "yes")
        assert await hub.wait_state(run_id, "done", "failed") == "done", (hub.runs[run_id], hub.texts(run_id))
        found.update(run=run_id, hub=hub)

    with_daemon(machine, run_it)
    run_id, hub = found["run"], found["hub"]
    first, second = machine.starts()
    assert second["resume"] == first["session"]
    usage = hub.runs[run_id]["usage"]
    assert (usage["input_tokens"], usage["output_tokens"]) == (15, 140), "the tokens of both turns, added up"
    assert usage["total_cost_usd"] == 0.6448, "the session's running total, which holds the first turn's cost"
    assert (usage[FIRST_READ], usage[FIRST_CREATION]) == (0, 41_000), "the session's first request: its first turn's"


# A step run pushing to the branch its plan's runs share, which another step run moved on (plan super-board-parity-2, a5)


async def _push_step(path: Path, replay: gitops.Replay) -> gitops.Pushed:
    return await gitops.push(path, "main", protected=(), kind="step", replay=replay)


def test_step_replay_puts_the_runs_commit_on_top_of_the_branch_and_runs_the_verify_again(machine):
    path = machine.checkouts["alpha"]
    mine = commit_file(path, "mine.txt")
    tip = move_origin(machine, "alpha", "theirs.txt")
    seen = []

    async def verify(head: str) -> str | None:
        seen.append((head, (path / "theirs.txt").exists()))
        return None

    pushed = asyncio.run(_push_step(path, replay_rules(machine, verify)))
    new = git("rev-parse", "HEAD", cwd=path)
    assert (pushed.branch, pushed.default, pushed.changed, pushed.onto, pushed.replayed_from) == (
        "main",
        False,
        True,
        tip,
        mine,
    )
    assert new != mine and git("rev-parse", "HEAD^", cwd=path) == tip
    assert seen == [(new, True)], "the verify ran again at the replayed head"
    assert machine.origin_rev("alpha", "refs/heads/main") == new


def test_step_replay_fails_with_a_conflict_only_when_the_replay_conflicts_and_keeps_the_work_aside(machine):
    path = machine.checkouts["alpha"]
    mine = commit_file(path, "same.txt", "mine\n")
    tip = move_origin(machine, "alpha", "same.txt")

    async def go():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_step(path, replay_rules(machine))
        return conflict.value

    conflict = asyncio.run(go())
    assert "conflict in same.txt" in str(conflict)
    assert machine.origin_rev("alpha", "refs/heads/evo-run/7") == mine
    assert machine.origin_rev("alpha", "refs/heads/main") == tip, "the branch was not touched"


def test_step_replay_fails_when_the_steps_verify_fails_on_the_new_head(machine):
    path = machine.checkouts["alpha"]
    mine = commit_file(path, "mine.txt")
    tip = move_origin(machine, "alpha", "theirs.txt")

    async def verify(head: str) -> str | None:
        return "`make check` exited 1"

    async def go():
        with pytest.raises(gitops.PushConflict) as conflict:
            await _push_step(path, replay_rules(machine, verify))
        return conflict.value

    assert "the verify run again there failed" in str(asyncio.run(go()))
    assert git("rev-parse", "HEAD", cwd=path) == mine
    assert machine.origin_rev("alpha", "refs/heads/main") == tip


def test_a_plan_runs_claude_session_is_not_offered_monitor_and_other_kinds_keep_their_list(tmp_path):
    from evo_agents.hub import author
    from evo_agents.worker.runtimes import claude_code
    from tests.worker.test_budget import claude, command_of
    from tests.worker.test_runtimes import _samples

    planned = claude(tmp_path, _samples, kind="plan")
    planned.options = planned.build_options("/opt/bin/claude")
    assert planned.options.disallowed_tools == list(claude_code.PLAN_DISALLOWED_TOOLS) == ["Monitor"]
    command = command_of(planned)
    assert command[command.index("--disallowedTools") + 1] == "Monitor"
    assert "background on this machine needs no watch" in claude_code.PLAN_WAIT_NOTE

    for kind, kept in (("step", []), ("review", []), ("chat", [*author.QUESTION_TOOLS, "Monitor"])):
        other = claude(tmp_path, _samples, kind=kind)
        other.options = other.build_options("/opt/bin/claude")
        assert other.options.disallowed_tools == kept, kind
        assert "Monitor" not in command_of(other), kind
