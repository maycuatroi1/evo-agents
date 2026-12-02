"""A judge run (kind ``judge``, ``JudgeRun``): the Curator's Judge of one change, or the Judge of a merge request of
the hub's merge queue on GitLab, whose claim names no change (``merge_gate.judges_merge_request``): it reads its inputs
from GET /v1/worker/runs/{id}/merge-judge and posts its verdict, with what the Judge said of each dimension
(``merge_gate.dimensions_from_message``), the findings it raised and its marks of earlier ones
(``merge_gate.findings_from_message``), to POST /v1/worker/runs/{id}/merge-verdict, the rest as below.

Once it holds its leases, the worker reads the plan's verify commands and the project's hidden checks from the hub
(GET /v1/worker/runs/{id}/judge with the run's own key, which the claim handed the daemon and only its memory holds;
the checks are held in memory, never written to a file, an event or a log line), and its preflight looks for the
program of each on PATH: one missing fails the run with missing_tool and no verdict, a hidden check named by its
number alone, so the hub has the change judged again. Its worktree is detached at the commit it judges (the pull
request's head, else the tip of the change's branch on origin), made and read with no hook of the checkout; the worker
reads the diff from the merge base with origin's default branch before any code of the change runs, finds the signs
of score hacking in it (``evo_agents.hub.diff_signs.hack_signs``; a diff longer than the worker reads is a sign too),
and runs the hidden checks, then the verify commands, in the worktree as code it does not trust
(``evo_agents.worker.untrusted``): each one on the standard input of ``/bin/sh -s``, in a session of its own, with an
environment that holds neither the worker's home nor the run's id nor a credential, the worktree put back at the
commit judged before it, and every process it left killed after it. For a change of knowledge.yaml the inputs name
(``knowledge``), it then runs harness validate and a trial sync of each source the change edits
(``evo_agents.worker.runner.judge_knowledge``), their results among the verify results. It then starts the Judge's
agent, unless a sign
already fails the change, on the worktree put back again, the hub's prompt and what it ran (exit codes alone for the
hidden checks). The agent's verdict is the JSON object that ends its last message (``judge.verdict_from_message``),
which reaches the worker from the agent's own output: no file the code under test could write.

A sign fails the change unjudged, except for a merge check, and for a merge request of the queue whose claim says an
admin passed gate 3 at the head judged (``signs_passed``, ``evo_agents.hub.server.merge.service.passes.covers``): there the
Judge's agent starts and weighs each sign against the plan (``judge.WEIGH_SIGNS``), and the verdict says so
(``signs_weighed``).

For a merge check, each check that failed on the merge result runs again on origin's base branch alone (``on_base``):
its exit code there goes with its result (``base_exit_code``), and the Judge reads that a check the base fails too is
not the change's. The hub then holds such a failure for its triage (``evo_agents.hub.merge.infra``) instead of handing
it to the plan run, which cannot fix the base. A verify the base fails too runs once more on the pull request's head
alone (``head_exit_code``): one that fails there as well is one the pull request does not change, which the hub skips.

Once a verdict exists and no sign fails the change, the run also does the security pass (``run_security_pass``,
``evo_agents.hub.security_pass``): a find turn and one false-positive filter turn per finding, each a new session of the
agent that never sees the Builder's transcript, whose outcome (the dimension ``security``, its findings with path and
line, the turns and their cost) is posted with the verdict. The worker posts the
verdict with the run's key and the paths the diff touches (POST /v1/worker/runs/{id}/verdict) and ends the run done,
committing and pushing nothing.
"""

from __future__ import annotations

import shlex
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub import diff_signs, knowledge_diff, security_pass
from evo_agents.hub.curator import judge
from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.runs import core as runs
from evo_agents.infra.text import shorten
from evo_agents.worker import gitops, untrusted, venvs
from evo_agents.worker.checkouts import default_branch_of
from evo_agents.worker.hubapi import HubProblem, Unreachable, hub_retry
from evo_agents.worker.runner import access, judge_knowledge, origin, verify
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import RunFailed
from evo_agents.worker.runner.conversation import Conversation
from evo_agents.worker.runner.directory import RunDirectory
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.sessions import LARGEST, add_usage
from evo_agents.worker.runner.transitions import MAX_SUMMARY_CHARS
from evo_agents.worker.runner.verify import verify_event

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

# The merge of the base into the head in the object store alone; git before 2.38 (Ubuntu 22.04 ships 2.34) has no
# --write-tree and answers USAGE with its usage text, so the merge is then made in a worktree of its own.
VERDICT_TRIES = 6  # calls of the hub it answers 5xx, 429 or nothing to (inputs, verdict), before the run fails
MERGE_CHECK_ENV = "EVO_JUDGE_MERGE_CHECK"  # set to 1 for the checks of a merge check
VERDICT_FIRST_DELAY = 5.0  # seconds before the second post, doubling
VERDICT_MOST_DELAY = 60.0  # seconds between two posts at most
WRITE_TREE = ("merge-tree", "--write-tree", "--name-only", "--no-messages")
USAGE = 129
IDENTITY = {
    "GIT_AUTHOR_NAME": "evo-agents judge",
    "GIT_AUTHOR_EMAIL": "judge@evo-agents.invalid",
    "GIT_COMMITTER_NAME": "evo-agents judge",
    "GIT_COMMITTER_EMAIL": "judge@evo-agents.invalid",
}


async def merge_in_worktree(checkout: Path, target: str, head: str, env: dict[str, str]) -> tuple[int, str, str]:
    """What ``git merge-tree --write-tree --name-only`` answers, for a git before 2.38: ``target`` merged into
    ``head`` in a detached worktree of its own, removed after; (0, the tree, "") or (1, a line, then the paths that
    conflict, "")."""
    with tempfile.TemporaryDirectory(prefix="evo-judge-merge-") as scratch:
        path = Path(scratch) / "merge"
        await gitops.RunGit(checkout).arun("worktree", "add", "--detach", "--quiet", str(path), head, env=env)
        try:
            merged = await gitops.RunGit(path).arun(
                "merge", "--no-ff", "--no-commit", "--quiet", target, check=False, env={**env, **IDENTITY}
            )
            if merged[0] == 0:
                return 0, (await gitops.RunGit(path).arun("write-tree", env=env))[1], ""
            _, conflicted, _ = await gitops.RunGit(path).arun(
                "diff", "--name-only", "--diff-filter=U", check=False, env=env
            )
            return (1, f"conflict\n{conflicted}", "") if conflicted.strip() else merged
        finally:
            await gitops.RunGit(checkout).arun("worktree", "remove", "--force", str(path), check=False, env=env)


class JudgeRun(RunKind):
    """A judge run: the change at the commit it judges, its diff read for signs of score hacking, the project's hidden
    checks and the plan's verify commands run in its worktree as code the worker does not trust, the Judge's agent on
    what they found, and the verdict, which ends the agent's last message, posted; nothing committed or pushed."""

    traits = run_kinds.KINDS["judge"]
    chat = False
    uploads_diff = False  # it changes nothing

    def __init__(self, run: Run):
        self.run = run
        change = run.curator or {}
        self.merge = merge_gate.judges_merge_request(change)  # a merge request of the hub's merge queue
        judged = f"merge request {change.get('pr_url')}" if self.merge else f"change #{change.get('change_id')}"
        run.title = run.spec.get("title") or f"judge of {judged}"
        self.directory = RunDirectory(run)
        self.conversation = Conversation(run, self.directory)
        self.head: str | None = None
        self.merge_base: str | None = None
        self.evolvable: list[str] = []  # the charter's evolve.evolvable_paths: no protected_path sign for these
        self.merge_result = bool(change.get("merge_result"))  # a merge check's: the checks run on head and base merged
        # A merge request of the queue whose gate 3 an admin passed at the head judged (``merge.service.passes.covers``).
        self.signs_passed = self.merge and bool(change.get("signs_passed"))
        # A merge check's Judge weighs the signs against the plan rather than the signs failing the change unjudged:
        # run #1673 failed pull request #462 on the golden contract additions its plan's criterion a7 asked for. So does
        # the queue's once an admin passed gate 3: before, its run failed the merge request unjudged after the pass.
        self.weighs_signs = self.merge_result or self.signs_passed
        self.tested: str | None = None  # the commit the checks run at: the head, or its merge with the base
        self.at: str | None = None  # the commit ``restore`` put the worktree at last, which the watchdog compares with
        self.moving = False  # while ``restore`` moves the worktree, which the watchdog then leaves alone
        self.conflicts: list[str] | None = None  # where merging the base into the head conflicts
        self.base_tip: str | None = None  # a merge check's: origin's base branch, which a failed check runs on again
        self.base_branch: str | None = None
        self.git_dir: str | None = None  # the worktree's git directory, as it was made
        self.dimensions: dict | None = None  # what the Judge of a merge request said of each dimension
        self.findings: list[dict] = []  # what it found wrong
        self.prior: dict[str, dict] = {}  # its marks of the findings of earlier rounds
        self.usage: dict | None = None  # the Judge's turns and the security pass's, added up
        self.wanted: venvs.Wanted | None = None  # the Python environment the change's repo asks of its worktree
        self.uv: str | None = None  # the uv that makes it

    async def steps(self) -> None:
        run, change = self.run, self.run.curator or {}
        repos = [entry for entry in run.spec.get("repos") or [] if isinstance(entry, dict)]
        judged = (
            f"merge request {change.get('pr_url')} of the hub's merge queue"
            if self.merge
            else f"the Curator's change #{change.get('change_id')}"
        )
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: the Judge of {judged} of project "
            f"{run.project}, {run.runtime}, timeout {run.timeout_s // 60} min of agent time. It reads and judges: "
            "nothing is committed or pushed, and the Builder's transcript is not read."
        )
        cls = run.agent.runtime_class()
        if len(repos) != 1 or not repos[0].get("repo"):
            raise RunFailed("a judge run judges a change of one repo")
        name = repos[0]["repo"]
        await access.take_credentials(run, [name])
        run.check()
        inputs = await self.inputs()
        hidden = [item for item in inputs.get("hidden_checks") or [] if isinstance(item, str)]
        verify_commands = [item for item in inputs.get("verify") or [] if isinstance(item, str)]
        protected = [item for item in inputs.get("protected_paths") or [] if isinstance(item, str)]
        self.evolvable = [item for item in inputs.get("evolvable_paths") or [] if isinstance(item, str)]
        knowledge = judge_knowledge.wanted(inputs)
        needed = verify_commands + ([knowledge_diff.JUDGE_VALIDATE] if knowledge is not None else [])
        try:  # a program missing fails the run, not the change: it is judged again elsewhere (JUDGE_ATTEMPTS)
            await access.check(run, [name], path=self.run_path(), verify=needed, hidden=hidden)
        except RunFailed:
            hidden.clear()
            inputs.clear()
            raise
        run.check()
        await self.prepare(name, change)
        run.check()
        if self.conflicts is not None:  # a merge check whose head needs a rebase: nothing to run
            hidden.clear()
            inputs.clear()
            await self.post(self.conflict_body())
            return
        workspace = self.directory.workspaces[name]
        files, signs = await self.read_diff(workspace, name, protected, verify_commands)
        self.environment(name, workspace.worktree)
        results = await self.run_hidden(workspace.worktree, hidden)
        await self.on_base(workspace.worktree, results, hidden, hidden=True)
        hidden.clear()  # the commands go: only their exit codes stay
        inputs.clear()
        checks = await self.run_checks(workspace.worktree, verify_commands)
        await self.on_base(workspace.worktree, checks, verify_commands)
        if knowledge is not None:  # a change of knowledge.yaml: harness validate, a trial sync of each source
            checks += await judge_knowledge.run_checks(self, workspace.worktree, knowledge)
        verdict, reasons = await self.ask_judge(cls, workspace.worktree, checks, results, signs)
        self.usage = run.outcome.usage if run.outcome else None
        judged = verdict is not None and (self.weighs_signs or not signs)
        security = await self.run_security_pass(cls, workspace.worktree) if judged else None
        body = {
            "verdict": verdict,
            "reasons": reasons,
            "head_sha": self.head,
            "base_sha": self.merge_base,
            "verify": checks,
            "hidden": results,
            "signs": signs,
            "paths": diff_signs.changed_paths(files)[: judge.MAX_PATHS],
            "security": security,
        }
        if self.merge:
            body.update(
                dimensions=self.dimensions,
                findings=self.findings,
                prior=self.prior,
                signs_weighed=self.weighs_signs and bool(signs),
            )
        await self.post(body)

    def run_path(self) -> str | None:
        """The PATH the change's verify commands and hidden checks run with: the one of the environment they get
        (``untrusted.scrubbed_env``)."""
        return untrusted.scrubbed_env(self.run.daemon.env).get("PATH")

    async def inputs(self) -> dict:
        """What the hub gives the Judge to read, asked with the run's own key; held in memory alone."""
        run = self.run
        ask = run.daemon.hub.merge_judge_inputs if self.merge else run.daemon.hub.judge_inputs
        found = await self.again_on_5xx(lambda: ask(run.id, run.judge_key), "give the Judge its inputs")
        return found if isinstance(found, dict) else {}

    async def again_on_5xx(self, call, what: str):
        """``call()``'s answer, called again while the hub answers 5xx, 429 or nothing, up to VERDICT_TRIES times: a
        hub that redeploys does so for a while (run #1671 lost its verdict and run #1697 its inputs to a 502). Any
        other refusal, or the last try's, fails the run with the hub did not ``what``."""

        def passing(exc: BaseException) -> bool:
            if not isinstance(exc, HubProblem):
                return False
            return isinstance(exc, Unreachable) or (exc.status or 0) >= 500 or exc.status == 429

        policy = replace(
            hub_retry(VERDICT_TRIES, first=VERDICT_FIRST_DELAY, most=VERDICT_MOST_DELAY), retry_on=passing, asked=None
        )
        try:
            return await policy.acall(
                call,
                retrying=lambda exc, delay: self.run.note(
                    f"The hub did not {what} ({exc}): trying again in {delay:.0f} s."
                ),
            )
        except HubProblem as exc:
            raise RunFailed(f"the hub did not {what}: {exc}") from None

    async def prepare(self, name: str, change: dict) -> None:
        """The run's directory with a worktree of ``name`` detached at the commit to judge, made with no hook of the
        checkout, and the merge base with origin's default branch, which the diff starts at."""
        run = self.run
        self.directory.claim("queue the judge run again")
        self.directory.enter()
        checkout = run.daemon.checkout_for(run.project, name)
        if checkout is None:
            raise RunFailed(f"this worker has no checkout of {run.project}/{name}")
        path = self.directory.path / gitops.folder_name(name)
        async with run.daemon.repo_lock(checkout):
            if not await gitops.has_remote(checkout):
                raise RunFailed(f"the checkout at {checkout} has no remote named origin to fetch from")
            await origin.fetch(run, checkout)
            head = await self.judged_commit(checkout, name, change)
            remote_head = await gitops.remote_default_branch(checkout)
            base_branch = (
                change.get("base_branch")
                or remote_head
                or default_branch_of(run.daemon.config, run.project, name)
                or "main"
            )
            target = await gitops.rev(checkout, f"refs/remotes/origin/{base_branch}")
            base = await gitops.merge_base(checkout, target, head) if target else None
            if base is None:
                raise RunFailed(f"{name}: no merge base of {head[:12]} with origin's {base_branch}")
            try:
                await gitops.add_detached_worktree(checkout, path, head, env=gitops.without_hooks(run.daemon.env))
            except gitops.GitError as exc:
                raise RunFailed(f"cannot make the worktree {path}: {exc}") from None
            self.git_dir = await gitops.git_dir(path)
            if self.git_dir is None:
                raise RunFailed(f"the worktree {path} has no git directory of its own")
            self.tested = head
            if self.merge_result:
                self.tested, self.conflicts = await self.merge_with_base(checkout, target, head, base_branch)
                self.base_tip, self.base_branch = target, base_branch
        self.head, self.merge_base = head, base
        self.directory.workspaces[name] = gitops.Workspace(
            repo=name,
            branch=change.get("branch") or "HEAD",
            plan_branch=None,
            checkout=checkout,
            worktree=path,
            local_branch="HEAD",
            base=head,
            protected=(),
        )
        (self.directory.path / runs.RESULT_DIR).mkdir(mode=0o700, exist_ok=True)
        self.directory.save()
        run.note(
            f"Worktree {path} of {name}, detached at {head[:12]}, the commit judged; its diff starts at {base[:12]}, "
            f"the merge base with origin's {base_branch}.",
            worktree=str(path),
        )

    async def merge_with_base(
        self, checkout: Path, target: str, head: str, base_branch: str
    ) -> tuple[str | None, list[str] | None]:
        """(the commit of ``head`` merged with ``target``, origin's ``base_branch`` now, made in the object store alone
        with no branch, work tree or hook touched; None) for a merge check, or (None, the paths that conflict) when
        the head needs a rebase. ``git merge-tree --write-tree`` merges without a work tree; exit 1 is a conflict. A
        git without it merges in a worktree of its own (``merge_in_worktree``)."""
        env = gitops.without_hooks(self.run.daemon.env)
        code, out, err = await gitops.RunGit(checkout).arun(*WRITE_TREE, target, head, check=False, env=env)
        if code == USAGE and "usage: git merge-tree" in err + out:
            code, out, err = await merge_in_worktree(checkout, target, head, env)
        lines = [line for line in out.splitlines() if line.strip()]
        if code == 1:
            self.run.note(f"Merging origin's {base_branch} into {head[:12]} conflicts: the head needs a rebase.")
            return None, list(dict.fromkeys(lines[1:]))[: judge.MAX_PATHS]
        if code != 0 or not lines:
            raise RunFailed(f"cannot merge origin's {base_branch} into {head[:12]}: {err.strip() or out.strip()}")
        message = f"The merge check's merge of origin/{base_branch} into {head[:12]}"
        _, made, _ = await gitops.RunGit(checkout).arun(
            "commit-tree", lines[0], "-p", head, "-p", target, "-m", message, env={**env, **IDENTITY}
        )
        self.run.note(f"Merged origin's {base_branch} into {head[:12]} as {made.strip()[:12]}: the checks run there.")
        return made.strip(), None

    def conflict_body(self) -> dict:
        """The verdict of a merge check whose head needs a rebase: no Judge, the paths that conflict."""
        return {
            "verdict": None,
            "reasons": "needs a rebase: merging the base into the head conflicts",
            "head_sha": self.head,
            "base_sha": self.merge_base,
            "conflicts": self.conflicts,
        }

    async def judged_commit(self, checkout: Path, name: str, change: dict) -> str:
        """The commit to judge: the pull request's head, else the tip of the change's branch on origin; RunFailed
        when origin has neither."""
        wanted = change.get("head_sha")
        branch = change.get("branch")
        head = await gitops.rev(checkout, wanted) if judge.is_sha(wanted) else None
        if head is None and wanted:
            raise RunFailed(f"origin of {name} has no commit {wanted[:12]}: the pull request's head is not there")
        if head is None and branch:
            head = await gitops.rev(checkout, f"refs/remotes/origin/{branch}")
        if head is None:
            raise RunFailed(f"origin of {name} has no branch {branch}: there is nothing to judge")
        return head

    async def read_diff(
        self, workspace: gitops.Workspace, name: str, protected: list[str], verify_commands: list[str]
    ) -> tuple[list, list[dict]]:
        """The files of the change's diff and the signs of score hacking in it. The diff is read before any code of
        the change runs, with no textconv of the repository; one longer than the worker reads is a sign itself."""
        run = self.run
        diff, too_long = await gitops.diff_text(
            workspace.worktree, self.merge_base, self.head, env=gitops.without_hooks(run.daemon.env)
        )
        files = diff_signs.parse_diff(diff)
        signs = diff_signs.hack_signs(
            files,
            repo=name,
            protected=protected,
            verify_commands=verify_commands,
            evolvable=self.evolvable,
        )
        if too_long:  # first, so the cap on signs never drops it
            cut_sign = {
                "kind": "diff_unreadable",
                "path": "(the diff)",
                "line": None,
                "text": f"the diff is longer than the {gitops.DIFF_TEXT_LIMIT} characters the worker reads",
            }
            signs = [cut_sign, *signs][: diff_signs.MAX_SIGNS]
        if signs:
            kinds = ", ".join(sorted({item["kind"] for item in signs}))
            then = (
                "the Judge weighs each against the plan"
                if self.weighs_signs
                else "the change fails, and its Judge does not start"
            )
            if self.signs_passed:
                then = f"an admin passed gate 3 at this head, so {then}"
            run.note(f"The diff shows signs of score hacking ({kinds}): {then}.")
        return files, signs

    async def ask_judge(
        self, cls, cwd: Path, checks: list[dict], results: list[dict], signs: list[dict]
    ) -> tuple[str | None, str | None]:
        """The Judge's verdict and its reasons, unless a sign already fails the change (a merge check's Judge, and the
        queue's whose claim says an admin passed gate 3, weigh them instead): its agent on the worktree put back again,
        the hub's prompt and what the worker ran."""
        if signs and not self.weighs_signs:
            return None, None
        await self.restore(cwd)
        ran = judge.results_text(checks, results, signs) + (judge.WEIGH_SIGNS if signs else "")
        prompt = runs.clip(self.prompt() + ran, runs.MAX_PROMPT_BYTES)
        await self.conversation.turns(cls, prompt, None)
        return self.read_verdict()

    def last_message(self) -> str | None:
        outcome = self.run.outcome
        return outcome.summary if outcome is not None else None

    async def run_security_pass(self, cls, cwd: Path) -> dict:
        """The security pass (``evo_agents.hub.security_pass``): a turn that finds, in a session of its own on the
        worktree put back at the commit judged, then a turn for each finding it raised that filters false positives,
        each a session of its own too; none sees the Judge's reply or anything the Builder wrote. The result for the
        verdict, with the turns and cost the pass added. A pass that gives no findings object fails the dimension."""
        run, base = self.run, self.merge_base
        spent: dict | None = None
        turns = 0

        async def turn(prompt: str) -> str | None:
            nonlocal spent, turns
            await self.restore(cwd)
            await self.conversation.turns(cls, prompt, None)
            turns += 1
            spent = add_usage(spent, run.outcome.usage if run.outcome else None, largest=LARGEST)
            return self.last_message()

        found = security_pass.candidates(await turn(security_pass.find_prompt(base)))
        scored = []
        for item in (found or [])[: security_pass.MAX_CANDIDATES]:
            scored.append((item, security_pass.score(await turn(security_pass.filter_prompt(base, item)))[0]))
        over = max(len(found or []) - security_pass.MAX_CANDIDATES, 0)
        outcome = security_pass.result(found, scored, over=over)
        self.usage = add_usage(self.usage, spent, largest=LARGEST)
        cost = (spent or {}).get("total_cost_usd")
        cost = round(float(cost), 6) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
        run.note(
            f"Security pass: {len(found or [])} candidate(s), {len(outcome['findings'])} finding(s) kept, {turns} "
            f"agent turn(s)" + (f", ${cost} on top of the Judge's own cost." if cost is not None else "."),
            security_turns=turns,
            security_cost_usd=cost,
        )
        return {
            "verdict": outcome["dimension"]["verdict"],
            "reason": outcome["dimension"]["reason"],
            "findings": [{k: item[k] for k in ("path", "line", "text")} for item in outcome["findings"]],
            "candidates": len(found or []),
            "turns": turns,
            "cost_usd": cost,
        }

    async def post(self, body: dict) -> None:
        """Post the verdict with the run's own key, and end the run done."""
        run = self.run
        send = run.daemon.hub.merge_verdict if self.merge else run.daemon.hub.verdict
        answer = await self.again_on_5xx(lambda: send(run.id, body, run.judge_key), "take the Judge's verdict")
        passed = answer.get("passed") if isinstance(answer, dict) else None
        reasons = body["reasons"]
        run.summary = f"The Judge {'passed' if passed else 'failed'} the change" + (f": {reasons}" if reasons else ".")
        run.note(run.summary, passed=passed)
        await self.conversation.ensure_running()
        await run.reports.report("verifying")
        run.check()
        await run.reports.end("done", summary=shorten(run.summary, MAX_SUMMARY_CHARS), usage=self.usage)

    async def restore(self, cwd: Path, at: str | None = None) -> None:
        """Put the worktree back at the commit judged, or at ``at``: what a command of the change wrote in it before
        goes."""
        run, commit = self.run, at or self.head
        self.moving = True
        try:
            await gitops.restore(cwd, commit, expected_git_dir=self.git_dir, env=gitops.without_hooks(run.daemon.env))
        except gitops.GitError as exc:
            raise RunFailed(f"the worktree {cwd} could not be put back at {commit[:12]}: {exc}") from None
        finally:
            self.moving = False
        self.at = commit

    def environment(self, name: str, worktree: Path) -> None:
        """Read what Python environment the change's repo asks of its worktree (``venvs.wanted``, at the commit the
        checks run at), and the uv that makes it on the PATH of the checks; none when it asks for none, its settings
        do not read, or uv is not there, each noted: the checks then run with the PATH alone, as before."""
        run = self.run
        try:
            wanted = venvs.wanted(worktree)
        except ValueError as exc:
            run.note(f"{name}: {exc}; the checks run without a Python environment of the worktree.")
            return
        if wanted is None:
            return
        uv = shutil.which("uv", path=self.run_path())
        if uv is None:
            run.note(
                f"{name} asks for a Python environment of its worktree and uv is not on PATH: the checks run without it."
            )
            return
        self.wanted, self.uv = wanted, uv
        run.note(
            f"{name} asks for a Python environment of its worktree: before each check, `uv sync --frozen` makes it as "
            "code of the change, and its bin directory goes first on the check's PATH.",
            repo=name,
        )

    async def run_untrusted(self, command: str, cwd: Path, at: str | None = None) -> tuple[int, str]:
        """(exit code, the end of its output) of ``command``, code of the change the worker does not trust, in the
        worktree put back at the commit judged, or for a merge check its merge with the base (``verify.run_untrusted``),
        or at ``at``.
        When the repo asks for a Python environment of its worktree (``environment``), its commands run first, as code
        of the change too, and ``command`` runs with its bin directory first on the PATH, as a plan run's verify does:
        the change's own pinned tools, not the machine's (run #1579 judged with a stale ruff and CLI). The restore
        before the next command removes it with the rest of what a command left."""
        await self.restore(cwd, at or self.tested)
        # MERGE_CHECK_ENV tells a check it runs for a merge check, whose Judge weighs changed tests against the plan:
        # a charter's check of the old tests skips there (they fail on expectations a plan changes on purpose).
        marked = {MERGE_CHECK_ENV: "1"} if self.merge_result else {}
        if self.wanted is None or self.uv is None:
            return await verify.run_untrusted(self.run, command, cwd, extra_env=marked or None)
        # UV_VENV_CLEAR: a check that makes .venv itself replaces the one made here; `uv venv` refuses an existing
        # one with exit 2, which failed two hidden checks of every pull request from 2026-11-04 (runs #1591, #1673).
        env = {"PATH": venvs.front(self.run_path(), [str(venvs.bin_dir(cwd))]), "UV_VENV_CLEAR": "1", **marked}
        for making in self.wanted.commands(self.uv):
            code, output = await verify.run_untrusted(
                self.run, shlex.join(making), cwd, extra_env=env, without=venvs.FOREIGN
            )
            if code != 0:
                return code, f"`{venvs.shown(making)}` exited {code} before the command ran:\n{output}"
        return await verify.run_untrusted(self.run, command, cwd, extra_env=env, without=venvs.FOREIGN)

    async def run_checks(self, cwd: Path, commands: list[str]) -> list[dict]:
        """Run each verify command of the plan in the worktree, as code the worker does not trust: each one's exit
        code."""
        run = self.run
        results = []
        if commands:
            run.note(f"Running the {len(commands)} verify command(s) of the plan.")
        for command in commands:
            run.check()
            started = run.loop.time()
            code, output = await self.run_untrusted(command, cwd)
            duration_ms = int((run.loop.time() - started) * 1000)
            results.append({"command": command, "exit_code": code, "duration_ms": duration_ms})
            run.event("system", verify_event(command, code, duration_ms, output))
        return results

    async def on_base(self, cwd: Path, results: list[dict], commands: list[str], *, hidden: bool = False) -> None:
        """For a merge check, run each of ``commands`` whose result in ``results`` (the same order) failed again on
        origin's base branch alone, and add its exit code there to that result (``base_exit_code``). A verify the base
        fails too runs a third time on the pull request's head alone (``head_exit_code``): failing there as well, the
        pull request changes nothing it reads, as a verify that reads another repo, GitHub or the hub with a login the
        Judge does not get (``merge_infra.unchanged``). A hidden check is named by its number alone, as in
        ``run_hidden``, and does not run on the head."""
        if not self.merge_result or self.base_tip is None:
            return
        for result, command in zip(results, commands, strict=False):
            if result.get("exit_code") == 0:
                continue
            self.run.check()
            code, _ = await self.run_untrusted(command, cwd, at=self.base_tip)
            result["base_exit_code"] = code
            name = f"hidden check {result.get('index')}" if hidden else f"verify `{command}`"
            then = "the base fails it too, not the change" if code != 0 else "it passes there, so the change fails it"
            self.run.note(f"The failed {name} exited {code} on origin's {self.base_branch} alone: {then}.")
            if hidden or code == 0 or self.head is None:
                continue
            self.run.check()
            code, _ = await self.run_untrusted(command, cwd, at=self.head)
            result["head_exit_code"] = code
            then = (
                "it fails with the pull request and without it alike, so the pull request changes nothing it reads"
                if code != 0
                else "it passes there, so merging the base breaks it"
            )
            self.run.note(f"The failed {name} exited {code} on the pull request's head alone: {then}.")

    async def run_hidden(self, cwd: Path, checks: list[str]) -> list[dict]:
        """Run each hidden check of the project in the worktree, first, as code the worker does not trust: each one's
        place and exit code alone. Neither the command nor its output reaches an event, a log line, a file or an
        argument of a process."""
        run = self.run
        results = []
        for index, command in enumerate(checks, start=1):
            run.check()
            started = run.loop.time()
            code, _ = await self.run_untrusted(command, cwd)
            duration_ms = int((run.loop.time() - started) * 1000)
            results.append({"index": index, "exit_code": code, "duration_ms": duration_ms})
            run.note(f"hidden check {index} of {len(checks)} exited {code} after {duration_ms} ms")
        return results

    def read_verdict(self) -> tuple[str | None, str | None]:
        """The verdict that ends the Judge agent's last message, from its own output (``judge.verdict_from_message``);
        a file in the run's directory, which the code under test can write, counts for nothing."""
        outcome = self.run.outcome
        message = outcome.summary if outcome is not None else None
        verdict, reasons = judge.verdict_from_message(message)
        if verdict is None:
            self.run.note(f"{reasons}: no verdict, which fails the change.")
            return None, None
        if self.merge:
            self.dimensions = merge_gate.dimensions_from_message(message)
            self.findings, self.prior = merge_gate.findings_from_message(message)
        return verdict, reasons or None

    def prompt(self) -> str:
        """The hub's prompt, with the worktree's folder when it is not named as its repo."""
        prompt = self.run.spec.get("prompt") or ""
        moved = self.directory.moved()
        if moved:
            prompt += "\nWorktree folders that are not named as their repo:\n" + "\n".join(moved) + "\n"
        return prompt

    # What the parts every kind shares ask of it

    def watched(self) -> list[tuple[str, Path, str]]:
        """The worktree against the commit ``restore`` put it at last: the head, or for a merge check its merge with
        the base, whose changes of the base are none of the run's (run #1724 was stopped on a protected file main had
        changed); none while ``restore`` moves it."""
        if self.moving:
            return []
        return [(repo, path, self.at or base) for repo, path, base in self.directory.watched()]
