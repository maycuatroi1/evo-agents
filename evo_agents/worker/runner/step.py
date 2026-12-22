"""A run of one step (kind ``step``), from the claim to its last report."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub.runs import core as runs
from evo_agents.worker import gitops
from evo_agents.worker.checkouts import default_branch_of
from evo_agents.worker.runner import access, origin, push, venv, verify
from evo_agents.worker.runner import traits as run_kinds
from evo_agents.worker.runner.common import RunFailed, commit_cause, push_cause
from evo_agents.worker.runner.conversation import fresh_follow_up, on_branch
from evo_agents.worker.runner.kind import RunKind
from evo_agents.worker.runner.sessions import session_usage
from evo_agents.worker.runner.transitions import final_state, start_refs, verify_failure

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

LOST_PROMPT = (
    "Your turn was cut off: the hub lost run #{lost} of this step when its worker stopped extending the lease, and "
    "the step goes on now as run #{id}, its next attempt, in the same session and the same worktree; EVO_RUN_ID names "
    "the new run, and the commands of `evo-agents worker` use it. What you were doing when it stopped may be half "
    "done: before you go on, check the state of the worktree (`git status`, `git diff`, and the commits not pushed "
    "yet), finish or undo an edit left half-written, and run again a command or a verify that did not complete. Then "
    "finish the step as its prompt says."
)

FOLLOW_UP_PROMPT = (
    "Run #{lost} of this step ended, and its owner sent it a follow-up: the step goes on now as run #{id}, in the same "
    "session and the same worktree; EVO_RUN_ID names the new run, and the commands of `evo-agents worker` use it. Do "
    "what the owner's message below asks, then finish as the step's prompt says: its verify runs again, and the run "
    "reports with `evo-agents worker step` as any run of the step. A step the plan holds as done stays done."
)

PROOFS_PROMPT = (
    "The worker refused the proofs of your result file, so the step is not verified, committed or pushed yet: {error}. "
    'Your work stays in the worktree as it is. Write {file} again with "proofs" as the step\'s prompt asks, one '
    "string for each criterion, and end your turn."
)

REBASE_PROMPT = (
    "The worker could not push your work: {error}. {branch} on origin now holds commits other runs of the plan pushed "
    "while you worked, and its tip {onto} is in your worktree. Rebase your commits onto it (`git rebase {onto}`) and "
    "resolve each conflict keeping what both sides meant. Do not merge generated files by hand (migration journals "
    "and snapshots, lockfiles): take the version of {onto}, then run the project's own generator again, so a "
    "migration you added comes after the ones {branch} has. Commit, and end your turn: the worker runs the step's "
    "verify again and pushes once more."
)


class StepRun(RunKind):
    traits = run_kinds.KINDS["step"]
    chat = False

    def __init__(self, run: Run):
        self.run = run
        run.title = run.spec.get("title") or f"step {run.spec.get('step_key')}"
        self.checkout: Path | None = None
        self.local_branch: str | None = None
        self.base: str | None = None
        self.protected: set[str] = set()
        lost = run.spec.get("lost_attempt") if isinstance(run.spec.get("lost_attempt"), dict) else {}
        self.lost_of = int(lost["run_id"]) if lost.get("run_id") else None
        self.lost_session: str | None = lost.get("session_id") or None
        self.goes_on_lost = False
        follow_up = run.spec.get("follow_up")
        self.follow_up: str | None = follow_up if follow_up in runs.FOLLOW_UPS else None
        old_id, session = run.spec.get("resume_of_run_id"), run.spec.get("session_id")
        self.reopens = self.lost_of is None and self.follow_up == "reopened" and bool(old_id) and bool(session)
        if self.reopens:
            self.lost_of, self.lost_session = int(old_id), session  # pyright: ignore[reportArgumentType]

    async def steps(self) -> None:
        run, spec = self.run, self.run.spec
        run.note(
            f"Run #{run.id} claimed by worker {run.daemon.config.name}: step {spec.get('step_key')} of plan "
            f"{spec.get('plan_id')}, {run.runtime}, {run.mode}, approval {run.approval}, timeout "
            f"{run.timeout_s // 60} min."
        )
        cls = run.agent.runtime_class()
        run.agent.check_interactive(cls)
        if not run.branch:
            raise RunFailed(
                f"the plan names no branch for {run.repo}, and the worker never works on the default branch"
            )
        await access.take_credentials(run, [run.repo])
        run.check()
        checkout = run.daemon.checkout_for(run.project, run.repo)
        if checkout is None:
            raise RunFailed(f"this worker has no checkout of {run.project}/{run.repo}")
        await access.check(run, [run.repo], path=access.run_path(run), pushes=[run.repo], verify=self.claimed_verify())
        run.check()
        if not await self.adopt_lost(cls, checkout):
            await self.prepare(checkout)
        run.check()
        await venv.prepare(run, [(run.repo, run.worktree)])
        run.check()
        session_id = await self.run_agent(cls)
        commands = await self.read_result(cls, session_id)
        await run.reports.report("verifying")
        await self.verify(commands)
        commit_sha, diffstat = await self.push_or_rebase(cls, session_id, commands)
        await run.reports.end(
            final_state(run.approval),
            commit_sha=commit_sha,
            diffstat=diffstat,
            verify=run.verify,
            summary=run.summary,
            proofs=run.proofs,
            usage=run.outcome.usage if run.outcome else None,
        )

    async def verify(self, commands: list[str]) -> None:
        run = self.run
        run.check()
        await venv.refresh(run)
        run.check()
        run.verify = await verify.run_verify(run, commands)
        failure = verify_failure(run.verify, run.worktree)
        if failure is not None:
            error, cause = failure
            raise RunFailed(error, verify=run.verify, usage=run.outcome.usage if run.outcome else None, cause=cause)
        run.check()

    async def push_or_rebase(self, cls, session_id: str | None, commands: list[str]) -> tuple[str, dict]:
        run = self.run
        try:
            return await self.commit_and_push(commands)
        except gitops.PushConflict as exc:
            if not session_id or run.spec.get("environment"):
                raise RunFailed(f"{exc}", verify=run.verify, cause="push_conflict") from None
            conflict = exc
        run.note(
            f"{conflict}. The agent goes on in its session once to rebase its work onto {conflict.onto[:12]}.",
            side_branch=conflict.side_branch,
            onto=conflict.onto,
        )
        prompt = REBASE_PROMPT.format(error=conflict, branch=conflict.branch, onto=conflict.onto)
        first = run.outcome.usage
        run.outcome, _ = await run.agent.turns(cls, prompt, session_id, terminal_first=False)
        run.outcome = replace(run.outcome, usage=session_usage([first, run.outcome.usage]))
        self.check_completed()
        run.check()
        commands = await self.read_result(cls, session_id)
        await self.verify(commands)
        try:
            return await self.commit_and_push(commands, f"{conflict.side_branch}-rebased")
        except gitops.PushConflict as exc:
            raise RunFailed(f"{exc}", verify=run.verify, cause="push_conflict") from None

    def claimed_verify(self) -> list[tuple[str | None, str]]:
        key = self.run.spec.get("step_key")
        key = None if key is None else str(key)
        return [(key, item) for item in self.run.spec.get("verify") or [] if isinstance(item, str) and item.strip()]

    async def prepare(self, checkout: Path) -> None:
        run = self.run
        branch = run.branch
        async with run.daemon.repo_lock(checkout):
            if not await gitops.has_remote(checkout):
                raise RunFailed(f"the checkout at {checkout} has no remote named origin to fetch from and push to")
            await origin.fetch(run, checkout)
            if not await gitops.check_branch_name(checkout, branch):
                raise RunFailed(f"the plan's branch {branch!r} is not a valid branch name")
            remote_head = await gitops.remote_default_branch(checkout)
            self.protected = origin.protected_branches(
                remote_head, default_branch_of(run.daemon.config, run.project, run.repo)
            )
            if branch in self.protected:
                raise RunFailed(
                    f"the plan's branch for {run.repo} is {branch}, a default branch: the worker never pushes it; "
                    "give the repo a branch of its own in the plan"
                )
            start, base = await origin.start_point(checkout, start_refs(branch))
            if start is None:
                raise RunFailed(f"the checkout at {checkout} has no commit to start from")
            path = run.daemon.home.worktree_path(run.project, run.id)
            if path.exists():
                raise RunFailed(f"{path} exists already; remove it and run the step again")
            local_branch, why = await origin.side_or_branch(checkout, branch, base, origin.RUN_BRANCH.format(id=run.id))
            if why is not None:
                run.note(f"{branch} {why}; the run works on {local_branch} and pushes it to {branch}.")
            try:
                await gitops.add_worktree(checkout, path, local_branch, base, reset=True)
            except gitops.GitError as exc:
                raise RunFailed(f"cannot make the worktree {path}: {exc}") from None
        self.checkout, run.worktree, self.local_branch, self.base = checkout, path, local_branch, base
        run.record.update(
            {"checkout": str(checkout), "worktree": str(path), "local_branch": local_branch, "base": base}
        )
        run.daemon.home.save_run(run.record)
        run.note(f"Worktree {path} on {local_branch} at {base[:12]} ({start}).", worktree=str(path))

    async def adopt_lost(self, cls, checkout: Path) -> bool:
        run, old_id = self.run, self.lost_of
        if old_id is None or not self.lost_session:
            return False
        how = "whose follow-up it is" if self.reopens else "which the hub lost"
        found = await self._lost_here(cls, checkout, old_id)
        if isinstance(found, str):
            run.note(
                f"The run does not go on in the session of run #{old_id}, {how}: {found}. The agent starts a new "
                "session in a new worktree."
            )
            self.reopens = False
            return False
        record, path = found
        async with run.daemon.repo_lock(checkout):
            await origin.fetch(run, checkout)
            remote_head = await gitops.remote_default_branch(checkout)
        self.protected = origin.protected_branches(
            remote_head, default_branch_of(run.daemon.config, run.project, run.repo)
        )
        if run.branch in self.protected:
            raise RunFailed(
                f"the plan's branch for {run.repo} is {run.branch}, a default branch: the worker never pushes it"
            )
        self.checkout, run.worktree = checkout, path
        self.local_branch, self.base = record["local_branch"], record["base"]
        self.goes_on_lost = True
        run.record.update(
            {"checkout": str(checkout), "worktree": str(path), "local_branch": self.local_branch, "base": self.base}
        )
        run.daemon.home.save_run(run.record)
        record.update({"resumed_by": run.id, "worktree": None, "local_branch": None, "moved_to": str(path)})
        run.daemon.home.save_run(record)
        run.note(
            f"Goes on from run #{old_id}, {how}, in its session {self.lost_session} and its worktree "
            f"{path} on {self.local_branch}.",
            worktree=str(path),
        )
        return True

    async def _lost_here(self, cls, checkout: Path, old_id: int) -> tuple[dict, Path] | str:
        run = self.run
        if run.spec.get("environment"):
            return "the run's agent runs in a container, which keeps no session"
        if old_id in run.daemon.runs:
            return "it has not ended on this worker yet"
        record = run.daemon.home.load_run(old_id)
        if record is None:
            return "it did not run on this worker"
        if record.get("kind") not in (None, "step") or record.get("runtime") != run.runtime:
            return f"it was not a step run of {run.runtime}"
        if not record.get("finished_at") or record.get("resumed_by"):
            return "it is not over on this worker, or a run went on from it already"
        path = Path(record["worktree"]) if record.get("worktree") else None
        branch, base = record.get("local_branch"), record.get("base")
        if path is None or not path.is_dir() or not isinstance(branch, str) or not isinstance(base, str):
            return "its worktree is not on this worker any more"
        if record.get("checkout") != str(checkout):
            return f"its worktree is not of the checkout {checkout}"
        before, run.worktree = run.worktree, path
        try:
            env = run.agent.env()
        finally:
            run.worktree = before
        if not cls.has_session(env, self.lost_session):
            return f"{run.runtime} has no record of its session {self.lost_session} on this worker"
        refused = await on_branch(path, branch, run.repo)
        return refused if refused is not None else (record, path)

    async def run_agent(self, cls) -> str | None:
        run = self.run
        prompt, session_id = run.spec["prompt"], None
        if self.goes_on_lost:
            messages = await run.inbox.unread()
            said = await run.inbox.take(messages) if messages else ""
            opening = (FOLLOW_UP_PROMPT if self.reopens else LOST_PROMPT).format(id=run.id, lost=self.lost_of)
            prompt, session_id = (
                runs.clip(opening + ("\n\n" + said if said else ""), runs.MAX_PROMPT_BYTES),
                self.lost_session,
            )
        elif self.follow_up is not None:
            prompt = await fresh_follow_up(run, prompt)
        run.outcome, session_id = await run.agent.turns(
            cls, prompt, session_id, terminal_first=run.mode == "interactive"
        )
        self.check_completed()
        return session_id

    def check_completed(self) -> None:
        run = self.run
        if not run.outcome.completed:
            raise RunFailed(
                run.outcome.error or f"{run.runtime} ended before its turn completed",
                usage=run.outcome.usage,
                cap=run.outcome.cap,
                cause=run.outcome.cause,
            )

    async def read_result(self, cls, session_id: str | None) -> list[str]:
        run = self.run
        try:
            return verify.read_result(run)
        except verify.ProofsRefused as exc:
            if not session_id:
                raise
            run.note(f"{exc.error}. The agent goes on in its session once to write the proofs again.")
            prompt = PROOFS_PROMPT.format(error=exc.error, file=runs.RESULT_FILE)
            first = run.outcome.usage
            run.outcome, _ = await run.agent.turns(cls, prompt, session_id, terminal_first=False)
            run.outcome = replace(run.outcome, usage=session_usage([first, run.outcome.usage]))
            self.check_completed()
        run.check()
        return verify.read_result(run)

    def step_replay(self, commands: list[str], side_branch: str) -> gitops.Replay:
        run = self.run

        async def verify_again(head: str) -> str | None:
            run.note(f"{run.branch} moved on at origin: the commits were put on top of it, verify runs at {head[:12]}.")
            results = await verify.run_verify(run, commands)
            bad = [f"`{r['command']}` exited {r['exit_code']}" for r in results if r["exit_code"] != 0]
            return ", ".join(bad) or None

        return gitops.Replay(
            scratch=run.worktree.parent / runs.RESULT_DIR / f"replay-{run.worktree.name}",
            side_branch=side_branch,
            verify=verify_again,
        )

    async def commit_and_push(
        self, commands: list[str] | None = None, side_branch: str | None = None
    ) -> tuple[str, dict]:
        run = self.run
        wt = run.worktree
        commands = commands or []
        try:
            await push.commit(run, wt)
        except gitops.GitError as exc:
            raise RunFailed(
                f"committing what the agent left failed: {exc}", verify=run.verify, cause=commit_cause(exc)
            ) from None
        head_ref = await gitops.current_ref(wt)
        if head_ref is None:
            raise RunFailed(
                "HEAD is detached in the worktree: the worker does not push a detached HEAD", verify=run.verify
            )
        expected_ref = gitops.branch_ref(self.local_branch)
        if head_ref != expected_ref:  # full refs: a tag with the branch's name does not make them differ
            raise RunFailed(
                f"the worktree is on {head_ref}, not {expected_ref}: the agent switched branches, and the "
                "worker does not push it",
                verify=run.verify,
                cause="branch_mismatch",
            )
        commit_sha = await gitops.rev(wt, "HEAD")
        diffstat = await gitops.diffstat(wt, self.base)
        run.check()

        async def pushed_branch() -> gitops.Pushed:
            with run.credentials.ticketed(run.daemon.env) as env:
                return await gitops.push(
                    wt,
                    run.branch,
                    protected=self.protected,
                    kind="step",
                    env=env,
                    replay=self.step_replay(commands, side_branch or gitops.SIDE_BRANCH.format(id=run.id)),
                )

        try:
            pushed = await run.credentials.with_renewal(run.repo, pushed_branch)
        except gitops.PushRefused as exc:
            raise RunFailed(str(exc), verify=run.verify) from None
        except gitops.PushConflict:
            raise
        except gitops.GitError as exc:
            raise RunFailed(
                f"git push to {run.branch} on origin failed: {exc}", verify=run.verify, cause=push_cause(exc)
            ) from None
        if pushed.changed:
            run.note(
                f"Pushed {commit_sha[:12]} to {run.branch} on origin ({diffstat['files']} file(s), "
                f"+{diffstat['insertions']} -{diffstat['deletions']}).",
                commit_sha=commit_sha,
            )
        else:
            run.note(f"{run.branch} on origin has {commit_sha[:12]} already: nothing to push.", commit_sha=commit_sha)
        run.record.update({"commit_sha": commit_sha, "pushed": True})
        return commit_sha, diffstat

    def watched(self) -> list[tuple[str, Path, str]]:
        run = self.run
        if run.worktree is None or self.base is None or not run.repo:
            return []
        return [(run.repo, run.worktree, self.base)]

    async def diff(self) -> bytes:
        if self.run.worktree is None or self.base is None:
            return b""
        with contextlib.suppress(gitops.GitError, OSError, asyncio.TimeoutError):
            return await gitops.diff(self.run.worktree, self.base)
        return b""

    async def release_branch(self) -> None:
        run = self.run
        if run.worktree is None or self.local_branch != run.branch or not run.worktree.exists():
            return
        with contextlib.suppress(gitops.GitError, OSError):
            await gitops.detach(run.worktree)
