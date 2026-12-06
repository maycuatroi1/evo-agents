"""A run's checkouts and their origin before its worktrees exist: fetching with the run's leases, the start commit,
the branch a worktree works on, and the default branches it never pushes.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.worker import gitops
from evo_agents.worker.runner.common import RunFailed, fetch_cause
from evo_agents.worker.runner.transitions import working_branch

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

RUN_BRANCH = "evo-run/{id}"
RUN_REPO_BRANCH = "evo-run/{id}/{folder}"


async def fetch(run: Run, checkout: Path, *, repo: str | None = None, setup: str | None = None) -> None:
    extra = {"repo": repo} if repo else {}
    run.note(f"Fetching origin in {checkout}.", **extra, **({"setup": setup} if setup else {}))
    try:
        with run.credentials.ticketed(run.daemon.env) as env:
            await gitops.fetch(checkout, env=env)
    except gitops.GitError as exc:
        cause = fetch_cause(exc)
        raise RunFailed(f"git fetch in {checkout} failed: {exc}", cause=cause) from None


async def start_point(checkout: Path, refs: Iterable[str]) -> tuple[str | None, str | None]:
    for ref in refs:
        base = await gitops.rev(checkout, ref)
        if base is not None:
            return ref, base
    return None, None


async def side_or_branch(checkout: Path, branch: str, base: str, side: str) -> tuple[str, str | None]:
    in_use = await gitops.branches_in_worktrees(checkout)
    local = await gitops.rev(checkout, f"refs/heads/{branch}")
    fits = branch not in in_use and (local is None or await gitops.is_ancestor(checkout, local, base))
    return working_branch(branch, fits, in_use, side)


def protected_branches(remote_head: str | None, hub_default: str | None) -> set[str]:
    return {name for name in (remote_head, hub_default, *gitops.PROTECTED) if name}
