"""The budget of a run, and the watchdog of a run of the Curator."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.worker import gitops
from evo_agents.worker.runner.common import log
from evo_agents.worker.runner.transitions import cap_passed, protected_hit

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run


class Watchdog:
    def __init__(self, run: Run, budget: dict):
        self.run = run
        self.budget = budget
        self.reason: str | None = None
        self.cost_seen = 0.0
        self.spent_usd = budget.get("spent_usd") or 0.0
        self.spent_before = budget.get("spent_seconds") or 0.0
        self.main_tips: dict[str, str] = {}

    def saw(self, kind: str, body: dict) -> None:
        if kind != "usage_update":
            return
        cost = body.get("cost") if isinstance(body.get("cost"), dict) else {}
        amount = cost.get("amount")
        if isinstance(amount, (int, float)) and not isinstance(amount, bool):
            self.cost_seen = max(self.cost_seen, float(amount))

    async def watch(self, watched: Iterable[tuple[str, Path, str]]) -> str | None:
        run = self.run
        if run.curator is None or run.ended or run.stop_reason is not None:
            return None
        protected = [glob for glob in run.curator.get("protected_paths") or [] if isinstance(glob, str)]
        why = None
        for repo, worktree, base in watched:
            if not protected or not worktree.is_dir():
                continue
            try:
                paths = await gitops.changed_paths(worktree, base)
            except gitops.GitError as exc:
                log.warning("the watchdog could not read a worktree", extra={"run_id": run.id, "error": str(exc)})
                continue
            why = protected_hit(repo, paths, protected)
            if why is not None:
                why = await self.unless_from_main(repo, worktree, base, protected, why)
            if why is not None:
                break
        if why is None:
            why = cap_passed(self.budget, self.spent_before + run.agent_seconds(), max(self.cost_seen, self.spent_usd))
        if why is None or run.ended or run.stop_reason is not None:
            return None
        self.reason = why
        log.warning("the watchdog stops a run of the Curator", extra={"run_id": run.id, "why": why})
        run.request_stop("watchdog")
        return why

    async def unless_from_main(
        self, repo: str, worktree: Path, base: str, protected: list[str], why: str
    ) -> str | None:
        for fresh in (False, True):
            tip = await self.main_tip(repo, worktree) if fresh else self.main_tips.get(repo)
            if tip is None:
                continue
            try:
                paths = await gitops.changed_paths(worktree, base, main=tip)
            except gitops.GitError:
                return why
            if protected_hit(repo, paths, protected) is None:
                self.main_tips[repo] = tip
                return None
        return why

    async def main_tip(self, repo: str, worktree: Path) -> str | None:
        run = self.run
        origins = run.credentials.origins.get(repo) or []
        if not origins:
            return None
        try:
            with run.credentials.ticketed(run.daemon.env) as env:
                return await gitops.main_tip(worktree, origins[0], env=env)
        except gitops.GitError as exc:
            log.warning("the watchdog could not read main on origin", extra={"run_id": run.id, "error": str(exc)})
            return None
