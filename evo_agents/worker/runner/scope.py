"""The systemd scope and memory limit of a run's agent (Linux with a user manager and cgroup v2; docs/workers.md,
"Run scope").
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

VARIABLE = "EVO_RUN_SCOPE"
SWITCH = "EVO_WORKER_RUN_SCOPE"
MEMORY_VARIABLE = "EVO_WORKER_RUN_MEMORY_MB"
XDIST_VARIABLE = "PYTEST_XDIST_AUTO_NUM_WORKERS"
AGENT_ROOM_MB = 1536
XDIST_WORKER_MB = 1536
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC = Path("/proc")
USER_MANAGER = re.compile(r"/user@\d+\.service/")
WORKER_SERVICE = re.compile(r"evo-agents-worker(?:-[^/]+)?\.service")
DEFAULT_SLICE = "app.slice"
RUN_MEMORY_MIN_MB = 4096
OOM_POLICY_SINCE = 253  # the first systemd whose scopes take OOMPolicy (249 refuses it: "Unknown assignment")
MB = 1024 * 1024
CALL_TIMEOUT_SECONDS = 15.0
PID = "{pid}"


def unit_pattern(run_id: int) -> str:
    return f"evo-agents-run-{int(run_id)}-*.scope"


def unit_name(run_id: int, pid: int | str) -> str:
    return f"evo-agents-run-{int(run_id)}-{pid}.scope"


@dataclass(frozen=True)
class Place:
    slice_name: str
    slice_dir: Path
    busctl: str
    systemctl: str
    keeps_agent: bool = False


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
    try:
        done = subprocess.run(
            [systemctl, "--version"],
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT_SECONDS,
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
        return None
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
        return None
    keeps_agent = systemd_version(systemctl, path) >= OOM_POLICY_SINCE
    return Place(slice_name, slice_dir, busctl, systemctl, keeps_agent)


def _number(text: str | None) -> int | None:
    value = (text or "").strip()
    return int(value) if value.isdigit() else None


def ceiling_mb(slice_dir: Path, *, cgroups: Path = CGROUP_ROOT, proc: Path = PROC) -> float | None:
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
    try:
        names = [path.name for path in slice_dir.iterdir() if path.is_dir()]
    except OSError:
        return 1
    return max(1, sum(1 for name in names if WORKER_SERVICE.fullmatch(name)))


def memory_max_mb(
    found: Place, env: Mapping[str, str], *, cgroups: Path = CGROUP_ROOT, proc: Path = PROC
) -> int | None:
    told = (env.get(MEMORY_VARIABLE) or "").strip()
    if told.isdigit():
        return int(told) or None
    ceiling = ceiling_mb(found.slice_dir, cgroups=cgroups, proc=proc)
    if ceiling is None:
        return None
    return int(min(ceiling, max(RUN_MEMORY_MIN_MB, ceiling / workers_in(found.slice_dir))))


def call(found: Place, run_id: int, limit_mb: int | None) -> list[str]:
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
    if limit_mb is None or XDIST_VARIABLE in env:
        return {}
    return {XDIST_VARIABLE: str(max(1, (int(limit_mb) - AGENT_ROOM_MB) // XDIST_WORKER_MB))}


def spec(found: Place | None, run_id: int, limit_mb: int | None) -> dict[str, str]:
    if found is None:
        return {}
    return {VARIABLE: json.dumps({"unit": unit_name(run_id, PID), "argv": call(found, run_id, limit_mb)})}


# standard library only, for `python -I`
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


Runner = Callable[..., subprocess.CompletedProcess]


def _systemctl(found: Place, env: Mapping[str, str], *args: str, run: Runner = subprocess.run) -> str:
    try:
        done = run(
            [found.systemctl, "--user", *args],
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT_SECONDS,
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
    if found is None:
        return False
    killed = agent_failed and found.keeps_agent and kills_in(found, run_id) > 0
    for unit in _failed_units(found, run_id, env, run):
        result = _systemctl(found, env, "show", "--property=Result", "--value", unit, run=run).strip()
        killed = killed or result == "oom-kill"
        _systemctl(found, env, "reset-failed", unit, run=run)
    return killed


def stop_now(found: Place | None, run_id: int, env: Mapping[str, str], *, run: Runner = subprocess.run) -> None:
    if found is None:
        return
    _systemctl(found, env, "stop", unit_pattern(run_id), run=run)
    _systemctl(found, env, "reset-failed", unit_pattern(run_id), run=run)


async def oom_killed(found: Place | None, run_id: int, env: Mapping[str, str], *, agent_failed: bool = False) -> bool:
    if found is None:
        return False
    return await asyncio.to_thread(oom_killed_now, found, run_id, env, agent_failed=agent_failed)


async def stop(run_id: int, env: Mapping[str, str] | None = None) -> None:
    env = dict(os.environ if env is None else env)
    found = place(env)
    if found is not None:
        await asyncio.to_thread(stop_now, found, run_id, env)
