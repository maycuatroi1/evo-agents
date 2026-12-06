"""Refuses a push whose commits hold the value of one of the run's leases."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Collection
from pathlib import Path

MAX_COMMITS = 500
MIN_VALUE_CHARS = 8
MARK = "\x00evo-commit\x00"  # a NUL never starts a line of a diff
MARK_FORMAT = "%x00evo-commit%x00"
LOG_TIMEOUT = 60.0


def leaked(log: str, values: Collection[str]) -> str | None:
    secrets = [value for value in values if len(value) >= MIN_VALUE_CHARS]
    if not secrets:
        return None
    for chunk in log.split(MARK)[1:]:
        sha, _, rest = chunk.partition("\n")
        message, marker, diff = rest.partition("\ndiff --git ")
        added = [line for line in (marker + diff).splitlines() if line.startswith("+") and not line.startswith("+++ ")]
        kept = "\n".join([message, *added])
        if any(secret in kept for secret in secrets):
            return sha.strip()
    return None


async def leaked_commit(cwd: Path, source: str, remote: str, values: Collection[str]) -> str | None:
    if not any(len(value) >= MIN_VALUE_CHARS for value in values):
        return None
    from evo_agents.worker.gitops import RunGit

    args = ["log", "-p", "--no-color", "--no-ext-diff", f"--max-count={MAX_COMMITS}", f"--format={MARK_FORMAT}%H%n%B"]
    code, out, _err = await RunGit(cwd).arun(
        *args, source, "--not", f"--remotes={remote}", timeout=LOG_TIMEOUT, check=False
    )
    return leaked(out, values) if code == 0 else None


async def check(cwd: Path, source: str, remote: str) -> None:
    from evo_agents.worker.credentials import core as credentials
    from evo_agents.worker.gitops import PushRefused

    values = credentials.held_values()
    if values:
        sha = await leaked_commit(cwd, source, remote, values)
    else:
        raw = (os.environ.get("EVO_RUN_ID") or "").strip()
        if not raw.isdigit():
            return
        from evo_agents.worker.home import WorkerHome

        request = {"op": "leaks", "path": str(cwd), "source": source, "remote": remote}
        answer = await asyncio.to_thread(credentials.ask, WorkerHome(), int(raw), request, LOG_TIMEOUT)
        sha = (answer or {}).get("commit")
    if sha:
        raise PushRefused(
            f"commit {str(sha)[:12]} holds the value of one of the run's leases, in its message or its diff: the "
            "worker never pushes it (floor S3). Rewrite the commit without the value, and have the credential rotated "
            "if it left this machine"
        )
