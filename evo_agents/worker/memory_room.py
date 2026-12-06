"""The memory a worker's machine has left for one more run, read from cgroup v2 and /proc."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC = Path("/proc")
MEMORY_FLOOR_MB = 1024
MEMORY_STALL_MAX = 10.0
ROOM_STALL_MIN = 1.0
MB = 1024 * 1024
FLOOR_VARIABLE = "EVO_WORKER_MEMORY_FLOOR_MB"
STALL_VARIABLE = "EVO_WORKER_MEMORY_STALL_MAX"


@dataclass(frozen=True)
class Room:
    room_mb: float | None
    stall: float | None
    where: str | None


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def own_cgroup(proc: Path = PROC) -> str | None:
    for line in (_read(proc / "self" / "cgroup") or "").splitlines():
        if line.startswith("0::"):
            return line[3:].strip() or "/"
    return None


def _number(text: str | None) -> int | None:
    value = (text or "").strip()
    return int(value) if value.isdigit() else None  # "max", empty or unreadable: no limit


def _limit(directory: Path) -> int | None:
    found = [n for n in (_number(_read(directory / "memory.high")), _number(_read(directory / "memory.max"))) if n]
    return min(found) if found else None


def stall(text: str | None) -> float | None:
    for line in (text or "").splitlines():
        if line.startswith("full "):
            for field in line.split()[1:]:
                key, _, value = field.partition("=")
                if key == "avg60":
                    try:
                        return float(value)
                    except ValueError:
                        return None
    return None


def available_mb(proc: Path = PROC) -> float | None:
    for line in (_read(proc / "meminfo") or "").splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            return int(parts[1]) / 1024 if len(parts) > 1 and parts[1].isdigit() else None
    return None


def read_room(cgroup_root: Path = CGROUP_ROOT, proc: Path = PROC) -> Room:
    least: tuple[float, Path] | None = None
    path = own_cgroup(proc)
    if path is not None:
        directory = cgroup_root / path.lstrip("/")
        while True:
            limit, current = _limit(directory), _number(_read(directory / "memory.current"))
            if limit is not None and current is not None:
                room = (limit - current) / MB
                if least is None or room < least[0]:
                    least = (room, directory)
            if directory == cgroup_root or cgroup_root not in directory.parents:
                break
            directory = directory.parent
    machine = available_mb(proc)
    if least is not None and (machine is None or least[0] <= machine):
        where = "/" + str(least[1].relative_to(cgroup_root)) if least[1] != cgroup_root else "/"
        return Room(least[0], stall(_read(least[1] / "memory.pressure")), where)
    return Room(machine, stall(_read(proc / "pressure" / "memory")), "machine" if machine is not None else None)


def limits(floor_mb: float, stall_max: float, env) -> tuple[float, float]:

    def pick(name: str, configured: float) -> float:
        try:
            value = float(env.get(name, ""))
        except ValueError:
            return configured
        return value if value >= 0 else configured

    return pick(FLOOR_VARIABLE, floor_mb), pick(STALL_VARIABLE, stall_max)


def short_of(room: Room, floor_mb: float, stall_max: float) -> str | None:
    if stall_max and room.stall is not None and room.stall >= stall_max:
        return f"memory stalls {room.stall:.0f}% of the last minute in {room.where} (at most {stall_max:g}%)"
    if floor_mb and room.room_mb is not None and room.room_mb < floor_mb:
        if room.stall is None or room.stall >= ROOM_STALL_MIN:
            return f"{max(room.room_mb, 0):.0f} MB left in {room.where} (at least {floor_mb:g} MB)"
    return None
