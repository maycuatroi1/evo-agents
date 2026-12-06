"""What the daemon's heartbeat says of the machine's health (plan hub-steward, criterion a3): the free disk of the drive
that holds its worktrees, and whether each runtime is signed in.

A runtime's login comes from its own status command, run with a timeout: ``claude auth status`` (JSON, ``loggedIn``),
``codex login status`` (its exit status), ``opencode auth list`` (the credentials and environment variables it
counts). Only the exit status and the shape of the answer are read: no credential is read, kept or sent, and the
answer itself never leaves this module. ``ok``: signed in; ``unauthorized``: the command says it is not; ``missing``:
the program is not on PATH; ``unknown``: no answer within LOGIN_TIMEOUT, or one this module cannot read.

A worker whose runs authenticate with a model credential the hub leases them has no login of its own to show.
``leased``: the machine's login is not ok, but the last agent of the runtime on this worker ran on such a lease and its
account did not fail to authenticate (``with_leases``). The daemon keeps that per runtime in LEASED_FILE of its home,
so a restart does not report the machine's login again; an agent whose lease was refused, or the next one with no
lease, puts the machine's login back.

The daemon looks at the logins with the runtimes, every ``daemon.RUNTIMES_EVERY`` seconds in a thread, so a heartbeat
never waits for them; the disk is read at each look, which costs one statfs. Standard library only.

The look also reads the machine's figures (plan worker-machine-health, criterion a1): ``machine_key`` (``m-`` and 16 hex
of the sha256 of /etc/machine-id or the macOS IOPlatformUUID, never the raw id, None when unreadable), ``cpu`` (cores,
the three load averages, PSI ``some avg60`` of /proc/pressure/cpu), ``memory`` (total, available, the room and stall
the claims read, whether the daemon holds claims for memory and since when) and the drive's ``total_gb``. A figure that
cannot be read is None and the rest goes on; each look reads them again, so none is older than a heartbeat.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from evo_agents.hub.runs import core as runs
from evo_agents.worker import memory_room

LOGIN_TIMEOUT = 10.0  # seconds a runtime's status command may take
LEASED = "leased"  # what the heartbeat says of a runtime whose runs authenticate with the hub's lease
LEASED_FILE = "leased-logins.json"  # runtime -> whether its last agent authenticated with a lease
BINARIES = {"claude-code": "claude", "codex": "codex", "opencode": "opencode"}
STATUS_COMMANDS = {
    "claude-code": ("auth", "status", "--json"),
    "codex": ("login", "status"),
    "opencode": ("auth", "list"),
}
GB = 1024**3
MACHINE_ID = Path("/etc/machine-id")
PRESSURE_CPU = Path("/proc/pressure/cpu")
MACHINE_PREFIX = "m-"
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_OPENCODE_COUNT = re.compile(r"(\d+)\s+(?:credentials?|environment variables?)\b", re.I)


def disk(path: Path) -> dict | None:
    where = Path(path)
    while not where.exists() and where != where.parent:
        where = where.parent
    try:
        usage = shutil.disk_usage(where)
    except OSError:
        return None
    pct = 100.0 * usage.free / usage.total if usage.total else 0.0
    return {"free_gb": round(usage.free / GB, 2), "free_pct": round(pct, 1)}


def _claude(done: subprocess.CompletedProcess) -> str:
    try:
        answer = json.loads(done.stdout or "")
    except ValueError:
        answer = None
    if isinstance(answer, dict) and isinstance(answer.get("loggedIn"), bool):
        return "ok" if answer["loggedIn"] else "unauthorized"
    return "unauthorized" if done.returncode == 1 else "unknown"


def _codex(done: subprocess.CompletedProcess) -> str:
    return "ok" if done.returncode == 0 else "unauthorized"


def _opencode(done: subprocess.CompletedProcess) -> str:
    if done.returncode != 0:
        return "unknown"
    text = _ANSI.sub("", f"{done.stdout or ''}\n{done.stderr or ''}")
    counts = [int(found) for found in _OPENCODE_COUNT.findall(text)]
    if not counts:
        return "unknown"
    return "ok" if any(counts) else "unauthorized"


READERS: dict[str, Callable[[subprocess.CompletedProcess], str]] = {
    "claude-code": _claude,
    "codex": _codex,
    "opencode": _opencode,
}


def login(runtime: str, *, path: str | None = None, timeout: float = LOGIN_TIMEOUT) -> str:
    found = shutil.which(BINARIES[runtime], path=path)
    if found is None:
        return "missing"
    try:
        done = subprocess.run(
            [found, *STATUS_COMMANDS[runtime]],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            errors="replace",
        )
    except (subprocess.TimeoutExpired, OSError):
        return "unknown"
    return READERS[runtime](done)


def logins(names: Iterable[str] = runs.RUNTIMES, *, path: str | None = None) -> dict[str, str]:
    return {name: login(name, path=path) for name in names if name in BINARIES}


def steady(previous: Mapping[str, str], found_logins: Mapping[str, str]) -> dict[str, str]:
    return {name: previous.get(name, state) if state == "unknown" else state for name, state in found_logins.items()}


def with_leases(found_logins: Mapping[str, str], leased: Mapping[str, bool]) -> dict[str, str]:
    return {name: LEASED if state != "ok" and leased.get(name) else state for name, state in found_logins.items()}


def load_leased(root: Path) -> dict[str, bool]:
    try:
        found = json.loads((Path(root) / LEASED_FILE).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {str(name): value for name, value in found.items() if isinstance(value, bool)}


def save_leased(root: Path, leased: Mapping[str, bool]) -> None:
    (Path(root) / LEASED_FILE).write_text(json.dumps(dict(sorted(leased.items()))))


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _platform_uuid() -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        done = subprocess.run(
            ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
            errors="replace",
        )
    except (subprocess.SubprocessError, OSError):
        return None
    found = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', done.stdout or "")
    return found.group(1) if found else None


def machine_key(machine_id: Path = MACHINE_ID) -> str | None:
    raw = (_read(machine_id) or "").strip() or _platform_uuid()
    if not raw:
        return None
    return MACHINE_PREFIX + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _pressure_cpu(text: str | None) -> float | None:
    for line in (text or "").splitlines():
        if line.startswith("some "):
            for field in line.split()[1:]:
                key, _, value = field.partition("=")
                if key == "avg60":
                    try:
                        return float(value)
                    except ValueError:
                        return None
    return None


def cpu(pressure: Path | None = None) -> dict:
    try:
        loads: tuple[float | None, ...] = tuple(round(value, 2) for value in os.getloadavg())
    except (OSError, AttributeError):
        loads = (None, None, None)
    return {
        "cores": os.cpu_count(),
        "load1": loads[0],
        "load5": loads[1],
        "load15": loads[2],
        "pressure_pct": _pressure_cpu(_read(pressure or PRESSURE_CPU)),
    }


def _total_mb(proc: Path) -> float | None:
    for line in (_read(proc / "meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            return round(int(parts[1]) / 1024, 1) if len(parts) > 1 and parts[1].isdigit() else None
    try:  # macOS has no /proc
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / memory_room.MB, 1)
    except (ValueError, OSError, AttributeError):
        return None


def _rounded(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def memory(
    room: memory_room.Room | None = None,
    held: str | None = None,
    held_since: float | None = None,
    proc: Path | None = None,
) -> dict:
    proc = proc or memory_room.PROC
    return {
        "total_mb": _total_mb(proc),
        "available_mb": _rounded(memory_room.available_mb(proc)),
        "room_mb": _rounded(room.room_mb) if room else None,
        "stall_pct": _rounded(room.stall) if room else None,
        "held": bool(held),
        "held_since": held_since if held else None,
    }


def total_gb(path: Path) -> float | None:
    where = Path(path)
    while not where.exists() and where != where.parent:
        where = where.parent
    try:
        return round(shutil.disk_usage(where).total / GB, 2)
    except OSError:
        return None


def report(
    worktrees: Path,
    found_logins: dict[str, str],
    reserve_gb: float | None = None,
    headroom_gb: float | None = None,
    engine: Mapping[str, float] | None = None,
    room: memory_room.Room | None = None,
    held: str | None = None,
    held_since: float | None = None,
) -> dict:
    found = disk(worktrees)
    if found is not None and reserve_gb is not None:
        found["reserve_gb"] = round(float(reserve_gb), 2)
    if found is not None and headroom_gb is not None:
        found["headroom_gb"] = round(float(headroom_gb), 2)
    for key in ("engine_gb", "engine_unused_gb"):
        value = (engine or {}).get(key)
        if found is not None and isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
            found[key] = round(float(value), 2)
    if found is not None:
        found["total_gb"] = total_gb(worktrees)
    return {
        "disk": found,
        "logins": dict(found_logins),
        "cpu": cpu(),
        "memory": memory(room, held, held_since),
    }


__all__ = [
    "BINARIES",
    "LEASED",
    "LEASED_FILE",
    "LOGIN_TIMEOUT",
    "disk",
    "load_leased",
    "cpu",
    "login",
    "machine_key",
    "memory",
    "logins",
    "report",
    "save_leased",
    "total_gb",
    "with_leases",
]
