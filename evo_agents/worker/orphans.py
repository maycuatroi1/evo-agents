"""The agents a daemon leaves behind when it dies, and how the next daemon stops them."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
from datetime import UTC, datetime

from evo_agents.infra.process import ProcessGroup
from evo_agents.worker.environments import find_engine, remove_containers
from evo_agents.worker.runtimes.common import descendants, kill_group

STOP_GRACE_SECONDS = 10.0
POLL = 0.1
PS_TIMEOUT = 10.0


def process_start(pid: int) -> str | None:
    if pid <= 1:
        return None
    try:
        done = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT,
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = " ".join(done.stdout.split())
    return text if done.returncode == 0 and text else None


def describe(pid: int | None) -> dict:
    pgid = started = None
    if isinstance(pid, int) and pid > 1:
        with contextlib.suppress(OSError):
            pgid = os.getpgid(pid)
        started = process_start(pid)
    else:
        pid = None
    return {
        "pid": pid,
        "pgid": pgid if pgid is not None and pgid > 1 else None,
        "started": started,
        "noted_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def group_alive(pgid: int) -> bool:
    return ProcessGroup(pgid).alive()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _target(agent: dict) -> tuple[int | None, str | None]:
    pid, pgid, started = agent.get("pid"), agent.get("pgid"), agent.get("started")
    if not isinstance(pgid, int) or pgid <= 1 or pgid == os.getpgrp():
        return None, "no process group was noted"
    if isinstance(pid, int) and pid > 1:
        now = process_start(pid)
        if now is not None and isinstance(started, str) and now != started:
            return None, "the pid now belongs to another process"
    if not group_alive(pgid):
        return None, "it had ended already"
    return pgid, None


def _remove_containers(agent: dict) -> str:
    found = agent.get("containers")
    if not isinstance(found, dict) or not isinstance(found.get("run"), int) or not isinstance(found.get("worker"), str):
        return ""
    engine, why = find_engine(os.environ)
    if engine is None:
        return f"; its containers were not looked for: {why}"
    removed = remove_containers(engine, found["worker"], found["run"], os.environ)
    return f"; {removed} container(s) of environment {found.get('environment')} removed" if removed else ""


async def stop(agent: dict, grace: float = STOP_GRACE_SECONDS) -> str:
    stopped = await _stop_group(agent, grace)
    return stopped + await asyncio.to_thread(_remove_containers, agent)


async def _stop_group(agent: dict, grace: float) -> str:
    pgid, why = await asyncio.to_thread(_target, agent)
    if pgid is None:
        return f"nothing to stop: {why}"
    leader = agent.get("pid") if isinstance(agent.get("pid"), int) else pgid
    tools = await asyncio.to_thread(descendants, leader)
    groups = {pgid, *(group for _, group in tools if group > 1)}
    for group in groups:
        kill_group(group, signal.SIGTERM)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + grace
    while loop.time() < deadline:
        if not any(group_alive(group) for group in groups) and not any(_alive(pid) for pid, _ in tools):
            return f"process group {pgid} stopped on SIGTERM"
        await asyncio.sleep(POLL)
    for group in groups:
        kill_group(group, signal.SIGKILL)
    for pid, _ in tools:
        if pid > 1 and pid != os.getpid():
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
    return f"process group {pgid} killed with SIGKILL after {grace:g}s"
