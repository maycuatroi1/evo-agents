"""The scope of a run's agent (Linux with a systemd user manager and cgroup v2; docs/workers.md, "Run scope").

The agent of a run, and every process it starts, runs in a transient scope of the user's manager of its own,
``evo-agents-run-<run>-<pid>.scope`` (the name ``selfupdate.detached`` gives the scopes of parked runs, so its tidying
finds them too), in the slice of the daemon's service, with ``MemoryMax`` at the run's share of the room
(``memory_max_mb``) and no swap. The daemon stays in its service: when a run's tests take more memory than the share,
the kernel kills in that scope alone, and the daemon goes on sending heartbeats for the runs of the machine.

What the kernel kills is a command of the agent (``worker.oom`` scores them above its CLI), and the agent goes on: its
command ends with exit 137 and it can run it again smaller. That needs the scope's ``OOMPolicy=continue``
(``Place.keeps_agent``, systemd OOM_POLICY_SINCE and later): with systemd's default ``stop`` the kill of one command
stopped the whole scope, the agent's CLI with it, and failed the run (runs #17287 and #17487 of 2026-12-04 saw their
command's exit 137, then died). The run ends ``failed`` with the cause ``out_of_memory`` (``oom_killed``) when its agent
was killed: by systemd's stop where scopes take no ``OOMPolicy``, else when the agent failed after a kill in its scope.
A run that is over on this worker (done, failed, cancelled, lost) stops its scopes (``stop``), so none of its processes
lives on; a parked run keeps them, so the background jobs its wait is for go on.

The agent joins the scope itself, before it runs anything: the daemon puts the busctl call that makes it in the
agent's environment (VARIABLE, ``spec``), and the launcher of ``runtimes.common`` takes it out and makes the call with
its own pid before it execs the runtime. A call that fails, or a machine without the conditions (macOS, no user
manager over the daemon, no cgroup v2, no busctl or systemctl, the memory controller not delegated) leaves the agent
in its process group as before. Standard library only.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from evo_agents.worker import platform as platforms

VARIABLE = "EVO_RUN_SCOPE"  # the agent's environment: the call that puts it in its scope, which its launcher takes out
SWITCH = "EVO_WORKER_RUN_SCOPE"  # "off" in the daemon's environment: no run gets a scope (the tests' daemons)
MEMORY_VARIABLE = "EVO_WORKER_RUN_MEMORY_MB"  # wins over the share: the MemoryMax of every run's scope, 0 for none
XDIST_VARIABLE = "PYTEST_XDIST_AUTO_NUM_WORKERS"  # the workers `pytest -n auto` starts (pytest-xdist)
AGENT_ROOM_MB = 1536  # of a scope's MemoryMax, for the agent's CLI and a local Postgres beside its tests
XDIST_WORKER_MB = 1536  # what one pytest-xdist worker of the hub's tests takes, about: three of them took 4682 MB
# at most, one 2340 MB, in drift_check of run #17287's change (evo-worker-01, 2026-12-05)
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC = Path("/proc")
USER_MANAGER = re.compile(r"/user@\d+\.service/")
WORKER_SERVICE = re.compile(r"evo-agents-worker(?:-[^/]+)?\.service")  # service.unit_name's
DEFAULT_SLICE = "app.slice"  # of the user's manager, for a daemon in none of its slices
RUN_MEMORY_MIN_MB = 4096  # never less, whatever the share, unless the ceiling is: the agent's CLI beside one typecheck
# or test run (runs 4225, 4312, 4319 and 4320 of m1-msp, 2026-12-03 and 04, were killed at 1024 to 1638 MB)
OOM_POLICY_SINCE = 253  # the first systemd whose scopes take OOMPolicy (249 refuses it: "Unknown assignment")
MB = 1024 * 1024
CALL_TIMEOUT = 15.0  # seconds of a systemctl call
PID = "{pid}"  # in the call: the launcher's pid, which is the agent's once it execs


def unit_pattern(run_id: int) -> str:
    """The scopes of run ``run_id``, as systemctl matches them."""
    return f"evo-agents-run-{int(run_id)}-*.scope"


def unit_name(run_id: int, pid: int | str) -> str:
    return f"evo-agents-run-{int(run_id)}-{pid}.scope"


@dataclass(frozen=True)
class Place:
    """Where the scopes of runs go: the slice (its name and cgroup directory) of the user manager over the daemon."""

    slice_name: str
    slice_dir: Path
    busctl: str
    systemctl: str
    keeps_agent: bool = False  # its scopes take OOMPolicy=continue: a kill in one leaves the agent's CLI running


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _own_cgroup(proc: Path) -> str | None:
    for line in (_read(proc / "self" / "cgroup") or "").splitlines():
        if line.startswith("0::"):
            return line[3:].strip() or "/"
    return None


@functools.lru_cache(maxsize=8)
def systemd_version(systemctl: str, path: str) -> int:
    """The version of the systemd that ``systemctl --version`` names (its first line, ``systemd 255 (255.4-...)``), 0
    when it names none."""
    try:
        done = subprocess.run(
            [systemctl, "--version"],
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT,
            env={"PATH": path},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    found = re.match(r"systemd (\d+)\b", done.stdout or "")
    return int(found.group(1)) if found and done.returncode == 0 else 0


def place(
    env: Mapping[str, str], *, proc: Path = PROC, cgroups: Path = CGROUP_ROOT, platform: str | None = None
) -> Place | None:
    """Where this daemon's runs get their scopes, or None when they get none (the module docstring's conditions)."""
    if (env.get(SWITCH) or "").strip().lower() == "off":
        return None
    if not platforms.of(platform).linux or not (cgroups / "cgroup.controllers").is_file():
        return None
    own = _own_cgroup(proc)
    if own is None or not USER_MANAGER.search(f"{own}/"):
        return None
    path = env.get("PATH") or os.defpath
    busctl, systemctl = shutil.which("busctl", path=path), shutil.which("systemctl", path=path)
    if busctl is None or systemctl is None:
        return None
    if not env.get("XDG_RUNTIME_DIR") and not env.get("DBUS_SESSION_BUS_ADDRESS"):
        return None  # busctl --user finds no bus of the user's manager
    directory = cgroups / own.lstrip("/")
    parent = directory.parent
    if parent.name.endswith(".slice") and USER_MANAGER.search(f"/{parent.relative_to(cgroups)}/"):
        slice_name, slice_dir = parent.name, parent
    else:
        manager = directory
        while manager != cgroups and not re.fullmatch(r"user@\d+\.service", manager.name):
            manager = manager.parent
        slice_name, slice_dir = DEFAULT_SLICE, manager / DEFAULT_SLICE
    if "memory" not in (_read(slice_dir / "cgroup.controllers") or "").split():
        return None  # the user's manager has not the memory controller: a scope would hold no limit
    keeps_agent = systemd_version(systemctl, path) >= OOM_POLICY_SINCE
    return Place(slice_name, slice_dir, busctl, systemctl, keeps_agent)


def _number(text: str | None) -> int | None:
    value = (text or "").strip()
    return int(value) if value.isdigit() else None


def ceiling_mb(slice_dir: Path, *, cgroups: Path = CGROUP_ROOT, proc: Path = PROC) -> float | None:
    """The least ``memory.high`` or ``memory.max`` of ``slice_dir`` and its ancestors, else the machine's MemTotal; in
    MB, None when nothing says."""
    least: int | None = None
    directory = slice_dir
    while True:
        for name in ("memory.high", "memory.max"):
            value = _number(_read(directory / name))
            if value and (least is None or value < least):
                least = value
        if directory == cgroups or cgroups not in directory.parents:
            break
        directory = directory.parent
    if least is not None:
        return least / MB
    for line in (_read(proc / "meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            return int(parts[1]) / 1024 if len(parts) > 1 and parts[1].isdigit() else None
    return None


def workers_in(slice_dir: Path) -> int:
    """The worker services in the slice (``evo-agents-worker[-<agent>].service``), at least 1: this one."""
    try:
        names = [path.name for path in slice_dir.iterdir() if path.is_dir()]
    except OSError:
        return 1
    return max(1, sum(1 for name in names if WORKER_SERVICE.fullmatch(name)))


def memory_max_mb(
    found: Place, env: Mapping[str, str], *, cgroups: Path = CGROUP_ROOT, proc: Path = PROC
) -> int | None:
    """The MemoryMax of a run's scope, in MB: ``$EVO_WORKER_RUN_MEMORY_MB`` when set (0: none), else the worker's
    share of the slice's ceiling, ``max(RUN_MEMORY_MIN_MB, ceiling_mb / workers_in)`` and never over the ceiling;
    None for no limit. The workers of a slice are mostly idle, so the floor matters more than the share."""
    told = (env.get(MEMORY_VARIABLE) or "").strip()
    if told.isdigit():
        return int(told) or None
    ceiling = ceiling_mb(found.slice_dir, cgroups=cgroups, proc=proc)
    if ceiling is None:
        return None
    return int(min(ceiling, max(RUN_MEMORY_MIN_MB, ceiling / workers_in(found.slice_dir))))


def call(found: Place, run_id: int, limit_mb: int | None) -> list[str]:
    """The busctl call that makes the scope of run ``run_id`` with the pid PID in it (the launcher's own)."""
    properties = ["PIDs", "au", "1", PID, "Slice", "s", found.slice_name, "MemorySwapMax", "t", "0"]
    if limit_mb is not None:
        properties += ["MemoryMax", "t", str(int(limit_mb) * MB)]
    if found.keeps_agent:  # a command the kernel kills ends with 137; the scope, and the agent's CLI, go on
        properties += ["OOMPolicy", "s", "continue"]
    properties += ["Description", "s", f"the agent of evo-agents run {int(run_id)}"]
    return [
        found.busctl,
        "--user",
        "call",
        "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1",
        "org.freedesktop.systemd1.Manager",
        "StartTransientUnit",
        "ssa(sv)a(sa(sv))",
        unit_name(run_id, PID),
        "fail",
        str(len(properties) // 3),
        *properties,
        "0",
    ]


def xdist_env(limit_mb: int | None, env: Mapping[str, str]) -> dict[str, str]:
    """The agent's environment that holds ``pytest -n auto`` to the workers its scope's ``limit_mb`` has room for,
    at least one: on a machine of many cores it starts one per core, and runs #16954 and #16964 of evo-agents
    (2026-12-04) were killed at 4096 MB. Empty with no limit, or when ``env`` already sets the number."""
    if limit_mb is None or XDIST_VARIABLE in env:
        return {}
    return {XDIST_VARIABLE: str(max(1, (int(limit_mb) - AGENT_ROOM_MB) // XDIST_WORKER_MB))}


def spec(found: Place | None, run_id: int, limit_mb: int | None) -> dict[str, str]:
    """The agent's environment that puts it in a scope of run ``run_id`` (VARIABLE), empty without ``found``."""
    if found is None:
        return {}
    return {VARIABLE: json.dumps({"unit": unit_name(run_id, PID), "argv": call(found, run_id, limit_mb)})}


# What the launcher runs, before it execs the runtime: VARIABLE taken out of its environment, the call made with its
# pid, and a wait (2 s at most) until /proc/self/cgroup names the scope, so nothing it starts stays outside. Any
# failure leaves the runtime where it was. Kept to the standard library, for ``python -I``.
JOIN = (
    "spec = os.environ.pop('" + VARIABLE + "', '')\n"
    "if spec:\n"
    "    try:\n"
    "        import json, subprocess, time\n"
    "        spec = json.loads(spec)\n"
    "        me = str(os.getpid())\n"
    "        unit = spec['unit'].replace('" + PID + "', me)\n"
    "        argv = [part.replace('" + PID + "', me) for part in spec['argv']]\n"
    "        quiet = subprocess.DEVNULL\n"
    "        done = subprocess.run(argv, stdin=quiet, stdout=quiet, stderr=quiet, timeout=10)\n"
    "        until = time.monotonic() + 2\n"
    "        while done.returncode == 0 and time.monotonic() < until:\n"
    "            with open('/proc/self/cgroup') as handle:\n"
    "                if unit in handle.read():\n"
    "                    break\n"
    "            time.sleep(0.01)\n"
    "    except Exception:\n"
    "        pass\n"
)


# The daemon's side: what a scope ended with, and its stop


Runner = Callable[..., subprocess.CompletedProcess]


def _systemctl(found: Place, env: Mapping[str, str], *args: str, run: Runner = subprocess.run) -> str:
    try:
        done = run(
            [found.systemctl, "--user", *args],
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT,
            env=dict(env),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _failed_units(found: Place, run_id: int, env: Mapping[str, str], run: Runner) -> list[str]:
    out = _systemctl(
        found, env, "list-units", "--all", "--state=failed", "--plain", "--no-legend", unit_pattern(run_id), run=run
    )
    return [line.split()[0] for line in out.splitlines() if line.split()]


def kills_in(found: Place, run_id: int) -> int:
    """The kernel's OOM kills in the live scopes of run ``run_id`` (``oom_kill`` of their ``memory.events``)."""
    total = 0
    for directory in found.slice_dir.glob(unit_pattern(run_id)):
        for line in (_read(directory / "memory.events") or "").splitlines():
            name, _, value = line.partition(" ")
            if name == "oom_kill" and value.strip().isdigit():
                total += int(value)
    return total


def oom_killed_now(
    found: Place | None,
    run_id: int,
    env: Mapping[str, str],
    *,
    agent_failed: bool = False,
    run: Runner = subprocess.run,
) -> bool:
    """Whether the kernel's kill at the memory limit of a scope of run ``run_id`` took its agent: a scope that ended
    for it (Result ``oom-kill``, where scopes take no OOMPolicy), or, when the agent failed (``agent_failed``), a kill
    in a scope that keeps its agent (``kills_in``). A kill of a command whose agent went on is no failure. The failed
    scopes are reset, so the next agent of the run gets a new one."""
    if found is None:
        return False
    killed = agent_failed and found.keeps_agent and kills_in(found, run_id) > 0
    for unit in _failed_units(found, run_id, env, run):
        result = _systemctl(found, env, "show", "--property=Result", "--value", unit, run=run).strip()
        killed = killed or result == "oom-kill"
        _systemctl(found, env, "reset-failed", unit, run=run)
    return killed


def stop_now(found: Place | None, run_id: int, env: Mapping[str, str], *, run: Runner = subprocess.run) -> None:
    """Stop every scope of run ``run_id``, its processes with it, and forget the failed ones."""
    if found is None:
        return
    _systemctl(found, env, "stop", unit_pattern(run_id), run=run)
    _systemctl(found, env, "reset-failed", unit_pattern(run_id), run=run)


async def oom_killed(found: Place | None, run_id: int, env: Mapping[str, str], *, agent_failed: bool = False) -> bool:
    if found is None:
        return False
    return await asyncio.to_thread(oom_killed_now, found, run_id, env, agent_failed=agent_failed)


async def stop(run_id: int, env: Mapping[str, str] | None = None) -> None:
    """``stop_now`` of this daemon's place, in a thread; nothing where runs get no scope."""
    env = dict(os.environ if env is None else env)
    found = place(env)
    if found is not None:
        await asyncio.to_thread(stop_now, found, run_id, env)
