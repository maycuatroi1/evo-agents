"""Cleanup of the container stacks and engine caches runs leave on a worker (docs/workers.md)."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from evo_agents.worker.environments import find_engine, is_podman, run_engine

log = logging.getLogger("evo_agents.worker")

VARIABLE = "EVO_WORKER_ENGINE_CLEANUP"
PROJECT = "com.docker.compose.project"
WORKING_DIR = "com.docker.compose.project.working_dir"
RUN_DIR = "dev.evo-agents.working_dir"
RUN_VARIABLE = "EVO_ENGINE_RUN_DIR"
ANONYMOUS = "com.docker.volume.anonymous"  # Docker 23 and later: the label of a volume no one named
SHIM_DIR = Path("engine") / "bin"
LIST_TIMEOUT_SECONDS = 30.0
REMOVE_TIMEOUT_SECONDS = 120.0
PRUNE_TIMEOUT_SECONDS = 600.0
USAGE_TIMEOUT_SECONDS = 60.0
GB = 1024**3
_LABEL = "{{index .Config.Labels " + json.dumps(PROJECT) + "}}"
_DIRECTORY = (
    "{{or (index .Config.Labels " + json.dumps(WORKING_DIR) + ") (index .Config.Labels " + json.dumps(RUN_DIR) + ")}}"
)
_INSPECT = "\t".join(("{{.Id}}", "{{.State.Running}}", _LABEL, _DIRECTORY))
_SIZE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([kKMGTP]?i?B)?")
_UNITS = {"": 1, "B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "PB": 1e15}
_UNITS |= {"KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4, "PiB": 1024**5}
_RECLAIMED = re.compile(r"reclaimed space:\s*(\S+)", re.I)


@dataclass(frozen=True)
class Container:
    id: str
    project: str
    working_dir: Path
    running: bool


def enabled(env: Mapping[str, str]) -> bool:
    return (env.get(VARIABLE) or "").strip().lower() not in ("0", "false", "no", "off")


def size_bytes(text: object) -> float | None:
    if isinstance(text, bool):
        return None
    if isinstance(text, int | float):
        return float(text)
    found = _SIZE.match(str(text or ""))
    if found is None or (found.group(2) or "") not in _UNITS:
        return None
    return float(found.group(1)) * _UNITS[found.group(2) or ""]


def reclaimed_gb(text: str) -> float:
    total = sum(size_bytes(found) or 0.0 for found in _RECLAIMED.findall(text or ""))
    return round(total / GB, 2)


def read_usage(text: str) -> dict | None:
    try:
        rows = json.loads(text)
    except ValueError:
        rows = []
        for line in (text or "").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    if isinstance(rows, dict):
        rows = [rows]
    held = unused = 0.0
    seen = False
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        size = size_bytes(row.get("RawSize", row.get("Size")))
        if size is None:
            continue
        seen = True
        held += size
        unused += size_bytes(row.get("RawReclaimable", row.get("Reclaimable"))) or 0.0
    if not seen:
        return None
    return {"engine_gb": round(held / GB, 2), "engine_unused_gb": round(min(unused, held) / GB, 2)}


def read_containers(text: str) -> list[Container]:
    found = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 4 or not parts[0].strip() or not parts[3].strip() or parts[3].strip() == "<no value>":
            continue
        project = "" if parts[2].strip() == "<no value>" else parts[2].strip()
        found.append(Container(parts[0].strip(), project, Path(parts[3].strip()), parts[1].strip() == "true"))
    return found


def shim_text(engine: str) -> str:
    real = shlex.quote(engine)
    label = f'"{RUN_DIR}=${RUN_VARIABLE}"'
    return (
        "#!/bin/sh\n"
        "# evo-agents worker (evo_agents/worker/stacks.py): a container the run starts names the run's worktree, so the\n"
        "# daemon stops it once the run ended.\n"
        f'[ -n "${{{RUN_VARIABLE}:-}}" ] || exec {real} "$@"\n'
        'case "$1" in\n'
        f'run | create) sub=$1; shift; exec {real} "$sub" --label {label} "$@" ;;\n'
        "container)\n"
        '    case "$2" in\n'
        f'    run | create) sub=$2; shift 2; exec {real} container "$sub" --label {label} "$@" ;;\n'
        "    esac ;;\n"
        "esac\n"
        f'exec {real} "$@"\n'
    )


def agent_env(env: Mapping[str, str], root: Path, worktree: Path) -> dict[str, str]:
    if not enabled(env):
        return {}
    engine, _why = find_engine(env)
    directory = Path(root) / SHIM_DIR
    if engine is None or within(Path(engine), [directory]):
        return {}
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / Path(engine).name
    text = shim_text(engine)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    found = os.pathsep.join([str(directory), env.get("PATH", "")]).rstrip(os.pathsep)
    return {"PATH": found, RUN_VARIABLE: str(worktree)}


def within(path: Path, directories: Iterable[Path]) -> bool:
    forms = {Path(os.path.normpath(path))}
    try:
        forms.add(Path(path).resolve())
    except OSError:
        pass
    for directory in directories:
        roots = {Path(os.path.normpath(directory))}
        try:
            roots.add(Path(directory).resolve())
        except OSError:
            pass
        if any(form == root or root in form.parents for form in forms for root in roots):
            return True
    return False


class Engine:
    def __init__(self, path: str, env: Mapping[str, str] | None = None):
        self.path, self.env = path, env

    @classmethod
    def find(cls, env: Mapping[str, str]) -> Engine | None:
        if not enabled(env):
            return None
        path, _why = find_engine(env)
        return cls(path, env) if path else None

    def _run(self, args: list[str], timeout: float = LIST_TIMEOUT_SECONDS):
        done = run_engine(self.path, args, self.env, timeout)
        if done is not None and done.returncode != 0:
            log.info(
                "the container engine refused a cleanup command",
                extra={"command": args[0], "error": " ".join((done.stderr or "").split())[-300:]},
            )
        return done

    def _ids(self, args: list[str]) -> list[str]:
        done = self._run(args)
        return done.stdout.split() if done is not None and done.returncode == 0 else []

    def containers(self) -> list[Container] | None:
        ids: list[str] = []
        for label in (WORKING_DIR, RUN_DIR):  # two filters on labels would both have to hold
            listed = self._run(["ps", "-aq", "--no-trunc", "--filter", f"label={label}"])
            if listed is None or listed.returncode != 0:
                return None
            ids += [found for found in listed.stdout.split() if found not in ids]
        if not ids:
            return []
        inspected = self._run(["inspect", "--format", _INSPECT, *ids])
        if inspected is None:
            return None
        return read_containers(inspected.stdout)

    def stop(self, found: Iterable[Container]) -> int:
        ids = sorted({container.id for container in found if container.running})
        if not ids:
            return 0
        done = self._run(["stop", *ids], REMOVE_TIMEOUT_SECONDS)
        return len(ids) if done is not None and done.returncode == 0 else 0

    def remove(self, found: Iterable[Container]) -> dict:
        found = list(found)
        ids = sorted({container.id for container in found})
        if not ids:
            return {"containers": 0, "images": 0}
        done = self._run(["rm", "-f", "-v", *ids], REMOVE_TIMEOUT_SECONDS)
        removed = len(ids) if done is not None and done.returncode == 0 else 0
        images = 0
        for project in sorted({container.project for container in found if container.project}):
            label = f"label={PROJECT}={project}"
            if self._ids(["ps", "-aq", "--filter", label]):
                continue
            networks = self._ids(["network", "ls", "-q", "--filter", label])
            if networks:
                self._run(["network", "rm", *networks])
            for image in sorted(set(self._ids(["images", "-q", "--no-trunc", "--filter", label]))):
                gone = self._run(["rmi", image], REMOVE_TIMEOUT_SECONDS)  # without -f: an image in use stays
                images += 1 if gone is not None and gone.returncode == 0 else 0
        return {"containers": removed, "images": images}

    def prune(self) -> float:
        freed = 0.0
        if not is_podman(self.path):
            for args in (["builder", "prune", "-f"], ["volume", "prune", "-f", "--filter", f"label={ANONYMOUS}"]):
                done = self._run(args, PRUNE_TIMEOUT_SECONDS)
                freed += reclaimed_gb(done.stdout) if done is not None and done.returncode == 0 else 0.0
        done = self._run(["image", "prune", "-f"], PRUNE_TIMEOUT_SECONDS)
        freed += reclaimed_gb(done.stdout) if done is not None and done.returncode == 0 else 0.0
        return round(freed, 2)

    def usage(self) -> dict | None:
        args = ["system", "df", "--format", "json" if is_podman(self.path) else "{{json .}}"]
        done = self._run(args, USAGE_TIMEOUT_SECONDS)
        return read_usage(done.stdout) if done is not None and done.returncode == 0 else None

    def root(self) -> Path | None:
        template = "{{.Store.GraphRoot}}" if is_podman(self.path) else "{{.DockerRootDir}}"
        done = self._run(["info", "--format", template])
        found = (done.stdout or "").strip() if done is not None and done.returncode == 0 else ""
        return Path(found) if found.startswith("/") else None


def on_drive(engine: Engine, device: int) -> bool:
    root = engine.root()
    if root is None:
        return True
    try:
        return root.stat().st_dev == device
    except OSError:
        return True


__all__ = [
    "VARIABLE",
    "Container",
    "Engine",
    "enabled",
    "on_drive",
    "read_containers",
    "read_usage",
    "reclaimed_gb",
    "size_bytes",
    "within",
]
