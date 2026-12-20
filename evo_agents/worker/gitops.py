"""The git commands of a run, run as subprocesses of the daemon's event loop."""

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
NETWORK_TIMEOUT = 600.0
MAIN_TIP_TIMEOUT = 30.0
CLONE_TIMEOUT = 1800.0
MAX_MESSAGE = 2000
DIFF_BYTES = 8 * 1024 * 1024
DIFF_CHUNK = 64 * 1024
PROTECTED = ("main", "master")
SIDE_BRANCH = "evo-run/{id}"
REJECTED = re.compile(
    r"\((?:non-fast-forward|fetch first)\)|tip of your current branch is behind"
    r"|behind its remote\W+(?:hint:\W*)?counterpart",
    re.IGNORECASE,
)
REMOTE_REJECTED = re.compile(r"^!\t\S+\t\[remote rejected\](?: \((?P<reason>[^\n]*)\))?$", re.MULTILINE)
EXCLUDE_RESULT = f":(exclude){RESULT_DIR}"
# Stop hooks of the owner's Claude Code write these in the session's directory, not the agent.
RUN_COMMIT_EXCLUDES = (
    ".claude/skills/.learned/",
    ".claude/cli-suggestions/_pending/",
    ".agents/skills/.learned/",
    f"{RESULT_DIR}/",
)
EXCLUDE_MARK = "# evo-agents worker: what a run makes beside the work"
PATHS_PER_CALL = 200
RECOVERY_REFS = "refs/evo-recovery/"
WIP_IDENTITY = {"name": "evo-agents worker", "email": "worker@evo-agents.invalid"}
AUTH_FAILURE = re.compile(
    r"Authentication failed|could not read (?:Username|Password)|Invalid username or password"
    r"|HTTP Basic: Access denied|returned error: 40[13]\b",
    re.IGNORECASE,
)
NO_IDENTITY = re.compile(
    r"Please tell me who you are|unable to auto-detect email address|empty ident name|Author identity unknown",
    re.IGNORECASE,
)
_SHORTSTAT = re.compile(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?")


class GitError(InfraGitError):
    pass


class GitAuthError(GitError):
    pass


class GitRemoteUnavailable(GitError):
    def __init__(self, message: str, *, host: str, kind: str) -> None:
        super().__init__(remote_failures.marked(message, host, kind))
        self.host = host
        self.kind = kind


class GitIdentityError(GitError):
    pass


class PushRefused(GitError):
    pass


class PushDeclined(GitError):
    pass


class PushConflict(GitError):
    def __init__(
        self, message: str, *, branch: str, side_branch: str, head: str, onto: str, commits: tuple[str, ...]
    ) -> None:
        super().__init__(message)
        self.branch = branch
        self.side_branch = side_branch
        self.head = head
        self.onto = onto
        self.commits = commits


@dataclass(frozen=True)
class Replay:
    scratch: Path
    side_branch: str
    pushed: Collection[str] = ()
    verify: Callable[[str], Awaitable[str | None]] | None = None


@dataclass(frozen=True)
class Pushed:
    branch: str
    head: str
    default: bool
    changed: bool
    commits: tuple[str, ...] = ()
    onto: str | None = None
    replayed_from: str | None = None
    merged: tuple[str, ...] = ()


def _env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"})
    return env


def tail(text: str, limit: int = MAX_MESSAGE) -> str:
    text = " ".join(text.strip().split())
    return text if len(text) <= limit else "..." + text[-limit:]


class RunGit(Git):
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
    code, out, _ = await RunGit(cwd).arun("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return out.strip() if code == 0 and out.strip() else None


async def has_remote(cwd: Path, name: str = "origin") -> bool:
    code, out, _ = await RunGit(cwd).arun("remote", check=False)
    return code == 0 and name in out.split()


async def fetch(cwd: Path, remote: str = "origin", *, env: Mapping[str, str] | None = None) -> None:
    await RunGit(cwd).arun("fetch", "--prune", "--quiet", remote, timeout=NETWORK_TIMEOUT, env=env)


async def clone(origin: str, path: Path, *, env: Mapping[str, str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.parent / f".{path.name}.clone-{os.getpid()}-{secrets.token_hex(4)}"
    try:
        await RunGit(path.parent).arun("clone", "--quiet", "--", origin, partial.name, timeout=CLONE_TIMEOUT, env=env)
        partial.rename(path)
    finally:
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)


async def remote_urls(cwd: Path, remote: str = "origin") -> list[str]:
    found: list[str] = []
    for key in ("url", "pushurl"):
        _, out, _ = await RunGit(cwd).arun("config", "--get-all", f"remote.{remote}.{key}", check=False)
        found += [line.strip() for line in out.splitlines() if line.strip() and line.strip() not in found]
    return found


async def remote_default_branch(cwd: Path, remote: str = "origin") -> str | None:
    code, out, _ = await RunGit(cwd).arun(
        "symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD", check=False
    )
    name = out.strip()
    return name.removeprefix(f"{remote}/") if code == 0 and name.startswith(f"{remote}/") else None


async def branches_in_worktrees(cwd: Path) -> set[str]:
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
    await RunGit(cwd).arun("worktree", "add", "--no-track", "-B" if reset else "-b", branch, str(path), start)
    await ignore_worker_files(cwd)


async def ignore_worker_files(cwd: Path) -> bool:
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
    await RunGit(cwd).arun("worktree", "add", "--detach", str(path), start, env=env)


def without_hooks(base: Mapping[str, str] | None = None) -> dict[str, str]:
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
    found = {**(env if env is not None else os.environ), "GIT_CEILING_DIRECTORIES": str(Path(cwd).parent)}
    code, out, _ = await RunGit(cwd).arun("rev-parse", "--absolute-git-dir", check=False, env=found)
    return out.strip() if code == 0 and out.strip() else None


async def restore(cwd: Path, head: str, *, expected_git_dir: str, env: Mapping[str, str] | None = None) -> None:
    local = {**(env if env is not None else os.environ), "GIT_CEILING_DIRECTORIES": str(Path(cwd).parent)}
    found = await git_dir(cwd, env=local)
    if found is None or Path(found).resolve() != Path(expected_git_dir).resolve():
        raise GitError(f"{cwd} is no longer the worktree it was made as: its git directory is {found or 'gone'}")
    await RunGit(cwd).arun("checkout", "--quiet", "--force", "--detach", head, env=local)
    await RunGit(cwd).arun("clean", "-ffdxq", env=local)


HEADS = "refs/heads/"


def branch_ref(name: str) -> str:
    return name if name.startswith("refs/") else f"{HEADS}{name}"


async def current_ref(cwd: Path) -> str | None:
    code, out, _ = await RunGit(cwd).arun("symbolic-ref", "--quiet", "HEAD", check=False)
    return out.strip() if code == 0 and out.strip() else None


async def current_branch(cwd: Path) -> str | None:
    ref = await current_ref(cwd)
    return ref[len(HEADS) :] if ref and ref.startswith(HEADS) else ref


@dataclass(frozen=True)
class Committed:
    made: bool
    left_out: tuple[str, ...] = ()


def excluded(path: str) -> bool:
    where = f"/{path}"
    return any(f"/{prefix}" in where for prefix in RUN_COMMIT_EXCLUDES)


def _left_out(cwd: Path, paths: list[str], added: frozenset[str] = frozenset()) -> list[str]:
    from evo_agents.hub.mirror import hub_copy

    return [path for path in paths if excluded(path) or (path in added and worker_made(path)) or hub_copy(cwd / path)]


async def staged_paths(cwd: Path, *, added: bool = False) -> list[str]:
    only = ("--diff-filter=A",) if added else ()
    _, out, _ = await RunGit(cwd).arun("diff", "--cached", "--name-only", "--no-renames", *only, "-z")
    return [path for path in out.split("\0") if path]


async def _result_pathspec(cwd: Path) -> tuple[str, ...]:
    code, _, _ = await RunGit(cwd).arun("check-ignore", "--quiet", "--", RESULT_DIR, check=False)
    return () if code == 0 else (EXCLUDE_RESULT,)


async def identity_env(cwd: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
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
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if cut:
        return cut_diff(out, limit)
    if proc.returncode != 0:
        raise GitError(f"git diff failed ({proc.returncode})")
    return out


async def _read_up_to(proc: asyncio.subprocess.Process, limit: int) -> tuple[bytes, bool]:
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
    note = f"[cut by the worker: the diff is over {limit} bytes]\n".encode()
    if limit < len(note):
        return b""
    keep = data[: limit - len(note)]
    return keep[: keep.rfind(b"\n") + 1] + note


def check_push(
    branch: str, protected: Collection[str], *, kind: str, plan_branch: str | None, named_branch: str | None = None
) -> bool:
    from evo_agents.worker.runner.traits import push_rule  # it names the rules of push_rules, which import this module

    return push_rule(kind).check(kind, branch, protected, plan_branch, named_branch)


def _replays(kind: str) -> bool:
    from evo_agents.worker.runner.traits import push_rule

    return push_rule(kind).replays


async def remote_tip(
    cwd: Path,
    branch: str,
    remote: str = "origin",
    *,
    env: Mapping[str, str] | None = None,
    timeout: float = NETWORK_TIMEOUT,
) -> str | None:
    _, out, _ = await RunGit(cwd).arun("ls-remote", "--heads", remote, f"refs/heads/{branch}", timeout=timeout, env=env)
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.strip() == f"refs/heads/{branch}" and sha.strip():
            return sha.strip()
    return None


async def has_commit(
    cwd: Path, tip: str, commit: str, branch: str, remote: str = "origin", *, env: Mapping[str, str] | None = None
) -> bool:
    if await rev(cwd, tip) is None:
        with contextlib.suppress(GitError):
            await RunGit(cwd).arun(
                "fetch", "--quiet", remote, f"refs/heads/{branch}", timeout=NETWORK_TIMEOUT, env=env, check=False
            )
        if await rev(cwd, tip) is None:
            return False
    return await is_ancestor(cwd, commit, tip)


async def new_commits(cwd: Path, before: str | None, remote: str = "origin", limit: int = MAX_NOTICE_COMMITS) -> list:
    since = [f"^{before}"] if before else ["--not", f"--remotes={remote}"]
    code, out, _ = await RunGit(cwd).arun("rev-list", f"--max-count={limit}", "HEAD", *since, check=False)
    return out.split() if code == 0 else []


async def unpushed(cwd: Path, remote: str = "origin", rev: str = "HEAD") -> bool:
    code, out, _ = await RunGit(cwd).arun("rev-list", "--max-count=1", rev, "--not", f"--remotes={remote}", check=False)
    return code != 0 or bool(out.strip())


def rejected(exc: Exception) -> bool:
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


async def changed_paths(cwd: Path, base: str, *, main: str | None = None) -> list[str]:
    _, committed, _ = await RunGit(cwd).arun("diff", "--name-only", "--no-renames", "-z", base, "HEAD", check=False)
    _, status, _ = await RunGit(cwd).arun("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    found = {path for path in committed.split("\0") if path}
    if main is not None:
        found -= await same_as_main(cwd, base, main)
    for entry in status.split("\0"):
        if len(entry) > 3 and not excluded(entry[3:]):
            found.add(entry[3:])
    return sorted(path for path in found if not path.startswith(f"{RESULT_DIR}/"))


async def same_as_main(cwd: Path, base: str, main: str) -> set[str]:
    merged = await merge_base(cwd, "HEAD", main)
    if merged is None or merged == base or not await is_ancestor(cwd, base, merged):
        return set()
    _, brought, _ = await RunGit(cwd).arun("diff", "--name-only", "--no-renames", "-z", base, merged, check=False)
    _, differ, _ = await RunGit(cwd).arun("diff", "--name-only", "--no-renames", "-z", merged, "HEAD", check=False)
    return {path for path in brought.split("\0") if path} - {path for path in differ.split("\0") if path}


async def main_tip(cwd: Path, origin: str, *, env: Mapping[str, str] | None = None) -> str | None:
    for branch in PROTECTED:
        tip = await remote_tip(cwd, branch, origin, env=env, timeout=MAIN_TIP_TIMEOUT)
        if tip is None:
            continue
        if await rev(cwd, tip) is None:
            await RunGit(cwd).arun(
                "fetch",
                "--quiet",
                "--no-write-fetch-head",
                origin,
                f"refs/heads/{branch}",
                timeout=MAIN_TIP_TIMEOUT,
                env=env,
                check=False,
            )
        return tip if await rev(cwd, tip) is not None else None
    return None


async def uncommitted(cwd: Path) -> bool:
    _, status, _ = await RunGit(cwd).arun("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    paths = (entry[3:] for entry in status.split("\0") if len(entry) > 3)
    return any(not excluded(path) and not path.startswith(f"{RESULT_DIR}/") for path in paths)


async def merge_base(cwd: Path, first: str, second: str) -> str | None:
    code, out, _ = await RunGit(cwd).arun("merge-base", first, second, check=False)
    return out.strip() if code == 0 and out.strip() else None


DIFF_TEXT_LIMIT = 8 * 1024 * 1024


async def diff_text(
    cwd: Path, base: str, head: str, limit: int | None = None, *, env: Mapping[str, str] | None = None
) -> tuple[str, bool]:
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
    await RunGit(cwd).arun("checkout", "--quiet", "--detach")


async def attach(cwd: Path, branch: str) -> None:
    await RunGit(cwd).arun("checkout", "--quiet", branch, "--")


async def remove_worktree(cwd: Path, path: Path) -> None:
    await RunGit(cwd).arun("worktree", "remove", "--force", str(path))


@dataclass(frozen=True)
class Wip:
    head: str | None
    wip: str
    ref: str


async def save_wip(worktree: Path, ref: str, message: str) -> Wip | None:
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
    code, out, _ = await RunGit(cwd).arun(
        "rev-list", "--count", branch, "--not", f"--exclude={branch}", "--branches", "--remotes", "--", check=False
    )
    return int(out.strip()) if code == 0 and out.strip().isdigit() else 0


async def keep_ref(cwd: Path, ref: str, commit: str) -> None:
    await RunGit(cwd).arun("update-ref", ref, commit)


async def drop_ref(cwd: Path, ref: str, *, collect: bool = True) -> None:
    await RunGit(cwd).arun("update-ref", "-d", ref, check=False)
    if collect:
        await RunGit(cwd).arun("reflog", "expire", "--expire-unreachable=now", "--all", check=False)
        await RunGit(cwd).arun("gc", "--prune=now", "--quiet", check=False, timeout=NETWORK_TIMEOUT)


async def delete_branch(cwd: Path, branch: str) -> None:
    await RunGit(cwd).arun("branch", "--quiet", "-D", branch, check=False)
