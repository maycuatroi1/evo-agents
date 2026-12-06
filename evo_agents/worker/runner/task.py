"""A task run (kind ``task``): a headless agent of a plugin's agent type on a task the plugin handed it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from evo_agents.hub.runs import core as runs
from evo_agents.hub.tasks import runs as task_runs
from evo_agents.worker.runner import access, verify
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.branch_work import BranchWork, Kind
from evo_agents.worker.runner.common import Parked, RunFailed
from evo_agents.worker.runner.conversation import Conversation
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.kind import RunKind

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

TASK = Kind("task", "task/pulls", "as a draft pull request", "let the plugin hand the task again")


def _named_branches(repos, branch: str) -> dict[str, str]:
    named = {}
    for entry in repos or []:
        if isinstance(entry, dict) and isinstance(entry.get("repo"), str) and isinstance(entry.get("branch"), str):
            if entry["branch"] and entry["branch"] != branch:
                named[entry["repo"]] = entry["branch"]
    return named


def _bases(repos) -> dict[str, str]:
    found = {}
    for entry in repos or []:
        if isinstance(entry, dict) and isinstance(entry.get("repo"), str) and isinstance(entry.get("base"), str):
            if entry["base"]:
                found[entry["repo"]] = entry["base"]
    return found


class TaskRun(RunKind):
    traits = run_kinds.KINDS["task"]
    chat = False
    leaves_branch = False

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or f"task run of {run.spec.get('project')}"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(
            run,
            self.directory,
            reply_prompt=task_runs.ANSWER_PROMPT,
            resume_prompt=task_runs.RESUME_PROMPT,
            after_turn=self.after_turn,
        )
        self.branch = str(run.spec.get("branch") or task_runs.branch_of(run.id))
        self.named = _named_branches(run.spec.get("repos"), self.branch)
        self.bases = _bases(run.spec.get("repos"))
        self.work = BranchWork(run, self.directory, self.branch, TASK, self.named, self.bases)

    async def steps(self) -> None:
        try:
            await self._work()
        except Parked:
            await self.conversation.park()

    async def _work(self) -> None:
        run, spec = self.run, self.run.spec
        repos = [entry for entry in spec.get("repos") or [] if isinstance(entry, dict)]
        resume_of = self.conversation.resume_of
        goes_on = f", going on from parked run #{resume_of}" if resume_of else ""
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: a task run of project {run.project} on "
            f"{self.branch}, {run.runtime}, timeout {run.timeout_s // 60} min of agent time{goes_on}."
        )
        cls = run.agent.runtime_class()
        if run.mode == "interactive":
            raise RunFailed("a task run runs headless only")
        if not task_runs.is_task_branch(self.branch):
            raise RunFailed(f"a task run works on a branch task/<run>, not {self.branch}")
        for name, branch in self.named.items():
            problem = task_runs.branch_problem(branch)
            if problem is not None:
                raise RunFailed(f"the task names {branch} of {name}: {problem}")
        for name, base in self.bases.items():
            problem = task_runs.base_problem(base)
            if problem is not None:
                raise RunFailed(f"the task names {base} of {name} to start from: {problem}")
        if resume_of is not None:
            self.conversation.adopt()
        names = [entry.get("repo") for entry in repos]
        await access.take_credentials(run, names, best_effort=True)
        run.check()
        held = self.work.held_repos(repos)
        names = [entry["repo"] for entry in held]
        await access.check(run, names, path=access.run_path(run), fetched=self.work.adopted(names))
        run.check()
        await self.work.prepare(held)
        prompt, session_id = await self.conversation.first_turn(self.prompt())
        await self.conversation.turns(cls, prompt, session_id)
        await self.work.send_back(self.conversation, cls)
        run.summary = verify.read_summary(run, self.directory.path)
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        diffstat = await self.work.push_repos()
        await run.reports.end(
            "done", diffstat=diffstat, summary=run.summary, usage=run.outcome.usage if run.outcome else None
        )

    async def after_turn(self) -> list[dict]:
        return await self.conversation.wait_for_owner(self.conversation.open_asked())

    def prompt(self) -> str:
        prompt = self.run.spec.get("prompt") or ""
        extra = self.work.where()
        return runs.clip(prompt + "\n".join(extra) + ("\n" if extra else ""), runs.MAX_PROMPT_BYTES)
