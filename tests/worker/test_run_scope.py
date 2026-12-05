"""The scope of a run's agent (``evo_agents.worker.runner.scope``, docs/workers.md "Run scope"): where it goes (the slice
of the worker's service under a systemd user manager with cgroup v2 and the memory controller, and nowhere without
them), its memory limit (the worker's share of the room, or EVO_WORKER_RUN_MEMORY_MB), the busctl call the launcher
makes with its own pid before it execs the runtime, an OOM kill in the scope that ends the run ``out_of_memory``, and
its stop when the run ends but not when it is parked. The cgroup tree, /proc, busctl and systemctl are fakes of the
test: nothing here asks this machine's user manager. Linux only.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from evo_agents.hub.runs import core as runs
from evo_agents.worker.runner import scope as run_scope
from evo_agents.worker.runtimes import common

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="run scopes are of Linux alone")

MANAGER = "user.slice/user-1000.slice/user@1000.service"
SLICE = f"{MANAGER}/evo.slice/evo-agents.slice/evo-agents-workers.slice"
GB = 1024 * 1024 * 1024


class Tree:
    """A fake /sys/fs/cgroup, /proc and PATH: the daemon in ``evo-agents-worker.service`` of the workers' slice."""

    def __init__(
        self, root: Path, *, own: str = f"{SLICE}/evo-agents-worker.service", controllers: str = "memory pids"
    ):
        self.cgroups = root / "cgroup"
        self.proc = root / "proc"
        self.bin = root / "bin"
        for path in (self.cgroups, self.proc / "self", self.bin):
            path.mkdir(parents=True)
        (self.cgroups / "cgroup.controllers").write_text("cpu memory pids\n")
        (self.proc / "self" / "cgroup").write_text(f"0::/{own}\n")
        (self.proc / "meminfo").write_text(f"MemTotal:       {16 * 1024 * 1024} kB\n")
        (self.cgroups / own).mkdir(parents=True)
        self.slice = self.cgroups / SLICE
        self.slice.mkdir(parents=True, exist_ok=True)
        (self.slice / "cgroup.controllers").write_text(controllers + "\n")
        (self.cgroups / MANAGER / "app.slice").mkdir(parents=True, exist_ok=True)
        (self.cgroups / MANAGER / "app.slice" / "cgroup.controllers").write_text(controllers + "\n")
        for name in ("busctl", "systemctl"):
            self.tool(name, "exit 0")
        self.env = {"PATH": str(self.bin), "XDG_RUNTIME_DIR": str(root / "run")}

    def tool(self, name: str, body: str) -> Path:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def place(self, **changes):
        values = {"proc": self.proc, "cgroups": self.cgroups, "platform": "linux", **changes}
        env = values.pop("env", self.env)
        return run_scope.place(env, **values)


def test_the_scopes_go_in_the_slice_of_the_workers_service(tmp_path):
    tree = Tree(tmp_path)
    found = tree.place()
    assert found is not None
    assert (found.slice_name, found.slice_dir) == ("evo-agents-workers.slice", tree.slice)
    assert found.busctl == str(tree.bin / "busctl") and found.systemctl == str(tree.bin / "systemctl")


def test_a_daemon_in_no_slice_of_its_own_puts_them_in_app_slice(tmp_path):
    tree = Tree(tmp_path, own=f"{MANAGER}/app.slice/app-lumen.scope")
    found = tree.place()
    assert found is not None and found.slice_name == "app.slice"


@pytest.mark.parametrize(
    "case",
    ["macos", "no user manager", "no cgroup v2", "no memory controller", "no busctl", "no bus"],
)
def test_a_machine_without_what_a_scope_needs_keeps_the_process_group(tmp_path, case):
    own = "system.slice/evo-agents-worker.service" if case == "no user manager" else f"{SLICE}/x.service"
    tree = Tree(tmp_path, own=own, controllers="pids" if case == "no memory controller" else "memory pids")
    changes: dict = {}
    if case == "macos":
        changes["platform"] = "darwin"
    elif case == "no cgroup v2":
        (tree.cgroups / "cgroup.controllers").unlink()
    elif case == "no busctl":
        (tree.bin / "busctl").unlink()
    elif case == "no bus":
        changes["env"] = {"PATH": str(tree.bin)}
    assert tree.place(**changes) is None
    assert run_scope.spec(None, 9, 2048) == {}


def test_the_limit_is_the_workers_share_of_the_slices_ceiling(tmp_path):
    tree = Tree(tmp_path)
    found = tree.place()
    assert found is not None

    def limit(env=None):
        return run_scope.memory_max_mb(found, env or {}, cgroups=tree.cgroups, proc=tree.proc)

    assert limit() == 16 * 1024  # no memory.high nor memory.max: the machine's MemTotal, one worker
    (tree.slice / "memory.max").write_text("max\n")
    (tree.slice / "memory.high").write_text(f"{12 * GB}\n")
    (tree.cgroups / MANAGER / "memory.max").write_text(f"{10 * GB}\n")  # an ancestor's is less: it wins
    assert limit() == 10 * 1024
    (tree.slice / "evo-agents-worker-codex.service").mkdir()
    (tree.slice / "evo-agents-worker-lumen.service").mkdir()
    (tree.slice / "evo-agents-run-4-77.scope").mkdir()  # a run's scope is no worker
    assert limit() == run_scope.RUN_MEMORY_MIN_MB  # a third of 10 GB is less than the floor: the floor
    (tree.slice / "memory.high").write_text("max\n")
    (tree.cgroups / MANAGER / "memory.max").write_text(f"{24 * GB}\n")
    assert limit() == 8 * 1024  # a third of 24 GB is over it: the share
    (tree.cgroups / MANAGER / "memory.max").write_text(f"{2 * GB}\n")
    assert limit() == 2 * 1024  # the floor never goes over the ceiling
    assert limit({run_scope.MEMORY_VARIABLE: "3000"}) == 3000
    assert limit({run_scope.MEMORY_VARIABLE: "0"}) is None


def test_pytest_n_auto_starts_the_workers_the_scope_has_room_for():
    assert run_scope.xdist_env(4096, {}) == {run_scope.XDIST_VARIABLE: "1"}
    assert run_scope.xdist_env(6144, {}) == {run_scope.XDIST_VARIABLE: "3"}
    assert run_scope.xdist_env(16 * 1024, {}) == {run_scope.XDIST_VARIABLE: "9"}
    assert run_scope.xdist_env(1024, {}) == {run_scope.XDIST_VARIABLE: "1"}  # one at least
    assert run_scope.xdist_env(None, {}) == {}  # no limit: pytest-xdist counts the cores
    assert run_scope.xdist_env(4096, {run_scope.XDIST_VARIABLE: "6"}) == {}  # the owner's number stays


def test_the_call_makes_a_scope_of_the_run_with_the_launchers_pid(tmp_path):
    found = Tree(tmp_path).place()
    assert found is not None
    argv = run_scope.call(found, 12, 4096)
    assert argv[:7] == [
        found.busctl,
        "--user",
        "call",
        "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1",
        "org.freedesktop.systemd1.Manager",
        "StartTransientUnit",
    ]
    assert argv[8:11] == ["evo-agents-run-12-{pid}.scope", "fail", "5"]
    properties = argv[11:-1]
    assert properties[:4] == ["PIDs", "au", "1", "{pid}"]
    assert properties[properties.index("MemoryMax") + 2] == str(4096 * 1024 * 1024)
    assert properties[properties.index("MemorySwapMax") + 2] == "0"
    assert properties[properties.index("Slice") + 2] == "evo-agents-workers.slice"
    assert "MemoryMax" not in run_scope.call(found, 12, None)
    spec = json.loads(run_scope.spec(found, 12, 4096)[run_scope.VARIABLE])
    assert spec == {"unit": "evo-agents-run-12-{pid}.scope", "argv": argv}
    assert run_scope.unit_pattern(12) == "evo-agents-run-12-*.scope"


def a_spec(tree: Tree, log: Path) -> str:
    busctl = tree.tool("busctl", f'echo "$*" >> "{log}"\nexit 1')  # a call that fails: the agent goes on as it was
    found = tree.place()
    assert found is not None and found.busctl == str(busctl)
    return run_scope.spec(found, 12, 2048)[run_scope.VARIABLE]


def test_the_launcher_makes_the_call_with_its_own_pid_and_execs_the_runtime_without_it(tmp_path):
    tree = Tree(tmp_path)
    log = tmp_path / "busctl.log"
    pid_file = tmp_path / "pid"
    env = {**os.environ, run_scope.VARIABLE: a_spec(tree, log)}
    argv = common.new_session_argv(pid_file, "/bin/sh", "-c", 'echo "pid=$$ spec=${EVO_RUN_SCOPE:-none}"')

    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=True)

    pid = pid_file.read_text()
    assert done.stdout.strip() == f"pid={pid} spec=none"
    call = log.read_text().split()
    assert f"evo-agents-run-12-{pid}.scope" in call and call[call.index("PIDs") + 3] == pid


def test_a_runtime_started_without_the_launcher_joins_its_scope_too(tmp_path):
    tree = Tree(tmp_path)
    log = tmp_path / "busctl.log"
    env = {**os.environ, run_scope.VARIABLE: a_spec(tree, log)}
    command = ["/bin/sh", "-c", 'echo "pid=$$ spec=${EVO_RUN_SCOPE:-none}"']
    assert common.scoped_argv(command, {}) == command

    done = subprocess.run(common.scoped_argv(command, env), env=env, capture_output=True, text=True, timeout=30)

    pid = done.stdout.strip().removeprefix("pid=").removesuffix(" spec=none")
    assert done.returncode == 0 and pid.isdigit()
    assert f"evo-agents-run-12-{pid}.scope" in log.read_text()


class Systemctl:
    """A fake of ``systemctl --user`` for ``run_scope``: its failed units and their Result, and what it was asked."""

    def __init__(self, failed: dict[str, str]):
        self.failed = failed
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        args = argv[2:]
        self.calls.append(args)
        out = ""
        if args[0] == "list-units":
            out = "".join(f"{unit} loaded failed failed the agent\n" for unit in self.failed)
        elif args[0] == "show":
            out = self.failed.get(args[-1], "") + "\n"
        return subprocess.CompletedProcess(argv, 0, out, "")


@pytest.mark.parametrize(
    ("version", "keeps"), [("systemd 255 (255.4-1ubuntu8.18)", True), ("systemd 249 (249.11)", False)]
)
def test_a_systemd_whose_scopes_take_oom_policy_keeps_the_agent_when_a_command_is_killed(tmp_path, version, keeps):
    tree = Tree(tmp_path)
    tree.tool("systemctl", f'[ "$1" = --version ] && echo "{version}" && echo "+PAM +AUDIT"\nexit 0')
    found = tree.place()
    assert found is not None and found.keeps_agent is keeps
    properties = run_scope.call(found, 12, 4096)[11:-1]
    if keeps:  # systemd 253 and later: a command the kernel kills ends 137, and the scope and the agent go on
        assert properties[properties.index("OOMPolicy") + 1 : properties.index("OOMPolicy") + 3] == ["s", "continue"]
        assert run_scope.call(found, 12, 4096)[10] == "6"
    else:  # systemd 249 refuses OOMPolicy on a scope ("Unknown assignment"): the call would fail and give no limit
        assert "OOMPolicy" not in properties


def test_a_kill_in_a_scope_that_keeps_its_agent_fails_the_run_only_when_the_agent_failed(tmp_path):
    tree = Tree(tmp_path)
    tree.tool("systemctl", '[ "$1" = --version ] && echo "systemd 255 (255.4)"\nexit 0')
    found = tree.place()
    assert found is not None and found.keeps_agent
    scope = tree.slice / "evo-agents-run-12-77.scope"
    scope.mkdir()
    (scope / "memory.events").write_text("low 0\nhigh 0\nmax 31\noom 1\noom_kill 1\noom_group_kill 0\n")
    (tree.slice / "evo-agents-run-13-78.scope").mkdir()  # another run's scope, with no kill
    assert run_scope.kills_in(found, 12) == 1 and run_scope.kills_in(found, 13) == 0
    none_failed = Systemctl({})
    assert not run_scope.oom_killed_now(found, 12, {}, run=none_failed)  # a command was killed, the agent went on
    assert run_scope.oom_killed_now(found, 12, {}, agent_failed=True, run=none_failed)  # the kill took the agent
    assert not run_scope.oom_killed_now(
        found, 13, {}, agent_failed=True, run=none_failed
    )  # it failed for another cause


def test_an_oom_kill_in_the_scope_is_seen_and_the_failed_scope_reset(tmp_path):
    found = Tree(tmp_path).place()
    killed = Systemctl({"evo-agents-run-12-77.scope": "oom-kill"})
    assert run_scope.oom_killed_now(found, 12, {}, run=killed)
    assert ["reset-failed", "evo-agents-run-12-77.scope"] in killed.calls
    assert killed.calls[0][-1] == "evo-agents-run-12-*.scope"
    assert not run_scope.oom_killed_now(found, 12, {}, run=Systemctl({"evo-agents-run-12-78.scope": "exit-code"}))
    assert not run_scope.oom_killed_now(found, 12, {}, run=Systemctl({}))
    assert not run_scope.oom_killed_now(None, 12, {}, run=killed)


def test_stop_stops_every_scope_of_the_run(tmp_path):
    found = Tree(tmp_path).place()
    systemctl = Systemctl({})
    run_scope.stop_now(found, 12, {}, run=systemctl)
    assert systemctl.calls == [["stop", "evo-agents-run-12-*.scope"], ["reset-failed", "evo-agents-run-12-*.scope"]]


def test_an_agent_the_kernel_killed_in_its_scope_fails_out_of_memory(monkeypatch, tmp_path):
    pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")
    from evo_agents.worker.runner.agent import Agent
    from evo_agents.worker.runner.common import RunFailed

    assert "out_of_memory" in runs.FAILURE_CAUSES
    killed = {"now": False}
    asked: list[bool] = []

    async def oom_killed(found, run_id, env, *, agent_failed=False):
        assert run_id == 12
        asked.append(agent_failed)
        return killed["now"]

    monkeypatch.setattr(run_scope, "oom_killed", oom_killed)

    class Fake:
        scope = Tree(tmp_path).place()
        scope_limit_mb = 2048
        run = type("R", (), {"id": 12, "daemon": type("D", (), {"env": {}})()})()

    asyncio.run(Agent.out_of_memory(Fake()))  # type: ignore[arg-type]
    killed["now"] = True
    with pytest.raises(RunFailed) as caught:
        asyncio.run(Agent.out_of_memory(Fake()))  # type: ignore[arg-type]
    assert caught.value.fields == {"cause": "out_of_memory"}
    assert "2048 MB" in caught.value.error
    killed["now"] = False
    asyncio.run(Agent.out_of_memory(Fake(), agent_failed=True))  # type: ignore[arg-type]
    assert asked == [False, False, True]  # the failure path asks whether the kill took the agent


def test_the_scope_stops_when_the_run_ends_but_not_when_it_is_parked(monkeypatch):
    pytest.importorskip("aiohttp", reason="the daemon needs the worker extra, evo-ak[worker]")
    from evo_agents.worker.runner.context import Run

    stopped: list[int] = []

    async def stop(run_id, env=None):
        stopped.append(run_id)

    monkeypatch.setattr(run_scope, "stop", stop)

    class Fake:
        id = 12
        parked = True
        daemon = type("D", (), {"env": {}})()

    asyncio.run(Run._stop_scope(Fake()))  # type: ignore[arg-type]
    assert stopped == []
    Fake.parked = False
    asyncio.run(Run._stop_scope(Fake()))  # type: ignore[arg-type]
    assert stopped == [12]
