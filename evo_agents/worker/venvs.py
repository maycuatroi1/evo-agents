"""The Python environment the worker makes in a run's worktree for a repo that asks for one."""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

VENV_DIR = ".venv"
# these make uv use an environment other than <worktree>/.venv
FOREIGN = ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_ITEMS = 32


@dataclass(frozen=True)
class Wanted:
    extras: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    requirements: tuple[str, ...] = ()

    def commands(self, uv: str = "uv") -> list[list[str]]:
        sync = [uv, "sync", "--frozen"]
        for extra in self.extras:
            sync += ["--extra", extra]
        for group in self.groups:
            sync += ["--group", group]
        python = f"{VENV_DIR}/bin/python"
        installs = [[uv, "pip", "install", "--python", python, "--no-deps", "-r", file] for file in self.requirements]
        return [sync, *installs]


def wanted(worktree: Path) -> Wanted | None:
    path = worktree / "pyproject.toml"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"pyproject.toml is not read: {exc}") from None
    table = data.get("tool", {}).get("evo-agents", {}).get("worker")
    if table is None:
        return None
    if not isinstance(table, dict):
        raise ValueError("[tool.evo-agents.worker] is not a table")
    venv = table.get("venv", False)
    if not isinstance(venv, bool):
        raise ValueError("venv of [tool.evo-agents.worker] is true or false")
    if not venv:
        return None
    extras = _names(table, "extras")
    groups = _names(table, "groups")
    requirements = _list(table, "requirements")
    for file in requirements:
        if not file.strip() or Path(file).is_absolute() or ".." in Path(file).parts:
            raise ValueError(f"requirements of [tool.evo-agents.worker]: {file!r} is not a path inside the repo")
    return Wanted(extras, groups, requirements)


def _list(table: dict, key: str) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value) or len(value) > MAX_ITEMS:
        raise ValueError(f"{key} of [tool.evo-agents.worker] is a list of at most {MAX_ITEMS} strings")
    return tuple(dict.fromkeys(value))


def _names(table: dict, key: str) -> tuple[str, ...]:
    names = _list(table, key)
    for name in names:
        if not NAME.match(name):
            raise ValueError(f"{key} of [tool.evo-agents.worker]: {name!r} is not a name uv takes")
    return names


def bin_dir(worktree: Path) -> Path:
    return worktree / VENV_DIR / "bin"


def shown(command: list[str]) -> str:
    return shlex.join(["uv", *command[1:]])


def uv_env(env: Mapping[str, str]) -> dict[str, str]:
    return {key: value for key, value in env.items() if key not in FOREIGN}


def front(path: str | None, dirs: Iterable[str]) -> str:
    first = list(dict.fromkeys(dirs))
    rest = [item for item in (path if path is not None else os.defpath).split(os.pathsep) if item and item not in first]
    return os.pathsep.join([*first, *rest])


async def make(worktree: Path, want: Wanted, uv: str, env: Mapping[str, str]) -> tuple[list[str], int, str]:
    for command in want.commands(uv):
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(worktree),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=uv_env(env),
        )
        output, _ = await proc.communicate()
        if proc.returncode != 0:
            return command, proc.returncode, output.decode(errors="replace")
    return command, 0, ""
