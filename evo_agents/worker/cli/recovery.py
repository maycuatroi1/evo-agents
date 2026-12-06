"""``evo-agents worker recovery list|restore``: the work the cleanup of this worker kept before it removed it."""

from __future__ import annotations

import asyncio

from evo_agents.clikit import Arg, Group, Result, Text
from evo_agents.worker import recovery
from evo_agents.worker.cli.base import WorkerCommand, WorkerContext


class RecoveryList(WorkerCommand):
    name = "list"
    word = "recovery list"
    help = "the work kept before a worktree or an evo-run branch was removed, and still held"

    def run(self, ctx: WorkerContext) -> Result:
        found = asyncio.run(recovery.held(ctx.home))
        lines = [
            f"run {item.get('run')}  {item.get('repo') or '-'}  "
            f"{'unpushed commits' if item.get('kind') == recovery.COMMITS else 'uncommitted changes'}  "
            f"{item.get('at')}  {item.get('ref')}"
            for item in found
        ] or ["Nothing is kept."]
        return Result(found, Text(*lines))


class RecoveryRestore(WorkerCommand):
    name = "restore"
    word = "recovery restore"
    help = "make a branch from the work kept of a run"
    arguments = (
        Arg("run", metavar="RUN", type=int, help="the run's id"),
        Arg("--to", required=True, metavar="BRANCH", help="the branch to make; it must not exist"),
        Arg("--repo", help="the repo, when the run kept work of several"),
    )

    def run(self, ctx: WorkerContext) -> Result:
        made = asyncio.run(recovery.restore(ctx.home, ctx.args.run, ctx.args.to, ctx.args.repo))
        return Result(
            made,
            Text(f"Branch {made['branch']} made in {made['checkout']} from {made['ref']} ({made['commit'][:12]})."),
        )


RECOVERY = Group(
    "recovery",
    "the work this worker kept before it removed a worktree: list it, restore it",
    [RecoveryList(), RecoveryRestore()],
)
