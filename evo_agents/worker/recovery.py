"""What a worker keeps of the work it removes with a worktree (plan hub-ideas-from-orca, criterion a1).

Before the cleanup deletes a worktree it commits what the worktree has not committed to ``refs/evo-recovery/run-<id>/<folder>``
of the checkout, and before it deletes an ``evo-run/`` branch with commits no remote holds it points
``refs/evo-recovery/run-<id>/<folder>-commits`` at the branch's tip. Each ref has a line in the worker's recovery.jsonl
(``WorkerHome.note_recovery``). This module reads those lines (:func:`entries`), says which refs are still held
(:func:`held`), makes a branch from one (:func:`restore`) and deletes the refs that are too old or, when the disk is
short, the oldest ones (:func:`expire`, :func:`drop_oldest`).
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from evo_agents.worker import gitops
from evo_agents.worker.home import WorkerHome, WorkerStateError

KEEP_RECOVERY = timedelta(days=60)  # a recovery ref older than this is deleted by the next cleanup
COMMITS = "commits"  # the ``kind`` of the entry of an evo-run branch's unpushed commits; the WIP entries have none


def entries(home: WorkerHome) -> list[dict]:
    """The lines of ``home``'s recovery.jsonl that name a ref, oldest first; a line that does not read is skipped."""
    found: list[dict] = []
    with contextlib.suppress(OSError):
        for line in home.recovery_path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                item = json.loads(line)
                if isinstance(item, dict) and item.get("ref") and item.get("checkout"):
                    found.append(item)
    return sorted(found, key=lambda item: str(item.get("at") or ""))


def _at(item: dict) -> datetime:
    try:
        when = datetime.fromisoformat(str(item.get("at")))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


async def commit_of(item: dict) -> str | None:
    """The commit the entry's ref names in its checkout now, or None when the ref or the checkout is gone."""
    checkout = Path(str(item["checkout"]))
    if not checkout.is_dir():
        return None
    try:
        return await gitops.rev(checkout, str(item["ref"]))
    except (OSError, gitops.GitError):
        return None


async def held(home: WorkerHome) -> list[dict]:
    """The entries of ``home`` whose ref still exists, each with its ``commit``, oldest first."""
    found = []
    for item in entries(home):
        commit = await commit_of(item)
        if commit:
            found.append({**item, "commit": commit})
    return found


async def restore(home: WorkerHome, run_id: int, branch: str, repo: str | None = None) -> dict:
    """Make ``branch`` in the checkout of run ``run_id`` from what the worker kept of it: the WIP commit when there is
    one (it holds the branch's commits too), else the branch's commits. ``repo`` picks one repo of a plan run.
    WorkerStateError when nothing is kept, several repos match, the branch exists or git refuses it."""
    mine = [
        item for item in await held(home) if item.get("run") == run_id and (repo is None or item.get("repo") == repo)
    ]
    if not mine:
        raise WorkerStateError(
            f"nothing is kept of run {run_id}" + (f" in repo {repo}" if repo else "") + ": see `worker recovery list`"
        )
    repos = {str(item.get("checkout")) for item in mine}
    if len(repos) > 1:
        names = ", ".join(sorted({str(item.get("repo")) for item in mine}))
        raise WorkerStateError(f"run {run_id} kept work of several repos ({names}): pick one with --repo")
    wip = [item for item in mine if item.get("kind") != COMMITS]
    chosen = (wip or mine)[-1]
    checkout = Path(str(chosen["checkout"]))
    try:
        await gitops.RunGit(checkout).arun("check-ref-format", "--branch", branch)
        await gitops.RunGit(checkout).arun("branch", "--no-track", "--", branch, str(chosen["commit"]))
    except gitops.GitError as exc:
        raise WorkerStateError(f"branch {branch} was not made in {checkout}: {exc}") from None
    return {**chosen, "branch": branch}


async def drop(item: dict) -> None:
    """Delete the entry's ref in its checkout, and collect what nothing reaches any more."""
    checkout = Path(str(item["checkout"]))
    if checkout.is_dir():
        await gitops.drop_ref(checkout, str(item["ref"]))


async def expire(homes: list[WorkerHome], now: datetime | None = None) -> list[str]:
    """Delete the refs of ``homes`` kept for more than KEEP_RECOVERY; the refs deleted."""
    cutoff = (now or datetime.now(UTC)) - KEEP_RECOVERY
    gone = []
    for home in homes:
        for item in await held(home):
            if _at(item) < cutoff:
                await drop(item)
                gone.append(str(item["ref"]))
    return gone


async def drop_oldest(homes: list[WorkerHome], enough) -> list[str]:
    """Delete the refs of ``homes`` that are still held, the oldest first across them, until ``enough()`` says the disk
    is back over its reserve; the refs deleted."""
    pool = [item for home in homes for item in await held(home)]
    gone = []
    for item in sorted(pool, key=_at):
        if enough():
            break
        await drop(item)
        gone.append(str(item["ref"]))
    return gone
