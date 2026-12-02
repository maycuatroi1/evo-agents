"""The work of a run on one branch of every repo of its project, which a chat run (``chat``) and a task run (``task``)
share: a writable worktree of each repo its worker has a checkout of, in the run's directory, on the run's branch
(``chat/<id>`` or ``task/<id>``), from origin's branch when it was pushed already, else from origin's default branch,
or the worktrees of the chat run before it in its session, adopted as they are and their checkouts fetched;
and at the run's end, what the agent left committed in each and the run's branch pushed of each repo whose commits the
branch lacks on origin, never a default branch and never forced (``gitops.check_push``, by the run's kind), with the
hub told of each push (POST /v1/worker/runs/{id}/<kind>/pulls) and the branch it was made from (``base``,
``pull_base.pick``), which the hub opens the draft pull request into.

An agent may leave a worktree on a branch of its own (``git checkout -b``) or a detached HEAD. The push takes that work
on the run's branch, never under the agent's name for it, so the hub opens its draft pull request as for any push, and a
default branch is never pushed: when HEAD holds every commit of the run's branch (a branch made off it, or off the
default branch its pull request was merged into), the run's branch moves on to HEAD and the worktree goes back on it;
when HEAD holds no commit origin lacks, the worktree goes back to the run's branch as it is. Work the run's branch
cannot take without forcing (HEAD lacks one of its commits) gets the agent one more turn in its session, naming each
such worktree (``send_back``), and fails the run with cause branch_mismatch when it is still apart at the push; its
commits stay in the worktree, for the run that goes on in the session.

A task run may work in one repo on a branch its task names (``named``, from the run's repos), which is no default
branch: that branch from origin when origin has it, else from the default branch, pushed back to it, never forced
(``gitops.check_push`` takes it as ``named_branch``). Its task may also name a base for each repo (``bases``, from the
run's repos, one entry each, so repos of one run may start from different branches): the branch of origin that repo's
worktree starts from instead of the default branch, when origin does not have the run's branch yet; a repo whose
origin lacks its base fails the run.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub.runs import core as runs
from evo_agents.worker import gitops
from evo_agents.worker.checkouts import default_branch_of
from evo_agents.worker.hubapi import HubProblem, Unreachable, hub_retry
from evo_agents.worker.runner import access, origin, parallel, pull_base, push
from evo_agents.worker.runner.common import HARD_STOP_TRIES, RunFailed, commit_cause, push_cause, wait_or

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run
    from evo_agents.worker.runner.conversation import Conversation
    from evo_agents.worker.runner.directory import RunDirectory

NOTHING = {"files": 0, "insertions": 0, "deletions": 0}
# The turn of an agent whose turns left work on a branch the push cannot take (``BranchWork.send_back``)
BRANCH_BACK_PROMPT = (
    "Your turns left work on a branch the worker does not push. At the run's end it commits what you left in each "
    "worktree and pushes the run's branch alone, never forced; a branch of your own that holds every commit of the "
    "run's branch goes onto it by itself, but these do not:\n{where}\nBring that work onto the run's branch now: "
    "check out the run's branch in that worktree, merge or cherry-pick the commits of the branch you left it on, "
    "commit, and leave the worktree on the run's branch. A tool call that came back refused or cancelled without the "
    'reason of a hook (such as "The user doesn\'t want to take this action right now") was not refused by your '
    "owner: run it again, or reach the same end another way."
)


@dataclass(frozen=True)
class Kind:
    """What tells a kind's branch work apart: the run's kind, which ``gitops.check_push`` checks the push by; the
    route the hub hears of a push on; where the hub links it, in the notes; and how a run of the kind runs again."""

    name: str
    route: str
    linked: str
    again: str


CHAT = Kind("chat", "chat/pulls", "in the thread", "mention the agent again")


@dataclass(frozen=True)
class Apart:
    """A worktree on another branch than the run's, as git sees it."""

    head: str | None  # the commit HEAD names
    tip: str | None  # the commit the run's branch names, None when the agent deleted it
    work: bool  # HEAD holds a commit origin lacks (or git cannot tell)
    carries: bool  # HEAD holds every commit of the run's branch, which can move on to it


async def _apart(path: Path, local: str) -> Apart:
    head = await gitops.rev(path, "HEAD")
    tip = await gitops.rev(path, gitops.branch_ref(local))
    carries = head is not None and tip is not None and await gitops.is_ancestor(path, tip, head)
    return Apart(head, tip, await gitops.unpushed(path), carries)


def _mismatch(name: str, workspace: gitops.Workspace, head_branch: str | None) -> str:
    where = gitops.branch_ref(head_branch) if head_branch else "a detached HEAD"
    return (
        f"the worktree of {name} is on {where}, not {gitops.branch_ref(workspace.local_branch)}: the agent switched "
        "branches, and the worker does not push it"
    )


class BranchWork:
    """The worktrees of a run on its ``branch`` in its ``directory``, and their push at its end, for a run of
    ``kind``."""

    def __init__(
        self,
        run: Run,
        directory: RunDirectory,
        branch: str,
        kind: Kind,
        named: dict[str, str] | None = None,
        bases: dict[str, str] | None = None,
    ):
        self.run = run
        self.directory = directory
        self.branch = branch
        self.kind = kind
        self.named = dict(named or {})  # repo -> the branch the run's task names for it, instead of ``branch``
        self.bases = dict(bases or {})  # repo -> the branch of origin its worktree starts from, instead of the default
        self.left_out: list[str] = []  # repos of the run this worker has no checkout of
        self.no_origin: list[str] = []  # repos of the run the project lists no origin for
        # the step of the setup a fetch's note starts: the thread of a chat run shows the repo it opens
        self.setup = "opening" if kind.name == CHAT.name else None

    def held_repos(self, repos: list[dict]) -> list[dict]:
        """The repos of the run this worker has a checkout of and the project lists an origin for; the others are
        best-effort repos the run goes on without (``access.leaves_out``), noted and left out."""
        run = self.run
        held = []
        for entry in repos:
            name = entry.get("repo")
            why = access.leaves_out(run, name) if isinstance(name, str) and name else "checkout"
            if why is None:
                held.append(entry)
            else:
                (self.no_origin if why == "origin" else self.left_out).append(str(name))
        access.left_out_notes(run, self.left_out, self.no_origin)
        return held

    def where(self) -> list[str]:
        """What the prompt adds: where each repo's worktree is when a folder is not named as its repo, and the repos
        the run goes on without (``access.left_out_lines``)."""
        moved = self.directory.moved()
        extra = []
        if moved:
            extra += ["", "Worktree folders that are not named as their repo:", *moved]
        return extra + access.left_out_lines(self.left_out, self.no_origin)

    def adopted(self, names: list[str]) -> list[str]:
        """The repos of ``names`` whose worktree the run goes on in, adopted from the run before it in its session."""
        return [name for name in names if name in self.directory.workspaces]

    async def prepare(self, held: list[dict]) -> None:
        """The run's directory with a writable worktree of each repo of ``held`` on the run's branch: the earlier
        run's, adopted, their checkouts fetched several at a time (``fetch_adopted``), else new ones, made several at
        a time (``RunDirectory.make_each``)."""
        run, directory = self.run, self.directory
        if directory.path is None:
            directory.claim(self.kind.again)
        directory.enter()
        adopted = list(directory.workspaces.values())
        if len(adopted) > 1:
            at_once = min(parallel.GIT_AT_ONCE, len(adopted))
            run.note(f"Fetching origin of the {len(adopted)} repos the run goes on in, {at_once} at a time.")
        await parallel.each(run, adopted, self.fetch_adopted)
        await directory.make_each(
            [entry["repo"] for entry in held],
            lambda name, folder: self.make_worktree(name, run.daemon.checkout_for(run.project, name), folder),
        )
        (directory.path / runs.RESULT_DIR).mkdir(mode=0o700, exist_ok=True)
        directory.save()

    async def fetch_adopted(self, workspace: gitops.Workspace) -> None:
        """Fetch origin in the checkout of a worktree the run goes on in, under the checkout's lock, with the run's
        leases: the check that git reads it, which the preflight left to it; RunFailed with cause credentials or
        checkout when git cannot (``origin.fetch``). The worktree stays as the run before left it."""
        async with self.run.daemon.repo_lock(workspace.checkout):
            await origin.fetch(self.run, workspace.checkout, repo=workspace.repo, setup=self.setup)

    async def make_worktree(self, name: str, checkout: Path, folder: str) -> gitops.Workspace:
        """A worktree of ``name`` at ``<directory>/<folder>`` on the run's branch: from origin's branch when the
        run's branch was pushed already, else from origin's branch the task names as its base, else from origin's
        default branch; on evo-run/<run>/<folder> when the branch is checked out elsewhere or has commits here that the
        start lacks."""
        run, named, start_from = self.run, self.named.get(name), self.bases.get(name)
        branch = named or self.branch
        path = self.directory.path / folder
        async with run.daemon.repo_lock(checkout):
            if not await gitops.has_remote(checkout):
                raise RunFailed(f"the checkout at {checkout} has no remote named origin to fetch from and push to")
            await origin.fetch(run, checkout, repo=name, setup=self.setup)
            remote_head = await gitops.remote_default_branch(checkout)
            hub_default = default_branch_of(run.daemon.config, run.project, name)
            protected = tuple(sorted(origin.protected_branches(remote_head, hub_default)))
            if named is not None and named in protected:
                raise RunFailed(f"{named} is a default branch of {name}: the run never works on it")
            defaults = [f"refs/remotes/origin/{default}" for default in (remote_head, hub_default) if default]
            if start_from is not None:
                if await gitops.rev(checkout, f"refs/remotes/origin/{start_from}") is None:
                    raise RunFailed(f"origin of {name} has no branch {start_from}, which the task names to start from")
                defaults = [f"refs/remotes/origin/{start_from}"]
            refs = (f"refs/remotes/origin/{branch}", *defaults, "refs/remotes/origin/HEAD", "HEAD")
            start, base = await origin.start_point(checkout, refs)
            if base is None:
                raise RunFailed(f"the checkout at {checkout} has no commit to start from")
            if path.exists():
                raise RunFailed(f"{path} exists already; remove it and {self.kind.again}")
            side = origin.RUN_REPO_BRANCH.format(id=run.id, folder=folder)
            local_branch, why = await origin.side_or_branch(checkout, branch, base, side)
            if why is not None:
                run.note(f"{branch} of {name} {why}; the run works on {local_branch} and pushes it to {branch}.")
            try:
                await gitops.add_worktree(checkout, path, local_branch, base, reset=True)
            except gitops.GitError as exc:
                raise RunFailed(f"cannot make the worktree {path}: {exc}") from None
        run.note(
            f"Worktree {path} of {name} on {local_branch} at {base[:12]} ({start}).", worktree=str(path), repo=name
        )
        return gitops.Workspace(
            repo=name,
            branch=branch,
            plan_branch=None,
            checkout=checkout,
            worktree=path,
            local_branch=local_branch,
            base=base,
            protected=protected,
        )

    async def push_repos(self) -> dict:
        """Commit what the agent left in each repo and push the run's branch of each repo it changed; the diffstat of
        the whole run."""
        total = dict(NOTHING)
        for name, workspace in self.directory.workspaces.items():
            stat = await self.push_repo(name, workspace)
            for key in total:
                total[key] += stat[key]
        return total

    async def push_repo(self, name: str, workspace: gitops.Workspace) -> dict:
        """Commit what the agent left in the worktree of ``name`` and push the run's branch when it has commits the
        worktree did not start with; the repo's diffstat. The hub hears of each push that moved the branch."""
        run, path = self.run, workspace.worktree
        if not path.is_dir():
            raise RunFailed(f"the worktree of {name} at {path} is gone")
        try:
            await push.commit(run, path, name)
        except gitops.GitError as exc:
            raise RunFailed(
                f"committing what the agent left in {name} failed: {exc}", cause=commit_cause(exc)
            ) from None
        head_branch = await gitops.current_branch(path)
        if head_branch != workspace.local_branch and not await self.back_on_branch(name, workspace, head_branch):
            return dict(NOTHING)
        if await gitops.rev(path, "HEAD") == workspace.base:
            return dict(NOTHING)  # the agent changed nothing in this repo
        run.check()

        async def pushed_branch() -> gitops.Pushed:
            with run.credentials.ticketed(run.daemon.env) as env:
                return await gitops.push(
                    path,
                    workspace.branch,
                    protected=workspace.protected,
                    kind=self.kind.name,
                    plan_branch=None,
                    env=env,
                    named_branch=self.named.get(name),
                )

        try:
            pushed = await run.credentials.with_renewal(name, pushed_branch)
        except gitops.PushRefused as exc:
            raise RunFailed(f"{name}: {exc}") from None
        except gitops.GitError as exc:
            raise RunFailed(f"git push of {name} to {workspace.branch} failed: {exc}", cause=push_cause(exc)) from None
        if pushed.changed:
            run.note(
                f"Pushed {pushed.head[:12]} of {name} to {workspace.branch} on origin "
                f"({len(pushed.commits)} commit(s)).",
                commit_sha=pushed.head,
                repo=name,
            )
            await self.tell_hub(name, workspace.branch, pushed.head, await self.pull_base(name, workspace))
        return await gitops.diffstat(path, workspace.base)

    # A worktree the agent left on another branch than the run's

    async def back_on_branch(self, name: str, workspace: gitops.Workspace, head_branch: str | None) -> bool:
        """Put the worktree of ``name``, which the agent left on ``head_branch`` (None: a detached HEAD), back on the
        run's branch, so the push takes the agent's work: the run's branch moved on to HEAD when HEAD holds every
        commit of it (a branch the agent made off it, or off one that has it, such as the default branch its pull
        request went into), or as it is when HEAD holds no commit origin lacks. False when neither holds one, and
        nothing is pushed; RunFailed with cause branch_mismatch when both hold work, which no push takes whole
        without forcing (``strays``, ``send_back``)."""
        run, path, local = self.run, workspace.worktree, workspace.local_branch
        where = head_branch or "a detached HEAD"
        apart = await _apart(path, local)
        head, tip = apart.head, apart.tip  # both named when it carries
        if apart.work and apart.carries and head and tip:
            try:
                message = f"run #{run.id}: the agent's commits on {where}"
                await gitops.RunGit(path).arun("update-ref", "-m", message, gitops.branch_ref(local), head, tip)
                await gitops.RunGit(path).arun("checkout", "--quiet", local)
            except gitops.GitError as exc:
                raise RunFailed(f"{_mismatch(name, workspace, head_branch)}: {exc}", cause="branch_mismatch") from None
            run.note(
                f"The agent left {name} on {where}, whose commits hold every commit of {local}: {local} moves on to "
                f"{head[:12]}, and the worker pushes it to {workspace.branch}.",
                repo=name,
            )
            return True
        if apart.work:
            raise RunFailed(
                f"{_mismatch(name, workspace, head_branch)}, since it lacks commits of {local}; the agent's commits "
                f"stay in {path}, for the run that goes on in the session",
                cause="branch_mismatch",
            )
        if apart.tip is None or not await gitops.unpushed(path, rev=gitops.branch_ref(local)):
            run.note(f"{name} is left on {where} with no commit origin lacks.")  # a review of a pull request
            return False
        try:
            await gitops.RunGit(path).arun("checkout", "--quiet", local)
        except gitops.GitError as exc:
            raise RunFailed(f"{_mismatch(name, workspace, head_branch)}: {exc}", cause="branch_mismatch") from None
        run.note(
            f"The agent left {name} on {where}, which holds no commit origin lacks: the worktree goes back to {local}, "
            "whose commits the worker pushes.",
            repo=name,
        )
        return True

    async def strays(self) -> list[str]:
        """A line for each worktree the agent left on another branch than the run's, or on a detached HEAD, with work
        the push cannot take (``back_on_branch``): a commit origin lacks, or a change not committed yet, on a HEAD
        that lacks a commit of the run's branch."""
        lines = []
        for name, workspace in self.directory.workspaces.items():
            path, local = workspace.worktree, workspace.local_branch
            if not path.is_dir():
                continue
            head_branch = await gitops.current_branch(path)
            if head_branch == local:
                continue
            apart = await _apart(path, local)
            if apart.carries or not (apart.work or await gitops.uncommitted(path)):
                continue
            where = head_branch or "a detached HEAD"
            lines.append(f"- {name}: {path} is on {where}, which lacks commits of {local}, the run's branch there")
        return lines

    async def send_back(self, conversation: Conversation, cls: type) -> None:
        """One more turn of the agent in its session when its turns left a worktree with work the push cannot take
        (``strays``), naming each, so it brings that work onto the run's branch (BRANCH_BACK_PROMPT); none for a run
        whose owner asked it to finish. The push at the run's end looks again, and fails the run with cause
        branch_mismatch when the work is still apart."""
        run = self.run
        lines = await self.strays()
        if not lines or run.finish_asked.is_set():
            return
        run.check()
        where = "\n".join(lines)
        run.note(
            "The agent left work the run's branch lacks, which the worker does not push: it gets one more turn in its "
            f"session to bring that work onto the run's branch.\n{where}"
        )
        await conversation.turns(cls, BRANCH_BACK_PROMPT.format(where=where), conversation.session_id, more=True)

    # The hub

    async def pull_base(self, name: str, workspace: gitops.Workspace) -> str | None:
        """The base of the pull request of the run's branch of ``name`` (``pull_base.pick``): the base the run's task
        names, else the branch of origin the branch was made from; None when git cannot say, and the hub picks."""
        run = self.run
        defaults = (
            default_branch_of(run.daemon.config, run.project, name),
            await gitops.remote_default_branch(workspace.checkout),
        )
        try:
            return await pull_base.pick(
                workspace.worktree,
                own=workspace.branch,
                local_branch=workspace.local_branch,
                defaults=defaults,
                named=self.bases.get(name),
            )
        except gitops.GitError as exc:
            run.note(f"The base of the pull request of {name} is the hub's to pick: {exc}", repo=name)
            return None

    async def tell_hub(self, name: str, branch: str, head: str, base: str | None = None) -> None:
        """Tell the hub the run pushed ``branch`` of ``name`` made from ``base``, for its draft pull request, trying a
        few times; what the hub does not take is noted, and the run goes on."""
        run, linked = self.run, self.kind.linked
        body = {"repo": name, "branch": branch, "head": head, **({"base": base} if base else {})}
        try:
            answer = await hub_retry(HARD_STOP_TRIES + 1).acall(
                lambda: run.daemon.hub.in_chats(run.id, self.kind.route, body),  # pyright: ignore[reportOptionalMemberAccess]
                sleep=lambda seconds: wait_or(run.daemon.hard_stop, seconds),
            )
        except Unreachable:
            run.note(f"The hub did not answer: the push of {branch} of {name} was not linked {linked}.")
            return
        except HubProblem as exc:
            run.note(f"The hub did not take the push of {branch} of {name}: {exc}")
            return
        run.note(f"The hub linked {branch} of {name} {linked}: {answer.get('url') or 'no pull request'}.")
