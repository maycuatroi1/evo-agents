"""The Python environment of each worktree whose repo asks for one, made before the agent starts and before a step's
verify.
"""

from __future__ import annotations

import shlex
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.infra.text import shorten
from evo_agents.worker import venvs
from evo_agents.worker.runner import verify
from evo_agents.worker.runner.common import RunFailed

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

OUTPUT_CHARS = 1500


async def prepare(run: Run, worktrees: list[tuple[str, Path]]) -> None:
    asked: list[tuple[str, Path, venvs.Wanted]] = []
    for name, worktree in worktrees:
        want = wanted(name, worktree)
        if want is not None:
            asked.append((name, worktree, want))
    run.venvs.clear()
    if asked and _in_container(run):
        names = ", ".join(name for name, _, _ in asked)
        run.note(f"{names} ask for a Python environment of the worktree; the agent runs in a container: none is made.")
        asked = []
    for name, worktree, want in asked:
        await make(run, name, worktree, want, "the agent did not start")
        run.venvs[name] = worktree
        run.note(f"{venvs.bin_dir(worktree)} is first on the PATH of the run's agent and of its verify.", repo=name)
    run.record["venvs"] = {name: str(venvs.bin_dir(worktree)) for name, worktree in run.venvs.items()}
    run.daemon.home.save_run(run.record)


async def refresh(run: Run) -> None:
    for name, worktree in run.venvs.items():
        want = wanted(name, worktree)
        if want is not None:
            await make(run, name, worktree, want, "the verify did not run")


def wanted(name: str, worktree: Path) -> venvs.Wanted | None:
    try:
        return venvs.wanted(worktree)
    except ValueError as exc:
        raise RunFailed(f"{name}: {exc}", cause="environment") from None


async def make(run: Run, name: str, worktree: Path, want: venvs.Wanted, then: str) -> None:
    env = venvs.uv_env(run.agent.env())
    uv = shutil.which("uv", path=env.get("PATH"))
    if uv is None:
        raise RunFailed(
            f"{name} asks for a Python environment of its worktree ([tool.evo-agents.worker] of pyproject.toml), "
            f"and uv is not on this worker's PATH; {then}",
            cause="missing_tool",
        )
    for command in want.commands(uv):
        started = run.loop.time()
        code, output = await verify.shell(run, shlex.join(command), run.deadline - started, cwd=worktree, env=env)
        duration_ms = int((run.loop.time() - started) * 1000)
        if code != 0:
            tail = shorten(output.strip()[-OUTPUT_CHARS:], OUTPUT_CHARS)
            raise RunFailed(
                f"`{venvs.shown(command)}` in {name} exited {code}: {tail}; {then}",
                cause="environment",
            )
        run.note(f"`{venvs.shown(command)}` in {name}: {duration_ms} ms.", repo=name)


def _in_container(run: Run) -> bool:
    try:
        return bool(run.agent.environment.container)
    except ValueError:
        return False
