"""What the daemon runs from: its uv tool install of evo-ak, and whether it can be updated."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from evo_agents.hub.runs import core as runs

PACKAGE = "evo-ak"
REPO_URL = runs.NIGHTLY_REPO_URL
TAG = runs.NIGHTLY_TAG
COMMAND = "evo-agents"
RECEIPT = "uv-receipt.toml"
COMMIT = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})$")
UV_PLACES = ("~/.local/bin", "~/.cargo/bin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")
GIT, PYPI = "git", "pypi"
UPDATABLE = (GIT, PYPI)
DROPPED_KEYS = ("constraints", "overrides", "build-constraint-dependencies")
WORKER_EXTRA = "worker"
REINSTALL = f"uv tool install --force '{PACKAGE}[{WORKER_EXTRA}] @ git+{REPO_URL}@{TAG}'"
PIPX_METADATA = "pipx_metadata.json"


@dataclass(frozen=True)
class Identity:
    dist_info: str | None
    commit: str | None


@dataclass(frozen=True)
class Install:
    prefix: Path
    kind: str
    reason: str | None = None
    version: str | None = None
    commit: str | None = None
    extras: tuple[str, ...] = ()
    entrypoint: Path | None = None
    python: str | None = None
    commands: tuple[Path, ...] = ()

    @property
    def from_git(self) -> bool:
        return self.kind == GIT

    @property
    def from_pypi(self) -> bool:
        return self.kind == PYPI

    @property
    def requirement_extras(self) -> str:
        return f"[{','.join(sorted({*self.extras, WORKER_EXTRA}))}]"

    def identity(self) -> Identity:
        return read_identity(self.prefix)


def dist_info(prefix: Path) -> Path | None:
    found = sorted(prefix.glob("lib/python*/site-packages/evo_ak-*.dist-info"))
    return found[-1] if found else None


def read_identity(prefix: Path) -> Identity:
    found = dist_info(prefix)
    if found is None:
        return Identity(None, None)
    try:
        direct = json.loads((found / "direct_url.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        direct = None
    vcs = direct.get("vcs_info") if isinstance(direct, dict) else None
    commit = vcs.get("commit_id") if isinstance(vcs, dict) else None
    return Identity(found.name, commit if isinstance(commit, str) and COMMIT.match(commit) else None)


def version_of(identity: Identity) -> str | None:
    name = identity.dist_info or ""
    if not name.startswith("evo_ak-") or not name.endswith(".dist-info"):
        return None
    return name[len("evo_ak-") : -len(".dist-info")] or None


def _normalized(name) -> str:
    return re.sub(r"[-_.]+", "-", name).lower() if isinstance(name, str) else ""


def repo_of(url: str) -> str:
    base = url.removeprefix("git+").split("#", 1)[0].split("?", 1)[0].rstrip("/")
    head, _, last = base.rpartition("/")
    if "@" in last:
        base = f"{head}/{last.split('@', 1)[0]}"
    return base.removesuffix(".git")


def _kind(requirement: dict) -> tuple[str, str | None]:
    if requirement.get("editable"):
        return "editable", f"an editable install of {requirement['editable']}"
    for key in ("directory", "path"):
        if requirement.get(key):
            return "local", f"installed from the local path {requirement[key]}"
    if requirement.get("url"):
        return "url", f"installed from the URL {requirement['url']}"
    if requirement.get("git"):
        repo = repo_of(str(requirement["git"]))
        if repo != REPO_URL:
            return "foreign", f"installed from {repo}, not {REPO_URL}"
        return GIT, None
    return PYPI, None


def _parse_receipt(data) -> tuple[dict | None, str | None]:
    tool = data.get("tool") if isinstance(data, dict) else None
    if not isinstance(tool, dict):
        return None, "the receipt has no [tool] table"
    requirements = [item for item in tool.get("requirements") or [] if isinstance(item, dict)]
    ours = [item for item in requirements if _normalized(item.get("name")) == PACKAGE]
    others = sorted(str(item.get("name")) for item in requirements if item not in ours)
    if len(ours) != 1:
        return None, f"the receipt names {PACKAGE} {len(ours)} times"
    if others:
        return None, f"installed with {', '.join(others)} beside it, which an update would drop"
    dropped = [key for key in DROPPED_KEYS if tool.get(key)]
    if dropped:
        return None, f"installed with {', '.join(dropped)}, which an update would drop"
    return ours[0], None


def _commands(data) -> dict[str, Path]:
    found = {}
    for item in data["tool"].get("entrypoints") or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("install-path"), str):
            found[item["name"]] = Path(item["install-path"])
    return found


def without_receipt(prefix: Path) -> str:
    if (prefix / PIPX_METADATA).is_file():
        return (
            f"installed with pipx, not `uv tool install`: run `pipx uninstall {PACKAGE}` and `{REINSTALL}` while the "
            f"worker is idle, then restart the worker's service ({prefix} has no {RECEIPT})"
        )
    return (
        f"not installed with `uv tool install`: run `{REINSTALL}`, then `evo-agents worker service install` with "
        f"that evo-agents so the service runs it ({prefix} has no {RECEIPT})"
    )


def here() -> Install:
    return read_install(Path(sys.prefix), getattr(sys, "_base_executable", None) or sys.executable)


def read_install(prefix: Path, python: str | None) -> Install:
    prefix = Path(prefix)
    identity = read_identity(prefix)
    facts = {"version": version_of(identity), "commit": identity.commit, "python": python}
    receipt = prefix / RECEIPT
    try:
        data = tomllib.loads(receipt.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Install(prefix, "none", without_receipt(prefix), **facts)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return Install(prefix, "other", f"cannot read {receipt}: {exc}", **facts)
    requirement, problem = _parse_receipt(data)
    if requirement is None:
        return Install(prefix, "other", problem, **facts)
    kind, problem = _kind(requirement)
    extras = tuple(sorted(str(item) for item in requirement.get("extras") or []))
    commands = _commands(data)
    entrypoint = commands.get(COMMAND)
    if problem is None and entrypoint is None:
        problem = f"the receipt names no {COMMAND} command"
    if problem is None and _normalized(prefix.name) != PACKAGE:
        problem = f"the tool's environment {prefix} is not named {PACKAGE}"
    if problem is None and not python:
        problem = "the interpreter of the install is not known"
    if problem is None and identity.dist_info is None:
        problem = f"no dist-info of {PACKAGE} in {prefix}"
    found = {"extras": extras, "entrypoint": entrypoint, "commands": tuple(commands.values())}
    return Install(prefix, kind, problem, **found, **facts)


def find_uv(path: str | None) -> str | None:
    found = shutil.which("uv", path=path) if path else None
    if found:
        return found
    for place in UV_PLACES:
        candidate = Path(place).expanduser() / "uv"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None
