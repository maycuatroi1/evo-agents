"""A task run (kind ``task``, ``TaskRun``, ``evo_agents.hub.tasks.runs``): a headless agent of a plugin's agent type on
a task the plugin handed it, which may change code.

The daemon takes the run's leases for the repos of its project it has a checkout of (the others it leaves out, saying
so), checks it can read each, and makes the directory ``~/.evo/worker/worktrees/<project>-<run>`` with a writable
worktree of each, on the run's branch ``task/<id>`` (the id of the run the plugin's dispatch made), from origin's
branch when an earlier attempt pushed it already, else from origin's branch the task names as that repo's base
(``task_runs.base_problem``), else from origin's default branch (``branch_work``); the one repo whose branch the task
names (``task_runs.branch_problem``) on that branch instead, pushed back to it. The agent works
in EVO_RUN_KIND ``task``, one turn, unless the task tells it to ask a person a decision (``evo-agents worker ask``): a
turn that ends with one open leaves the run ``waiting`` for the answer, which starts the next turn in the same session
(``task_runs.ANSWER_PROMPT``), and a run the hub parks keeps its session and worktrees for the run that resumes it
(``Conversation.adopt``, ``task_runs.RESUME_PROMPT``). When no decision is left open, the daemon commits what the agent
left in each worktree and pushes the run's branch of each repo whose commits the branch lacks on origin, never a
default branch and never forced (``gitops.check_push``, kind ``task``), tells the hub (POST
/v1/worker/runs/{id}/task/pulls), which opens a draft pull request of it and never merges, and reports ``done``; the hub
tells the plugin (``task.result``).
"""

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
    """The repos of the run whose entry names a branch other than the run's ``branch``: the branch its task names."""
    named = {}
    for entry in repos or []:
        if isinstance(entry, dict) and isinstance(entry.get("repo"), str) and isinstance(entry.get("branch"), str):
            if entry["branch"] and entry["branch"] != branch:
                named[entry["repo"]] = entry["branch"]
    return named


def _bases(repos) -> dict[str, str]:
    """The repos of the run whose entry names a base: the branch of origin its worktree starts from."""
    found = {}
    for entry in repos or []:
        if isinstance(entry, dict) and isinstance(entry.get("repo"), str) and isinstance(entry.get("base"), str):
            if entry["base"]:
                found[entry["repo"]] = entry["base"]
    return found


class TaskRun(RunKind):
    """A task run: a writable worktree of each repo of its project this worker has a checkout of, on the run's branch,
    the agent's turn on the task, and the next turns while a decision it asked waits for its answer, and the branch of
    each repo it changed pushed at its end, with the hub told so for the draft pull request."""

    traits = run_kinds.KINDS["task"]
    chat = False
    leaves_branch = False  # its worktrees stay on the run's branch until the cleanup of old runs: the next attempt
    # starts from what was pushed of it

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
        self.work = BranchWork(run, self.directory, self.branch, TASK, self.named, self.bases)  # its worktrees, push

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
        if resume_of is not None:  # the parked run's directory, worktrees and session, when they are still here
            self.conversation.adopt()
        names = [entry.get("repo") for entry in repos]
        await access.take_credentials(run, names, best_effort=True)  # cloning those it lacks first
        run.check()
        held = self.work.held_repos(repos)
        names = [entry["repo"] for entry in held]
        await access.check(run, names, path=access.run_path(run), fetched=self.work.adopted(names))
        run.check()
        await self.work.prepare(held)
        prompt, session_id = await self.conversation.first_turn(self.prompt())
        await self.conversation.turns(cls, prompt, session_id)
        await self.work.send_back(self.conversation, cls)  # work left on a branch the push cannot take
        run.summary = verify.read_summary(run, self.directory.path)
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        diffstat = await self.work.push_repos()
        await run.reports.end(
            "done", diffstat=diffstat, summary=run.summary, usage=run.outcome.usage if run.outcome else None
        )

    async def after_turn(self) -> list[dict]:
        """After each turn: while a decision the agent asked is open, the run waits for its answer, which starts the
        next turn (``Conversation.wait_for_owner``; Parked once the hub parks it); none open ends the turns."""
        return await self.conversation.wait_for_owner(self.conversation.open_asked())

    def prompt(self) -> str:
        """The run's prompt, with where each repo's worktree is when a folder is not named as its repo, and the repos
        this worker has no checkout of."""
        prompt = self.run.spec.get("prompt") or ""
        extra = self.work.where()
        return runs.clip(prompt + "\n".join(extra) + ("\n" if extra else ""), runs.MAX_PROMPT_BYTES)
