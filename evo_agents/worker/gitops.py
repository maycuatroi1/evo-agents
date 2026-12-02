"""The git commands of a run, run as subprocesses of the daemon's event loop.

Every command runs with ``GIT_TERMINAL_PROMPT=0`` (a push that would ask for a password fails instead of waiting)
and ``LC_ALL=C`` (messages the daemon reads are in English), with a timeout, and fails with ``GitError`` carrying the
end of git's own message. Nothing here forces a push, rewrites a commit the remote has, or merges: the one rewrite is
the replay of a plan run's own commits, which the remote's branch lacks, on top of a default branch the remote moved on
(``Replay``, below).

``git``, ``fetch``, ``remote_tip`` and ``push`` take the environment to run git in (``env``): a run passes its own,
whose ``GIT_CONFIG_*`` entries hand its leased origins to its credential helper (``credentials.git_config``); without
one, git gets the environment of this process. A command the remote refused for want of a credential, or for a
credential it does not take, fails with ``GitAuthError``, so the run can take its leases again and try once more
(``credentials.RunCredentials.with_renewal``).

``push`` refuses a repo's default branch (``PushRefused``), except in a plan run whose plan names that very branch for
the repo: there the push goes ahead, never forced, and the answer says it was a default branch with the commits it
added, for the notice ``push_default_branch`` the caller sends the run's owner (``push_notice``). A run of one step
never pushes a default branch. A Builder of the Curator (kind ``curator``) pushes a branch ``curator/...`` alone, and a
default branch never, whatever its plan names; a chat run its branch ``chat/<run>`` alone; a review run, a judge run and
an author run push nothing. ``push``
sends the push options it is given (``--push-option``), with which a push to GitLab opens a merge request.

A run of one step does the same for the branch its plan's runs share (``push`` with a ``Replay`` and kind ``step``): other
step runs push to it too, so a branch that went on while the run worked gets the run's commits on top of its tip, the
step's verify runs again, and only a real conflict (or a failed verify) ends in ``PushConflict``, with the work kept on
the side branch as above.

On a default branch, a conflict of the replay in Markdown files alone is no real conflict: the lines of both sides are
kept there (``git_replay``), the push goes on, and ``Pushed.merged`` names the files for the run's notes and notice. A
run whose changed files the remote's tip already holds with that very content pushes nothing.

A branch the remote moved past HEAD (it has HEAD in its history) is left alone: there is nothing to push. A default
branch the plan names that the remote moved on while HEAD has commits of its own (``push`` with a ``Replay``, as
``evo-agents worker step`` and the push at the end of a plan run call it) gets those commits on top of the remote's tip:
they are replayed in a worktree of their own, the run's worktree moves to the result, the verify the replay names runs
again there, and the result is pushed as a fast-forward, as many as REPLAY_TRIES times (``git_replay``). Only commits
the remote's branch lacks are replayed: never one it has, and never one the run pushed to it before that the remote no
longer has (someone took it out; putting it back is the owner's call). When the commits do not go on top (a conflict, a
merge commit among them, changes of the worktree in the way) or the verify run again fails, the worktree goes back to
HEAD as it was (unless that verify changed a file the remote's commits brought, which ``reset --keep`` will not
overwrite: the worktree then stays at the replayed commit, and the conflict says so), HEAD is pushed to the replay's
side branch (``evo-run/<run>``, ``SIDE_BRANCH``), the default branch is not touched, and ``push`` raises
``PushConflict``, for the notice ``conflict_notice`` and the run's failure_cause ``push_conflict``. Any other branch the
remote moved on is pushed as before, and the remote refuses it (``rejected``).

A commit of a run (``commit_run``) holds only the run's own work. It leaves out, at any depth, the paths under
RUN_COMMIT_EXCLUDES (what hooks of the owner's runtime write in a session's directory, such as the learned skills of
``.claude/skills/.learned/`` and the CLI suggestions of ``.claude/cli-suggestions/_pending/``, and the worker's own
``.evo-run/``), and every copy of a hub plan as the hub wrote it (``evo_agents.hub.mirror.hub_copy``): an export wrote
it, not the agent, while a copy the agent edited stays in. So is a path of WORKER_MADE that HEAD lacks (a ``.venv``,
or a link to a virtualenv elsewhere), which ``add_worktree`` also puts in the repository's info/exclude. Those paths
are put back in the index as HEAD has them, whoever staged them, and named in the answer.

``changed_paths``, what the watchdog of a run of the Curator compares with the charter's protected paths, leaves out
the same paths while they are not committed: no commit of the run holds them, so a hook that writes there in the
middle of a run (a Stop hook fires at each ``result``, and a run with a command in the background has several) does
not stop it. A commit that holds one, which only the agent's own ``git commit`` makes, still counts.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import shutil
import tempfile
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from evo_agents.hub.runs import remote_failures
from evo_agents.hub.runs.core import (
    MAX_NOTICE_BODY_BYTES,
    MAX_NOTICE_COMMITS,
    RESULT_DIR,
    WORKER_MADE,
    clip,
    worker_made,
)
from evo_agents.infra.git import Git, GitFailed, GitTimeout, GitUnavailable
from evo_agents.infra.git import GitError as InfraGitError
from evo_agents.worker.workspace import Workspace, folder_name, plan_branches  # noqa: F401 (callers import them here)

TIMEOUT = 120.0
NETWORK_TIMEOUT = 600.0  # fetch and push
CLONE_TIMEOUT = 1800.0  # a clone of a repo a run needs and the worker has no checkout of
MAX_MESSAGE = 2000
DIFF_BYTES = 8 * 1024 * 1024  # the most of a run's diff read (``diff``), what the hub's run-diff blob takes
DIFF_CHUNK = 64 * 1024
PROTECTED = ("main", "master")  # never pushed, whatever the remote's default branch is
SIDE_BRANCH = "evo-run/{id}"  # the remote branch a plan run's commits go to when they do not go on top of its default
# What git prints when the remote refused a push that is no fast-forward: the branch moved on.
REJECTED = re.compile(
    r"\((?:non-fast-forward|fetch first)\)|tip of your current branch is behind"
    r"|behind its remote\W+(?:hint:\W*)?counterpart",
    re.IGNORECASE,
)
# The line of `git push --porcelain` for a ref the remote declined by a rule of its own (a pre-receive or update hook,
# a protected branch, a ruleset such as GitHub's push protection of secrets), and its reason in parentheses.
REMOTE_REJECTED = re.compile(r"^!\t\S+\t\[remote rejected\](?: \((?P<reason>[^\n]*)\))?$", re.MULTILINE)
EXCLUDE_RESULT = f":(exclude){RESULT_DIR}"  # the agent's result file stays out of every commit
# Directories no commit of a run holds, at any depth: learned skills and CLI suggestions a Stop hook of the owner's
# Claude Code writes in the session's directory (continuous-learning, under .claude/; a copy of the learned skills
# under .agents/ was found beside them in worktrees of a worker), and the worker's own files beside the agent's work.
RUN_COMMIT_EXCLUDES = (
    ".claude/skills/.learned/",
    ".claude/cli-suggestions/_pending/",
    ".agents/skills/.learned/",
    f"{RESULT_DIR}/",
)
# WORKER_MADE (``hub.runs``): what the worker, or the agent of a run, makes beside the work to run it, at any depth, a
# virtualenv (``venvs``) or a link to one in a cache of the machine (``ln -s ~/.cache/<repo>-venv .venv``). A commit of a
# run leaves out such a path that HEAD lacks, and each worktree's repository ignores it (``ignore_worker_files``), so
# neither the worker's commit nor the agent's own ``git add --all`` takes it; one the repo tracks already stays the repo's.
EXCLUDE_MARK = "# evo-agents worker: what a run makes beside the work"  # the block ignore_worker_files writes
PATHS_PER_CALL = 200  # paths in one `git reset`, well within any argv limit
RECOVERY_REFS = "refs/evo-recovery/"  # the WIP commits of a worktree removed with changes not committed (``save_wip``)
WIP_IDENTITY = {"name": "evo-agents worker", "email": "worker@evo-agents.invalid"}  # when the machine sets none
# What git prints when the remote did not take its credential, or it had none to send (GitHub, GitLab, any http).
AUTH_FAILURE = re.compile(
    r"Authentication failed|could not read (?:Username|Password)|Invalid username or password"
    r"|HTTP Basic: Access denied|returned error: 40[13]\b",
    re.IGNORECASE,
)
# What git prints when it has no identity to write into a commit: no user.name or user.email it can use.
NO_IDENTITY = re.compile(
    r"Please tell me who you are|unable to auto-detect email address|empty ident name|Author identity unknown",
    re.IGNORECASE,
)
_SHORTSTAT = re.compile(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?")


class GitError(InfraGitError):
    pass


class GitAuthError(GitError):
    """The remote refused the command for its credential: none was there, or the remote did not take it."""


class GitRemoteUnavailable(GitError):
    """The remote could not be reached (``remote_failures``: a TLS certificate, DNS, no route, a timeout, a refused
    connection), not refused: cause ``remote_unavailable``, whose line names ``host`` and ``kind``."""

    def __init__(self, message: str, *, host: str, kind: str) -> None:
        super().__init__(remote_failures.marked(message, host, kind))
        self.host = host
        self.kind = kind


class GitIdentityError(GitError):
    """Git made no commit for lack of an identity (no ``user.name`` or ``user.email`` it can use): the machine's
    environment, not the work (cause ``environment``)."""


class PushRefused(GitError):
    """A push the worker never makes: a default branch, in a run of one step or one its plan does not name."""


class PushDeclined(GitError):
    """The remote declined a push by a rule of its own (a hook, a protected branch, a ruleset), not for its credential
    nor because the branch moved on: nothing of the push landed, and the commits are still here."""


class PushConflict(GitError):
    """The remote moved a default branch on, and the run's own commits did not go on top of it, or their verify failed
    there: ``side_branch`` of the remote has them now (``head``, HEAD as it was), and ``branch`` was not touched."""

    def __init__(
        self, message: str, *, branch: str, side_branch: str, head: str, onto: str, commits: tuple[str, ...]
    ) -> None:
        super().__init__(message)
        self.branch = branch  # the default branch the push was for
        self.side_branch = side_branch  # where the commits went instead
        self.head = head  # the commit the side branch has
        self.onto = onto  # the default branch's tip on the remote, which the commits did not go on top of
        self.commits = commits  # the run's commits the default branch lacks, newest first, at most MAX_NOTICE_COMMITS


@dataclass(frozen=True)
class Replay:
    """How ``push`` puts a plan run's own commits on top of a default branch its plan names when the remote moved it on
    (see the module's docstring)."""

    scratch: Path  # where the worktree the commits are replayed in goes, for the replay alone
    side_branch: str  # the remote branch HEAD goes to when the commits do not go on top: SIDE_BRANCH of the run
    pushed: Collection[str] = ()  # commits the run pushed to the branch before; one the remote dropped is not replayed
    # The verify run again in the worktree at the replayed HEAD it is given: why it failed (`x` exited 1), or None.
    verify: Callable[[str], Awaitable[str | None]] | None = None


@dataclass(frozen=True)
class Pushed:
    """What a push did."""

    branch: str  # the remote branch pushed to
    head: str  # HEAD of the worktree, which the branch has now: it points at it, or at a commit after it
    default: bool  # a default branch of the repo, which only a plan run whose plan names it pushes
    changed: bool  # the push moved the branch; False when the branch had ``head`` already, and nothing was sent
    commits: tuple[str, ...] = ()  # the commits it added to the branch, newest first, at most MAX_NOTICE_COMMITS
    onto: str | None = None  # the remote's tip the run's commits were replayed on top of; None without a replay
    replayed_from: str | None = None  # HEAD before the replay, whose commits ``head`` holds again; None without one
    merged: tuple[
        str, ...
    ] = ()  # Markdown files of a default branch whose conflict the replay merged keeping both sides


def _env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"})
    return env


def tail(text: str, limit: int = MAX_MESSAGE) -> str:
    text = " ".join(text.strip().split())
    return text if len(text) <= limit else "..." + text[-limit:]


class RunGit(Git):
    """``git -C cwd`` of a run, in ``env`` (this process's environment when None; a call's own ``env`` replaces it)
    with no prompt, the C locale and no optional locks, within TIMEOUT unless a call says otherwise. ``arun`` returns
    ``(exit code, stdout, stderr)``; GitError on a failure when ``check`` (GitAuthError when the remote refused the
    credential), GitError when git gives no answer in time, the OSError itself when it cannot start."""

    def __init__(self, cwd: Path | None, env: Mapping[str, str] | None = None, *, timeout: float = TIMEOUT):
        super().__init__(cwd, timeout=timeout, env=env, inherit=False)

    def environment(self, env: Mapping[str, str] | None = None) -> dict[str, str]:
        return _env(env if env is not None else self.env)

    def fail(self, error: InfraGitError) -> BaseException:
        if isinstance(error, GitFailed):
            return _failure(error.command, error.returncode, error.stdout, error.stderr)
        if isinstance(error, GitUnavailable):
            return error.cause
        timeout = error.timeout if isinstance(error, GitTimeout) else self.timeout
        return GitError(f"git {error.command} gave no answer within {timeout:g}s")


def _failure(command: str, code: int, stdout: str, stderr: str) -> GitError:
    """The error of ``git COMMAND`` that exited ``code``: GitAuthError when the remote refused its credential,
    GitRemoteUnavailable when its remote could not be reached, GitIdentityError when git had no identity for a
    commit."""
    message = f"git {command} failed ({code}): {tail(stderr or stdout)}"
    unreachable = None if AUTH_FAILURE.search(stderr) else remote_failures.remote_failure(stderr)
    if unreachable is not None:
        return GitRemoteUnavailable(message, host=unreachable[0], kind=unreachable[1])
    if AUTH_FAILURE.search(stderr):
        error: type[GitError] = GitAuthError
    elif NO_IDENTITY.search(stderr or stdout):
        error = GitIdentityError
    else:
        error = GitError
    return error(message)


async def rev(cwd: Path, ref: str) -> str | None:
    """The commit ``ref`` names, or None."""
    code, out, _ = await RunGit(cwd).arun("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return out.strip() if code == 0 and out.strip() else None


async def has_remote(cwd: Path, name: str = "origin") -> bool:
    code, out, _ = await RunGit(cwd).arun("remote", check=False)
    return code == 0 and name in out.split()


async def fetch(cwd: Path, remote: str = "origin", *, env: Mapping[str, str] | None = None) -> None:
    await RunGit(cwd).arun("fetch", "--prune", "--quiet", remote, timeout=NETWORK_TIMEOUT, env=env)


async def clone(origin: str, path: Path, *, env: Mapping[str, str] | None = None) -> None:
    """Clone ``origin`` into ``path``, which must not exist yet; its parent is made. The clone is made beside it first
    and moved into place once whole, so a clone cut off midway never leaves a checkout that looks whole behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.parent / f".{path.name}.clone-{os.getpid()}-{secrets.token_hex(4)}"
    try:
        await RunGit(path.parent).arun("clone", "--quiet", "--", origin, partial.name, timeout=CLONE_TIMEOUT, env=env)
        partial.rename(path)
    finally:
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)


async def remote_urls(cwd: Path, remote: str = "origin") -> list[str]:
    """The URLs of the remote as its configuration writes them (``url``, then ``pushurl``), before any ``insteadOf``
    rewrites them; empty when it has none."""
    found: list[str] = []
    for key in ("url", "pushurl"):
        _, out, _ = await RunGit(cwd).arun("config", "--get-all", f"remote.{remote}.{key}", check=False)
        found += [line.strip() for line in out.splitlines() if line.strip() and line.strip() not in found]
    return found


async def remote_default_branch(cwd: Path, remote: str = "origin") -> str | None:
    """The branch the remote's HEAD points at, as the last clone or ``remote set-head`` saw it."""
    code, out, _ = await RunGit(cwd).arun(
        "symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD", check=False
    )
    name = out.strip()
    return name.removeprefix(f"{remote}/") if code == 0 and name.startswith(f"{remote}/") else None


async def branches_in_worktrees(cwd: Path) -> set[str]:
    """The branches checked out in any worktree of the repository."""
    _, out, _ = await RunGit(cwd).arun("worktree", "list", "--porcelain")
    return {
        line.removeprefix("branch refs/heads/") for line in out.splitlines() if line.startswith("branch refs/heads/")
    }


async def is_ancestor(cwd: Path, older: str, newer: str) -> bool:
    code, _, _ = await RunGit(cwd).arun("merge-base", "--is-ancestor", older, newer, check=False)
    return code == 0


async def check_branch_name(cwd: Path, branch: str) -> bool:
    code, _, _ = await RunGit(cwd).arun("check-ref-format", "--branch", branch, check=False)
    return code == 0 and not branch.startswith("-")


async def add_worktree(cwd: Path, path: Path, branch: str, start: str, *, reset: bool) -> None:
    """A worktree at ``path`` on ``branch`` at ``start``; ``reset`` moves an existing branch there (-B). Its
    repository ignores what a run makes beside the work (``ignore_worker_files``)."""
    await RunGit(cwd).arun("worktree", "add", "--no-track", "-B" if reset else "-b", branch, str(path), start)
    await ignore_worker_files(cwd)


async def ignore_worker_files(cwd: Path) -> bool:
    """Add WORKER_MADE to the info/exclude of the repository of ``cwd`` (the common one, which its worktrees read),
    under EXCLUDE_MARK, once; whether it wrote. A repository whose exclude git cannot name or write is left as it is:
    the commit of a run leaves those paths out anyway (``commit_run``)."""
    code, out, _ = await RunGit(cwd).arun("rev-parse", "--git-common-dir", check=False)
    if code != 0 or not out.strip():
        return False
    exclude = (Path(cwd) / out.strip()).resolve() / "info" / "exclude"
    try:
        text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if EXCLUDE_MARK in text:
            return False
        exclude.parent.mkdir(parents=True, exist_ok=True)
        block = "\n".join([EXCLUDE_MARK, *WORKER_MADE]) + "\n"
        exclude.write_text(text + ("" if not text or text.endswith("\n") else "\n") + block, encoding="utf-8")
    except OSError:
        return False
    return True


async def add_detached_worktree(cwd: Path, path: Path, start: str, *, env: Mapping[str, str] | None = None) -> None:
    """A worktree at ``path`` with HEAD detached at ``start``, on no branch: a review run's, which commits nothing."""
    await RunGit(cwd).arun("worktree", "add", "--detach", str(path), start, env=env)


def without_hooks(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """``base`` (this process's environment when None) with git's configuration that runs no hook and no fsmonitor of
    the repository, whatever its own configuration says: for the git commands of a judge run in the checkout and
    worktree of the change it judges (its diff also takes no textconv or external diff, ``diff_text``)."""
    env = dict(os.environ if base is None else base)
    try:
        start = max(0, int(env.get("GIT_CONFIG_COUNT") or 0))
    except ValueError:
        start = 0
    entries = (("core.hooksPath", os.devnull), ("core.fsmonitor", "false"))
    for offset, (key, value) in enumerate(entries):
        env[f"GIT_CONFIG_KEY_{start + offset}"] = key
        env[f"GIT_CONFIG_VALUE_{start + offset}"] = value
    env["GIT_CONFIG_COUNT"] = str(start + len(entries))
    return env


async def git_dir(cwd: Path, *, env: Mapping[str, str] | None = None) -> str | None:
    """The absolute git directory of the work tree at ``cwd``, found there and never above it; None without one."""
    found = {**(env if env is not None else os.environ), "GIT_CEILING_DIRECTORIES": str(Path(cwd).parent)}
    code, out, _ = await RunGit(cwd).arun("rev-parse", "--absolute-git-dir", check=False, env=found)
    return out.strip() if code == 0 and out.strip() else None


async def restore(cwd: Path, head: str, *, expected_git_dir: str, env: Mapping[str, str] | None = None) -> None:
    """Put the work tree at ``cwd`` back at commit ``head``, detached: every tracked file as ``head`` has it, every
    untracked one removed, those a .gitignore or info/exclude hides included (``clean -x``), so nothing a command
    left reaches the next one or the Judge's agent; what a command installs in the work tree (a virtualenv,
    node_modules) goes too, and each command that needs it installs it again. Between two commands of the code a judge
    run judges, which may have removed the work tree's link to its repository or pointed it elsewhere: GitError then,
    before git touches anything, since its git directory is no longer ``expected_git_dir``."""
    local = {**(env if env is not None else os.environ), "GIT_CEILING_DIRECTORIES": str(Path(cwd).parent)}
    found = await git_dir(cwd, env=local)
    if found is None or Path(found).resolve() != Path(expected_git_dir).resolve():
        raise GitError(f"{cwd} is no longer the worktree it was made as: its git directory is {found or 'gone'}")
    await RunGit(cwd).arun("checkout", "--quiet", "--force", "--detach", head, env=local)
    await RunGit(cwd).arun("clean", "-ffdxq", env=local)


HEADS = "refs/heads/"


def branch_ref(name: str) -> str:
    """The full ref of local branch ``name``: ``refs/heads/<name>``."""
    return name if name.startswith("refs/") else f"{HEADS}{name}"


async def current_ref(cwd: Path) -> str | None:
    """The full ref HEAD names at ``cwd`` (``refs/heads/<branch>``); None when HEAD is detached. ``--short`` would
    print ``heads/<branch>`` in a repo that has a tag of the same name, so nothing compares that."""
    code, out, _ = await RunGit(cwd).arun("symbolic-ref", "--quiet", "HEAD", check=False)
    return out.strip() if code == 0 and out.strip() else None


async def current_branch(cwd: Path) -> str | None:
    """The branch checked out at ``cwd``, by the name it has under ``refs/heads/``; None when HEAD is detached."""
    ref = await current_ref(cwd)
    return ref[len(HEADS) :] if ref and ref.startswith(HEADS) else ref


@dataclass(frozen=True)
class Committed:
    """What ``commit_run`` did."""

    made: bool  # a commit was made
    left_out: tuple[str, ...] = ()  # paths with changes kept out of it, relative to the work tree, sorted


def excluded(path: str) -> bool:
    """Whether ``path`` (relative to the work tree, with /) lies under one of RUN_COMMIT_EXCLUDES, at any depth."""
    where = f"/{path}"
    return any(f"/{prefix}" in where for prefix in RUN_COMMIT_EXCLUDES)


def _left_out(cwd: Path, paths: list[str], added: frozenset[str] = frozenset()) -> list[str]:
    from evo_agents.hub.mirror import hub_copy

    return [path for path in paths if excluded(path) or (path in added and worker_made(path)) or hub_copy(cwd / path)]


async def staged_paths(cwd: Path, *, added: bool = False) -> list[str]:
    """The paths whose index entry differs from HEAD, each side of a rename on its own; with ``added``, only those
    HEAD lacks."""
    only = ("--diff-filter=A",) if added else ()
    _, out, _ = await RunGit(cwd).arun("diff", "--cached", "--name-only", "--no-renames", *only, "-z")
    return [path for path in out.split("\0") if path]


async def _result_pathspec(cwd: Path) -> tuple[str, ...]:
    """The pathspec that keeps the result directory out of ``git add --all``: none when the work tree already ignores
    it, since git exits 1 on a pathspec naming an ignored path, an excluding one too ("paths are ignored")."""
    code, _, _ = await RunGit(cwd).arun("check-ignore", "--quiet", "--", RESULT_DIR, check=False)
    return () if code == 0 else (EXCLUDE_RESULT,)


async def identity_env(cwd: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """``base`` (this process's environment when None) with the identity a commit made in ``cwd`` lacks: for the name
    and the email each, when neither the environment nor git's configuration there (``user.name``, ``user.email``)
    gives one, WIP_IDENTITY's as author and committer, as ``save_wip`` does. A machine with an identity keeps it."""
    env = dict(os.environ if base is None else base)
    for key in ("name", "email"):
        names = (f"GIT_AUTHOR_{key.upper()}", f"GIT_COMMITTER_{key.upper()}")
        if all(env.get(name) for name in names):
            continue
        code, out, _ = await RunGit(cwd).arun("config", "--get", f"user.{key}", check=False, env=env)
        if code == 0 and out.strip():
            continue
        for name in names:
            if not env.get(name):
                env[name] = WIP_IDENTITY[key]
    return env


async def commit_run(cwd: Path, message: str, *, author: str | None = None) -> Committed:
    """Stage every change of the work tree but the result directory, put the paths a run never commits back as HEAD
    has them (see the module's docstring), and commit what is left as ``message``, with ``author`` (``Name <email>``)
    as its author when given; the committer is this machine's git identity either way, WIP_IDENTITY's where the
    machine has none (``identity_env``)."""
    await RunGit(cwd).arun("add", "--all", "--", ".", *await _result_pathspec(cwd))
    staged = await staged_paths(cwd)
    added = frozenset(await staged_paths(cwd, added=True))
    left = sorted(await asyncio.to_thread(_left_out, cwd, staged, added))
    for start in range(0, len(left), PATHS_PER_CALL):
        chunk = left[start : start + PATHS_PER_CALL]
        await RunGit(cwd).arun("reset", "--quiet", "--", *(f":(literal){path}" for path in chunk))
    if len(left) == len(staged):
        return Committed(False, tuple(left))
    env = await identity_env(cwd)
    await RunGit(cwd).arun("commit", "--quiet", *(("--author", author) if author else ()), "-m", message, env=env)
    return Committed(True, tuple(left))


async def commit_all(cwd: Path, message: str) -> bool:
    """``commit_run``; whether it made a commit."""
    return (await commit_run(cwd, message)).made


async def diffstat(cwd: Path, base: str, head: str = "HEAD") -> dict:
    _, out, _ = await RunGit(cwd).arun("diff", "--shortstat", base, head)
    match = _SHORTSTAT.search(out)
    if not match:
        return {"files": 0, "insertions": 0, "deletions": 0}
    files, insertions, deletions = (int(value or 0) for value in match.groups())
    return {"files": files, "insertions": insertions, "deletions": deletions}


async def diff(
    cwd: Path, base: str, head: str = "HEAD", prefix: str | None = None, *, limit: int = DIFF_BYTES
) -> bytes:
    """The binary diff from ``base`` to ``head``; with ``prefix``, its paths are under that directory (a/<prefix>/...),
    so the diffs of a plan run's repos read as one. Read as git writes it, never more than ``limit`` bytes: a longer
    diff stops git and is cut at a line, with a last line that says so (``cut_diff``). Git that gives no answer
    within TIMEOUT seconds is killed (GitError)."""
    where = [f"--src-prefix=a/{prefix}/", f"--dst-prefix=b/{prefix}/"] if prefix else []
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        str(cwd),
        "diff",
        "--binary",
        *where,
        base,
        head,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=_env(),
        start_new_session=True,
    )
    try:
        out, cut = await asyncio.wait_for(_read_up_to(proc, limit), TIMEOUT)
    except TimeoutError:
        raise GitError(f"git diff gave no answer within {TIMEOUT:g}s") from None
    finally:
        if proc.returncode is None:  # cut, timed out or cancelled: git stops here, with what it still has to write
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if cut:
        return cut_diff(out, limit)
    if proc.returncode != 0:
        raise GitError(f"git diff failed ({proc.returncode})")
    return out


async def _read_up_to(proc: asyncio.subprocess.Process, limit: int) -> tuple[bytes, bool]:
    """What ``proc`` writes, until it ends (then it is waited for) or passes ``limit`` bytes; whether it passed."""
    assert proc.stdout is not None
    chunks: list[bytes] = []
    size = 0
    while chunk := await proc.stdout.read(DIFF_CHUNK):
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            return b"".join(chunks)[: limit + 1], True
    await proc.wait()
    return b"".join(chunks), False


def cut_diff(data: bytes, limit: int) -> bytes:
    """``data``, a diff over ``limit`` bytes, cut after its last whole line that leaves room for a line that says so:
    at most ``limit`` bytes."""
    note = f"[cut by the worker: the diff is over {limit} bytes]\n".encode()
    if limit < len(note):
        return b""
    keep = data[: limit - len(note)]
    return keep[: keep.rfind(b"\n") + 1] + note


def check_push(
    branch: str, protected: Collection[str], *, kind: str, plan_branch: str | None, named_branch: str | None = None
) -> bool:
    """Whether a push to ``branch`` goes to a default branch of the repo (one of ``protected``): False when it does
    not; True when it does and the rule of ``kind`` lets it (``push_rules``: a plan run whose plan names exactly that
    branch for the repo, ``plan_branch``); PushRefused otherwise. ``named_branch`` is the branch a task names for the
    repo, which a task run may push; ``kind`` curator is a run of the Curator's (``runner.traits.CURATOR``)."""
    from evo_agents.worker.runner.traits import push_rule  # it names the rules of push_rules, which import this module

    return push_rule(kind).check(kind, branch, protected, plan_branch, named_branch)


def _replays(kind: str) -> bool:
    from evo_agents.worker.runner.traits import push_rule

    return push_rule(kind).replays


async def remote_tip(
    cwd: Path, branch: str, remote: str = "origin", *, env: Mapping[str, str] | None = None
) -> str | None:
    """The commit ``branch`` points at on the remote now, or None when the remote has no such branch."""
    _, out, _ = await RunGit(cwd).arun(
        "ls-remote", "--heads", remote, f"refs/heads/{branch}", timeout=NETWORK_TIMEOUT, env=env
    )
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.strip() == f"refs/heads/{branch}" and sha.strip():
            return sha.strip()
    return None


async def has_commit(
    cwd: Path, tip: str, commit: str, branch: str, remote: str = "origin", *, env: Mapping[str, str] | None = None
) -> bool:
    """Whether ``tip``, which ``branch`` of the remote points at, has ``commit`` in its history: ``tip`` is fetched
    first when this repository lacks it. False when git cannot tell."""
    if await rev(cwd, tip) is None:
        with contextlib.suppress(GitError):  # the push that follows says what went wrong
            await RunGit(cwd).arun(
                "fetch", "--quiet", remote, f"refs/heads/{branch}", timeout=NETWORK_TIMEOUT, env=env, check=False
            )
        if await rev(cwd, tip) is None:
            return False
    return await is_ancestor(cwd, commit, tip)


async def new_commits(cwd: Path, before: str | None, remote: str = "origin", limit: int = MAX_NOTICE_COMMITS) -> list:
    """The commits of HEAD that ``before`` lacks (or that no branch of the remote has, when ``before`` is None),
    newest first, at most ``limit``; empty when git cannot tell."""
    since = [f"^{before}"] if before else ["--not", f"--remotes={remote}"]
    code, out, _ = await RunGit(cwd).arun("rev-list", f"--max-count={limit}", "HEAD", *since, check=False)
    return out.split() if code == 0 else []


async def unpushed(cwd: Path, remote: str = "origin", rev: str = "HEAD") -> bool:
    """Whether ``rev`` has a commit that no branch of the remote has; True when git cannot tell."""
    code, out, _ = await RunGit(cwd).arun("rev-list", "--max-count=1", rev, "--not", f"--remotes={remote}", check=False)
    return code != 0 or bool(out.strip())


def rejected(exc: Exception) -> bool:
    """Whether ``exc`` is a push the remote refused as no fast-forward: its branch moved on."""
    return isinstance(exc, GitError) and bool(REJECTED.search(str(exc)))


async def send(
    cwd: Path,
    source: str,
    branch: str,
    remote: str,
    *,
    env: Mapping[str, str] | None,
    options: Collection[str] = (),
) -> None:
    """``git push`` of ``source`` (HEAD, or a commit) to ``branch`` of the remote, never forced; PushDeclined when the
    remote declined it by a rule of its own, whose reason (``REMOTE_REJECTED``) ends the message; PushRefused when a
    commit it would send holds the value of one of the run's leases (``lease_leaks``, floor S3), or holds a private
    name of the hub's projects and goes to a repo they publish (``guard.check_push``)."""
    from evo_agents.worker import lease_leaks
    from evo_agents.worker.guards import policy as guard

    await lease_leaks.check(cwd, source, remote)
    await asyncio.to_thread(guard.check_push, cwd, source, branch, remote, env)
    sent = [f"--push-option={option}" for option in options]
    code, out, err = await RunGit(cwd).arun(
        "push",
        "--quiet",
        "--porcelain",
        *sent,
        remote,
        f"{source}:refs/heads/{branch}",
        timeout=NETWORK_TIMEOUT,
        env=env,
        check=False,
    )
    if code == 0:
        return
    failed = _failure("push", code, out, err)
    declined = REMOTE_REJECTED.search(out)
    if declined is None or isinstance(failed, GitAuthError):
        raise failed
    raise PushDeclined(f"{failed} ({remote} declined it: {declined['reason'] or 'remote rejected'})")


async def push(
    cwd: Path,
    branch: str,
    remote: str = "origin",
    *,
    protected: Collection[str] = (),
    kind: str = "step",
    plan_branch: str | None = None,
    env: Mapping[str, str] | None = None,
    options: Collection[str] = (),
    replay: Replay | None = None,
    named_branch: str | None = None,
) -> Pushed:
    """Push HEAD to ``branch`` of the remote, with git in ``env``: a fast-forward or nothing, never forced. A default
    branch of the repo (one of ``protected``) only as ``check_push`` allows, PushRefused before anything is sent
    otherwise. A branch that has HEAD already, pointing at it or at a commit after it, is left alone: a worktree the
    remote moved past since the run began has nothing to push. With ``replay``, a default branch the remote moved on
    gets the run's own commits on top of its tip, or PushConflict once they are on the replay's side branch (see the
    module's docstring)."""
    default = check_push(branch, protected, kind=kind, plan_branch=plan_branch, named_branch=named_branch)
    head = await rev(cwd, "HEAD")
    if head is None:
        raise GitError("HEAD names no commit: there is nothing to push")
    if replay is not None and (default or _replays(kind)):
        from evo_agents.worker.git_replay import push_replaying

        return await push_replaying(cwd, branch, remote, head, replay, default, env=env, options=options)
    before = await remote_tip(cwd, branch, remote, env=env)
    if before == head or (before is not None and await has_commit(cwd, before, head, branch, remote, env=env)):
        return Pushed(branch, head, default, False)
    commits = tuple(await new_commits(cwd, before, remote))
    await send(cwd, "HEAD", branch, remote, env=env, options=options)
    return Pushed(branch, head, default, True, commits)


def push_notice(run_id: int, repo: str, pushed: Pushed) -> dict:
    """The body of the notice ``push_default_branch`` for a push to a default branch, as
    POST /v1/worker/runs/{id}/notices takes it."""
    count = len(pushed.commits)
    many = "" if count < MAX_NOTICE_COMMITS else " or more"
    title = f"Run #{run_id} pushed {count}{many} commit(s) to {pushed.branch} of {repo}"
    lines = [
        f"Plan run #{run_id} pushed {repo} to {pushed.branch}, a default branch the plan names for it, never forced.",
        f"{pushed.branch} is now at {pushed.head}.",
    ]
    if pushed.onto:
        lines.append(
            f"The remote had moved {pushed.branch} on to {pushed.onto}: the run's own commits were put on top of it."
        )
    if pushed.merged:
        lines.append(f"Merged keeping the lines of both sides (Markdown conflicts): {', '.join(pushed.merged)}.")
    if pushed.commits:
        lines += ["", "Commits, newest first:", *(f"- {sha}" for sha in pushed.commits)]
    return {
        "kind": "push_default_branch",
        "title": " ".join(title.split())[:200],
        "body": clip("\n".join(lines), MAX_NOTICE_BODY_BYTES),
        "repo": repo,
        "branch": pushed.branch,
        "commits": list(pushed.commits),
    }


def conflict_notice(run_id: int, repo: str, conflict: PushConflict) -> dict:
    """The body of the notice ``run_failed`` a plan run's worker sends when its commits went to the side branch instead
    of a default branch the remote moved on (PushConflict), as POST /v1/worker/runs/{id}/notices takes it."""
    side, branch = conflict.side_branch, conflict.branch
    title = f"Run #{run_id} could not push {branch} of {repo}: its commits are on {side}"
    lines = [
        f"Plan run #{run_id} did not push {repo} to {branch}: {conflict}.",
        "",
        f"The run ends failed (push_conflict). Merge or rebase {side} into {branch} by hand, then go on with the plan.",
    ]
    if conflict.commits:
        lines += [
            "",
            f"Commits on {side} that {branch} lacks, newest first:",
            *(f"- {sha}" for sha in conflict.commits),
        ]
    return {
        "kind": "run_failed",
        "title": " ".join(title.split())[:200],
        "body": clip("\n".join(lines), MAX_NOTICE_BODY_BYTES),
        "repo": repo,
        "branch": side,
        "commits": list(conflict.commits),
    }


async def changed_paths(cwd: Path, base: str) -> list[str]:
    """Every path the work tree at ``cwd`` changed since ``base``: committed, staged, changed and untracked, both
    sides of a rename, the result directory left out, and a path under RUN_COMMIT_EXCLUDES too unless a commit since
    ``base`` holds it (see the module's docstring); sorted."""
    _, committed, _ = await RunGit(cwd).arun("diff", "--name-only", "--no-renames", "-z", base, "HEAD", check=False)
    _, status, _ = await RunGit(cwd).arun("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    found = {path for path in committed.split("\0") if path}
    for entry in status.split("\0"):
        if len(entry) > 3 and not excluded(entry[3:]):
            found.add(entry[3:])
    return sorted(path for path in found if not path.startswith(f"{RESULT_DIR}/"))


async def uncommitted(cwd: Path) -> bool:
    """Whether the work tree at ``cwd`` has a change a run's commit could take: a path staged, changed or untracked,
    those under RUN_COMMIT_EXCLUDES and the result directory aside."""
    _, status, _ = await RunGit(cwd).arun("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    paths = (entry[3:] for entry in status.split("\0") if len(entry) > 3)
    return any(not excluded(path) and not path.startswith(f"{RESULT_DIR}/") for path in paths)


async def merge_base(cwd: Path, first: str, second: str) -> str | None:
    code, out, _ = await RunGit(cwd).arun("merge-base", first, second, check=False)
    return out.strip() if code == 0 and out.strip() else None


DIFF_TEXT_LIMIT = 8 * 1024 * 1024  # the most of a judged diff read; a longer one is not judged in part


async def diff_text(
    cwd: Path, base: str, head: str, limit: int | None = None, *, env: Mapping[str, str] | None = None
) -> tuple[str, bool]:
    """(the text diff from ``base`` to ``head`` as ``git diff`` writes it, binary files named and no textconv of the
    repository applied, at most ``limit`` characters; whether it was longer and so was cut)."""
    limit = DIFF_TEXT_LIMIT if limit is None else limit
    _, out, _ = await RunGit(cwd).arun(
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--find-renames",
        base,
        head,
        timeout=TIMEOUT,
        env=env,
    )
    return out[:limit], len(out) > limit


async def detach(cwd: Path) -> None:
    """Leave the branch the worktree is on, so the owner can check it out elsewhere; the files stay."""
    await RunGit(cwd).arun("checkout", "--quiet", "--detach")


async def attach(cwd: Path, branch: str) -> None:
    """Check ``branch`` out again in a worktree ``detach`` left at its tip; what is not committed stays."""
    await RunGit(cwd).arun("checkout", "--quiet", branch, "--")


async def remove_worktree(cwd: Path, path: Path) -> None:
    await RunGit(cwd).arun("worktree", "remove", "--force", str(path))


@dataclass(frozen=True)
class Wip:
    """What ``save_wip`` kept of a worktree: its HEAD, the WIP commit on top of it and the ref that names it."""

    head: str | None
    wip: str
    ref: str


async def save_wip(worktree: Path, ref: str, message: str) -> Wip | None:
    """Commit what the work tree ``worktree`` has that HEAD lacks (tracked or not, ignored files aside) on top of HEAD,
    through an index of its own so the worktree's stays as it was, and point ``ref`` (under RECOVERY_REFS, shared by
    every worktree of the checkout) at that commit; None when nothing is uncommitted. HEAD and its branch do not move."""
    _, status, _ = await RunGit(worktree).arun("status", "--porcelain", "--untracked-files=all")
    if not status.strip():
        return None
    head = await rev(worktree, "HEAD")
    with tempfile.TemporaryDirectory(prefix="evo-wip-") as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        for role in ("AUTHOR", "COMMITTER"):
            env.setdefault(f"GIT_{role}_NAME", WIP_IDENTITY["name"])
            env.setdefault(f"GIT_{role}_EMAIL", WIP_IDENTITY["email"])
        if head is not None:
            await RunGit(worktree).arun("read-tree", head, env=env)
        await RunGit(worktree).arun("add", "--all", "--", ".", env=env)
        _, tree, _ = await RunGit(worktree).arun("write-tree", env=env)
        parents = ("-p", head) if head is not None else ()
        _, wip, _ = await RunGit(worktree).arun("commit-tree", tree.strip(), *parents, "-m", message, env=env)
    await RunGit(worktree).arun("update-ref", ref, wip.strip())
    return Wip(head, wip.strip(), ref)


async def prune_worktrees(cwd: Path) -> None:
    await RunGit(cwd).arun("worktree", "prune", check=False)


async def unpushed_commits(cwd: Path, branch: str) -> int:
    """How many commits ``branch`` has that no remote-tracking branch and no other local branch holds; 0 when it does
    not exist."""
    code, out, _ = await RunGit(cwd).arun(
        "rev-list", "--count", branch, "--not", f"--exclude={branch}", "--branches", "--remotes", "--", check=False
    )
    return int(out.strip()) if code == 0 and out.strip().isdigit() else 0


async def keep_ref(cwd: Path, ref: str, commit: str) -> None:
    """Point ``ref`` (under RECOVERY_REFS) at ``commit``."""
    await RunGit(cwd).arun("update-ref", ref, commit)


async def drop_ref(cwd: Path, ref: str, *, collect: bool = True) -> None:
    """Delete ``ref``; with ``collect``, also prune what nothing else reaches any more, so the disk gets the space."""
    await RunGit(cwd).arun("update-ref", "-d", ref, check=False)
    if collect:
        await RunGit(cwd).arun("reflog", "expire", "--expire-unreachable=now", "--all", check=False)
        await RunGit(cwd).arun("gc", "--prune=now", "--quiet", check=False, timeout=NETWORK_TIMEOUT)


async def delete_branch(cwd: Path, branch: str) -> None:
    await RunGit(cwd).arun("branch", "--quiet", "-D", branch, check=False)
