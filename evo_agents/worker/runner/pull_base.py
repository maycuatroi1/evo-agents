"""The base of the pull request of a run's branch: the branch of origin the branch was made from."""

from __future__ import annotations

import re
from pathlib import Path

from evo_agents.worker import gitops

HUB_BRANCHES = ("chat/", "task/", "evo-run/")
REFLOG_ENTRIES = 200
FALLBACK_BRANCHES = 300
_ORIGIN_REF = re.compile(r"\borigin/([A-Za-z0-9._/-]+)")


def _candidate(name: str, own: str) -> bool:
    return bool(name) and name not in ("HEAD", own) and not name.startswith(HUB_BRANCHES)


async def counts(worktree: Path, own: str) -> dict[str, tuple[int, int]]:
    form = "--format=%(refname:lstrip=3)%00%(ahead-behind:HEAD)"
    code, out, _ = await gitops.RunGit(worktree).arun("for-each-ref", form, "refs/remotes/origin/", check=False)
    found: dict[str, tuple[int, int]] = {}
    if code == 0:
        for line in out.splitlines():
            name, _, numbers = line.partition("\0")
            parts = numbers.split()
            if _candidate(name, own) and len(parts) == 2 and all(part.isdigit() for part in parts):
                found[name] = (int(parts[1]), int(parts[0]))  # ahead-behind of the ref: (it has, HEAD has)
        return found
    code, out, _ = await gitops.RunGit(worktree).arun(
        "for-each-ref", "--format=%(refname:lstrip=3)", "refs/remotes/origin/"
    )
    names = [name for name in out.splitlines() if _candidate(name, own)][:FALLBACK_BRANCHES]
    for name in names:
        code, out, _ = await gitops.RunGit(worktree).arun(
            "rev-list", "--left-right", "--count", f"refs/remotes/origin/{name}...HEAD", check=False
        )
        parts = out.split()
        if code == 0 and len(parts) == 2 and all(part.isdigit() for part in parts):
            found[name] = (int(parts[1]), int(parts[0]))
    return found


async def reflog_names(worktree: Path, local_branch: str) -> list[str]:
    names: list[str] = []
    for ref in ("HEAD", f"refs/heads/{local_branch}"):
        code, out, _ = await gitops.RunGit(worktree).arun(
            "reflog", "show", "--format=%gs", f"-n{REFLOG_ENTRIES}", ref, "--", check=False
        )
        if code != 0:
            continue
        for line in out.splitlines():
            names += [match.rstrip("/.") for match in _ORIGIN_REF.findall(line)]
    return list(dict.fromkeys(name for name in names if name))


async def pick(
    worktree: Path,
    *,
    own: str,
    local_branch: str,
    defaults: tuple[str | None, ...] = (),
    named: str | None = None,
) -> str | None:
    if named:
        return named
    found = await counts(worktree, own)
    if not found:
        return None
    preferred = [*await reflog_names(worktree, local_branch), *(name for name in defaults if name)]
    rank: dict[str, int] = {}
    for index, name in enumerate(preferred):
        rank.setdefault(name, index)
    last = len(preferred)
    return min(found, key=lambda name: (found[name][0], rank.get(name, last), found[name][1], name))
