"""A review run (kind ``review``): the Curator's Reviewer of one night of a project."""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

from evo_agents.hub.runs import core as runs
from evo_agents.worker import figures
from evo_agents.worker.runner import access, verify
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import log
from evo_agents.worker.runner.conversation import Conversation
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.kind import RunKind

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

WORKTREE_FIGURES = "worktree-figures.json"


class ReviewRun(RunKind):
    traits = run_kinds.KINDS["review"]
    chat = False
    uploads_diff = False

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or f"review of {run.spec.get('project')}"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(run, self.directory)
        self.unreadable: list[str] = []

    async def steps(self) -> None:
        run, spec = self.run, self.run.spec
        repos = [entry for entry in spec.get("repos") or [] if isinstance(entry, dict)]
        names = ", ".join(str(entry.get("repo")) for entry in repos) or "no repo"
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: the review of project {run.project} over "
            f"{names}, {run.runtime}, {run.mode}, timeout {run.timeout_s // 60} min of agent time. It reads only: "
            "nothing is committed or pushed."
        )
        cls = run.agent.runtime_class()
        run.agent.check_interactive(cls)
        names = [entry.get("repo") for entry in repos]
        await access.take_credentials(run, names)
        run.check()
        if names:
            kept = await access.check(run, names, path=access.run_path(run), skip_unreadable=True)
            self.unreadable = [name for name in names if name not in kept]
            names = kept
            repos = [entry for entry in repos if entry.get("repo") in names]
            run.check()
        await self.directory.prepare_detached(repos)
        run.check()
        await self.count_figures()
        await self.conversation.turns(cls, self.prompt(), None)
        run.summary = verify.read_summary(run, self.directory.path)
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        await run.reports.end("done", summary=run.summary, usage=run.outcome.usage if run.outcome else None)

    async def count_figures(self) -> None:
        run = self.run
        worktrees = {name: workspace.worktree for name, workspace in self.directory.workspaces.items()}
        try:
            found = await asyncio.to_thread(figures.scan, worktrees)
        except Exception:
            log.exception("the worktrees' figures were not counted", extra={"run_id": run.id})
            return
        path = self.directory.path / runs.RESULT_DIR / WORKTREE_FIGURES
        with contextlib.suppress(OSError):
            path.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
        counts = {key: len(value) for key, value in found.items()}
        run.note(
            f"Counted in the worktrees: {counts['reports']} open items of reports, {counts['learned_skills']} learned "
            f"skills waiting for review ({runs.RESULT_DIR}/{WORKTREE_FIGURES}).",
            worktree_figures=counts,
        )

    def prompt(self) -> str:
        prompt = self.run.spec.get("prompt") or ""
        moved = self.directory.moved()
        extra = [
            "",
            f"The worker counted the open items of reports and the learned skills waiting for review in the worktrees: "
            f"{runs.RESULT_DIR}/{WORKTREE_FIGURES}.",
        ]
        if self.unreadable:
            extra += [f"Repos of the project git cannot read, left out of this run: {', '.join(self.unreadable)}."]
        if moved:
            extra += ["Worktree folders that are not named as their repo:", *moved]
        return runs.clip(prompt + "\n".join(extra) + "\n", runs.MAX_PROMPT_BYTES)
