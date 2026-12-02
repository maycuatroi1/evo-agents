"""A run of one step (kind ``step``, ``StepRun``), from the claim to its last report.

1. ``leased``: the daemon takes the run's leases (``credentials``), so its git and its agent use them, then checks what
   the run needs before it fetches anything (``access.check``, ``preflight``): the project lists an origin for the
   repo, git reads it and pushes to it with what the run holds, and each program the step's verify calls is on the
   run's PATH; a check that does not pass fails the run before the agent starts, with its cause (the report's
   ``failure_cause``: origin, credentials or missing_tool). It then fetches origin in the checkout of the run's repo
   and makes a worktree under ``~/.evo/worker/worktrees/<project>-<run>``, on the plan's branch for the repo
   (``origin``: from ``origin/<branch>`` when the remote has it, on ``evo-run/<run>`` when that branch is checked out
   elsewhere or has commits here that the start lacks, the push still going to the plan's branch). A plan without a
   branch for the repo, or whose branch is the default branch (the remote's HEAD, the hub's default_branch, main or
   master), fails the run before the agent starts: the daemon never pushes the default branch. A repo that asks for
   a Python environment gets it in the worktree (``venv``), its ``.venv/bin`` first on the agent's PATH.
2. ``running``: the runtime's adapter starts the agent on the run's prompt; its events go to the spool and on to
   the hub. The owner's messages reach the agent through ``send``; a cancel, the run's timeout (counted from the
   agent's start), or the hub no longer holding the run for this worker interrupt it. ``interactive``: after a
   takeover, or from the start in interactive mode, a person drives the agent's session in its runtime's terminal UI
   in tmux (``terminal``), and a handback, or the person leaving the UI, lets a new adapter go on headless in the
   same session (``running`` again).
3. ``verifying``: the agent wrote ``.evo-run/result.json``; the daemon makes the worktree's Python environment
   again when the repo asks for one, then runs each of its ``verify_commands`` again in the worktree (``verify``). A command that exits other than 0 fails the run, and nothing is pushed: the work stays
   in the worktree.
4. The daemon commits what the agent left uncommitted (``push.commit``); refuses to push a detached HEAD or a branch
   the agent switched to, pushes the plan's branch to origin (never forced, never merged), and reports ``done``
   (approval ``auto``) or ``review`` with the commit, the diffstat, the verify results, the agent's summary and usage.
   Every event is sent before that report.
5. After the last report the log (the run's events) and the diff are uploaded as blobs when the hub has a blob store,
   and the worktree leaves the plan's branch, so the owner can check it out elsewhere; it is removed 7 days later.

The next attempt of a step run the hub lost on this worker (``lost_attempt`` of its claim) goes on in the lost attempt's
session and worktree instead of a new worktree, when both are still here as it left them (``StepRun.adopt_lost``): its
agent is told its turn was cut off, and to check the worktree before it finishes the step (LOST_PROMPT).
"""

from __future__ import annotations

import asyncio
import contextlib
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
from evo_agents.worker.runner.transitions import final_state, start_refs, verify_failure

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

# What the agent is told when the attempt before this one was lost and this one goes on in its session and worktree.
LOST_PROMPT = (
    "Your turn was cut off: the hub lost run #{lost} of this step when its worker stopped extending the lease, and "
    "the step goes on now as run #{id}, its next attempt, in the same session and the same worktree; EVO_RUN_ID names "
    "the new run, and the commands of `evo-agents worker` use it. What you were doing when it stopped may be half "
    "done: before you go on, check the state of the worktree (`git status`, `git diff`, and the commits not pushed "
    "yet), finish or undo an edit left half-written, and run again a command or a verify that did not complete. Then "
    "finish the step as its prompt says."
)

# And when the owner sent a message to a run of the step that ended, and its follow-up goes on in that run's session.
FOLLOW_UP_PROMPT = (
    "Run #{lost} of this step ended, and its owner sent it a follow-up: the step goes on now as run #{id}, in the same "
    "session and the same worktree; EVO_RUN_ID names the new run, and the commands of `evo-agents worker` use it. Do "
    "what the owner's message below asks, then finish as the step's prompt says: its verify runs again, and the run "
    "reports with `evo-agents worker step` as any run of the step. A step the plan holds as done stays done."
)


class StepRun(RunKind):
    """A run of one step: one worktree on the plan's branch, the agent in it, its verify commands run again, and the
    branch pushed."""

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
        self.goes_on_lost = False  # adopt_lost took the session and worktree of the lost attempt
        # A follow-up of a finished run of the step (``runs.FOLLOW_UP_KINDS``): a reopened one goes on in that run's
        # session and worktree as the next attempt of a lost one does, a fresh one starts anew with the owner's message.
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
        await access.take_credentials(run, [run.repo])  # cloning the repo first when this worker has no checkout of it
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
        await self.run_agent(cls)
        commands = verify.read_result(run)
        await run.reports.report("verifying")
        run.check()
        await venv.refresh(run)
        run.check()
        run.verify = await verify.run_verify(run, commands)
        failure = verify_failure(run.verify, run.worktree)
        if failure is not None:
            error, cause = failure
            raise RunFailed(error, verify=run.verify, usage=run.outcome.usage if run.outcome else None, cause=cause)
        run.check()
        commit_sha, diffstat = await self.commit_and_push(commands)
        await run.reports.end(
            final_state(run.approval),
            commit_sha=commit_sha,
            diffstat=diffstat,
            verify=run.verify,
            summary=run.summary,
            proofs=run.proofs,
            usage=run.outcome.usage if run.outcome else None,
        )

    def claimed_verify(self) -> list[tuple[str | None, str]]:
        """(step key, command) of the verify of a run of one step as its claim names it (``RunSpec.verify``); none
        from an older hub."""
        key = self.run.spec.get("step_key")
        key = None if key is None else str(key)
        return [(key, item) for item in self.run.spec.get("verify") or [] if isinstance(item, str) and item.strip()]

    async def prepare(self, checkout: Path) -> None:
        """The run's worktree of ``checkout``, the checkout of its repo, on the plan's branch."""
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
        """Go on in the worktree and the session of the attempt before this one, which the hub lost on this worker
        (``lost_of``, ``lost_session``), when they are still here as that attempt left them (``_lost_here``): take
        over its worktree, on its branch again, its record no longer naming it, so the cleanup of that run leaves it
        alone. Otherwise note why not, and the run makes a new worktree and starts a new session. Whether it goes on."""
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
        """The record and worktree of lost attempt ``old_id`` when this run may go on in them and in its session: the
        attempt is over here (``finished_at``, and no longer the daemon's), was a step run of this run's runtime of the
        same checkout on this machine's host, and nothing went on from it yet; its worktree is still here, on its
        branch or detached at that branch's tip (``release_branch``), and checked out on it again here; and the
        runtime ``cls`` finds the record of the session (``Adapter.has_session``) in the environment its agent would
        have there. Else why not."""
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
        before, run.worktree = run.worktree, path  # a Claude Code config dir of the run's own lives in it
        try:
            env = run.agent.env()
        finally:
            run.worktree = before
        if not cls.has_session(env, self.lost_session):
            return f"{run.runtime} has no record of its session {self.lost_session} on this worker"
        refused = await on_branch(path, branch, run.repo)
        return refused if refused is not None else (record, path)

    async def run_agent(self, cls) -> None:
        """Run the agent until its last turn is over (``Agent.turns``), on the run's prompt; one that goes on from a
        lost attempt (``adopt_lost``) on LOST_PROMPT and the owner's messages, in that attempt's session, as a reopened
        follow-up does on FOLLOW_UP_PROMPT; any other follow-up on the prompt and the owner's message."""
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
        elif self.follow_up is not None:  # fresh, or reopened in a session no longer here: a new one, with the message
            prompt = await fresh_follow_up(run, prompt)
        run.outcome, _ = await run.agent.turns(cls, prompt, session_id, terminal_first=run.mode == "interactive")
        if not run.outcome.completed:
            raise RunFailed(
                run.outcome.error or f"{run.runtime} ended before its turn completed",
                usage=run.outcome.usage,
                cap=run.outcome.cap,
                cause=run.outcome.cause,
            )

    def step_replay(self, commands: list[str]) -> gitops.Replay:
        """How the push puts the run's commits on top of a plan branch other step runs moved on: the step's verify
        runs again at the replayed head."""
        run = self.run

        async def verify_again(head: str) -> str | None:
            run.note(f"{run.branch} moved on at origin: the commits were put on top of it, verify runs at {head[:12]}.")
            results = await verify.run_verify(run, commands)
            bad = [f"`{r['command']}` exited {r['exit_code']}" for r in results if r["exit_code"] != 0]
            return ", ".join(bad) or None

        return gitops.Replay(
            scratch=run.worktree.parent / runs.RESULT_DIR / f"replay-{run.worktree.name}",
            side_branch=gitops.SIDE_BRANCH.format(id=run.id),
            verify=verify_again,
        )

    async def commit_and_push(self, commands: list[str] | None = None) -> tuple[str, dict]:
        """Commit what the agent left, and push the worktree's branch to the plan's branch on origin; the commit and
        the diffstat of the run."""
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
                    wt, run.branch, protected=self.protected, kind="step", env=env, replay=self.step_replay(commands)
                )

        try:  # a default branch was refused before the agent started; gitops refuses it again before every push
            pushed = await run.credentials.with_renewal(run.repo, pushed_branch)
        except gitops.PushRefused as exc:
            raise RunFailed(str(exc), verify=run.verify) from None
        except gitops.PushConflict as exc:
            raise RunFailed(f"{exc}", verify=run.verify, cause="push_conflict") from None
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

    # What the parts every kind shares ask of it

    def watched(self) -> list[tuple[str, Path, str]]:
        run = self.run
        if run.worktree is None or self.base is None or not run.repo:
            return []
        return [(run.repo, run.worktree, self.base)]

    async def diff(self) -> bytes:
        """The diff of the run's commits, empty when there is none."""
        if self.run.worktree is None or self.base is None:
            return b""
        with contextlib.suppress(gitops.GitError, OSError, asyncio.TimeoutError):
            return await gitops.diff(self.run.worktree, self.base)
        return b""

    async def release_branch(self) -> None:
        """Leave the plan's branch once the run is over, so it can be checked out elsewhere."""
        run = self.run
        if run.worktree is None or self.local_branch != run.branch or not run.worktree.exists():
            return
        with contextlib.suppress(gitops.GitError, OSError):
            await gitops.detach(run.worktree)
