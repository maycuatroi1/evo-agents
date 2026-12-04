"""The agent's result file, and the verify commands the daemon runs again in a run's worktree.

The agent of a run of one step writes ``.evo-run/result.json``; the daemon runs each of its ``verify_commands`` again
in the worktree, with the run's time left, and records each exit code as a ``system`` event. A command that exits
other than 0 fails the run, and nothing is pushed: the work stays in the worktree. A run of a plan, a review or an
author run reads only the agent's summary from that file. A judge run and a replay run run their commands as code the
worker does not trust (``run_untrusted``, ``evo_agents.worker.untrusted``).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.hub import outputs, proofs
from evo_agents.hub.runs import core as runs
from evo_agents.infra.text import shorten
from evo_agents.worker import untrusted
from evo_agents.worker.credentials import core as credentials
from evo_agents.worker.runner.common import RunFailed, Stopped, log
from evo_agents.worker.runner.transitions import result_commands, summary_of

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

RESULT_MAX_BYTES = 1024 * 1024
OUTPUT_TAIL = 8 * 1024  # bytes of a verify command's output kept in its event


def read_result(run: Run) -> list[str]:
    """The verify commands of the result file the agent wrote in the run's worktree; the run's summary from it.
    RunFailed when the file is missing, too large, not JSON, or lists no valid verify command."""
    path = run.worktree / runs.RESULT_FILE
    if path.is_symlink() or not path.is_file():
        raise RunFailed(f"the agent did not write {runs.RESULT_FILE}", usage=run.outcome.usage)
    if path.stat().st_size > RESULT_MAX_BYTES:
        raise RunFailed(f"{runs.RESULT_FILE} is over {RESULT_MAX_BYTES} bytes")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RunFailed(f"{runs.RESULT_FILE} is not JSON: {exc}") from None
    commands = result_commands(data)
    run.summary = summary_of(data)
    run.proofs = result_proofs(data, run.spec.get("criteria"), run.worktree, run.spec.get("use_case_criteria"))
    return commands


def result_proofs(data, criteria, worktree, linked=None) -> list[dict] | None:
    """The proofs of the result file, one for each criterion the run's step names (``criteria``, ids as its claim
    has them), each test found in the worktree and each output in its .evo-run/outputs/; None when the step names
    none and the file gives none. RunFailed naming the criteria left without one, and those of ``linked``, which
    name a criterion of a use case, proved otherwise than by an output or a URL."""
    wanted = [(key, key) for key in criteria or [] if isinstance(key, str)]
    try:
        given = proofs.from_result(data) or []
    except proofs.ProofProblem as exc:
        raise RunFailed(f"{runs.RESULT_FILE}: {exc}") from None
    if not wanted and not given:
        return None
    why = proofs.problem(wanted, given) or proofs.unproved(linked or [], given)
    if why is None:
        base = Path(worktree) / outputs.OUTPUTS_DIR if worktree is not None else None
        found = (proofs.missing_test(item, worktree) or proofs.missing_output(item, base) for item in given)
        why = next(filter(None, found), None)
    if why is not None:
        how = f'give "{proofs.RESULT_KEY}" in {runs.RESULT_FILE} as the prompt says'
        raise RunFailed(f"{runs.RESULT_FILE}: {why.replace(proofs.FLAG + ' ', '')}; {how}")
    return proofs.stored(given)


def read_summary(run: Run, directory: Path) -> str | None:
    """The agent's summary from .evo-run/result.json in ``directory``; a run of several repos lists no verify
    commands."""
    path = directory / runs.RESULT_FILE
    if path.is_symlink() or not path.is_file():
        run.note(f"The agent wrote no {runs.RESULT_FILE}: the run ends without its summary.")
        return None
    try:
        if path.stat().st_size > RESULT_MAX_BYTES:
            raise ValueError(f"it is over {RESULT_MAX_BYTES} bytes")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        run.note(f"{runs.RESULT_FILE} was not read ({exc}): the run ends without its summary.")
        return None
    return summary_of(data)


def verify_event(command: str, code: int, duration_ms: int, output: str) -> dict:
    """The ``system`` event of a verify command that ran."""
    return {
        "text": f"verify: `{shorten(command, 200)}` exited {code} after {duration_ms} ms",
        "command": command,
        "exit_code": code,
        "duration_ms": duration_ms,
        "output": output,
    }


async def run_verify(run: Run, commands: list[str]) -> list[dict]:
    """Run each of ``commands`` again in the run's worktree: each one's exit code and time."""
    results = []
    run.note(f"Running the {len(commands)} verify command(s) of {runs.RESULT_FILE} again.")
    for command in commands:
        run.check()
        started = run.loop.time()
        code, output = await shell(run, command, run.deadline - started)
        duration_ms = int((run.loop.time() - started) * 1000)
        results.append({"command": command, "exit_code": code, "duration_ms": duration_ms})
        run.event("system", verify_event(command, code, duration_ms, output))
    return results


async def shell(
    run: Run, command: str, seconds: float, cwd: Path | None = None, env: dict[str, str] | None = None
) -> tuple[int, str]:
    """(exit code, the end of its output) of ``command`` in the run's worktree (or ``cwd``), in the agent's
    environment (or ``env``); Stopped when the run is asked to stop or runs out of time first. Either way every
    process it left (its session, and what carries its marker: a server started in the background) is killed."""
    marker = untrusted.new_marker()
    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=str(cwd or run.worktree),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env={**(env if env is not None else run.agent.env()), untrusted.MARKER_VARIABLE: marker},
        start_new_session=True,
    )
    tail = bytearray()
    reader = asyncio.create_task(read_tail(proc, tail))
    waiter = asyncio.create_task(untrusted.exited(proc))
    stopper = asyncio.create_task(run.stop_event.wait())
    try:
        done, _ = await asyncio.wait({waiter, stopper}, timeout=max(0.0, seconds), return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopper.cancel()
    killed = await untrusted.kill_leftovers(proc.pid, marker)
    if waiter not in done:
        await waiter
        reader.cancel()
        if run.stop_reason is None:
            run.stop_reason = "timeout"
        raise Stopped(run.stop_reason)
    if killed:
        log.info("processes a verify command left were killed", extra={"run_id": run.id, "killed": killed})
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(reader, 5)
    return proc.returncode, tail.decode(errors="replace")


async def read_tail(proc, tail: bytearray, keep: int = OUTPUT_TAIL) -> None:
    """Read the output of ``proc`` into ``tail``, keeping its last ``keep`` bytes."""
    while chunk := await proc.stdout.read(65536):
        tail.extend(chunk)
        del tail[:-keep]


async def run_untrusted(
    run: Run,
    command: str,
    cwd: Path,
    *,
    extra_env: dict[str, str] | None = None,
    without: Collection[str] = (),
    keep: int = OUTPUT_TAIL,
) -> tuple[int, str]:
    """(exit code, the end of its output) of ``command``, code the worker does not trust (``untrusted``): in ``cwd``,
    on the standard input of ``/bin/sh -s``, in a session of its own, with an environment that leads to no credential
    (plus ``extra_env``, which names none, and less the names of ``without``), and every process it left killed once it
    ends; Stopped when the run is asked to stop or runs out of time first. The output kept is its last ``keep`` bytes."""
    marker = untrusted.new_marker()
    scrubbed = untrusted.scrubbed_env(run.daemon.env, credentials.held_values())
    env = {key: value for key, value in {**scrubbed, **(extra_env or {})}.items() if key not in without}
    proc = await untrusted.start(command, cwd=cwd, env=env, marker=marker)
    tail = bytearray()
    reader = asyncio.create_task(read_tail(proc, tail, keep))
    waiter = asyncio.create_task(untrusted.exited(proc))
    stopper = asyncio.create_task(run.stop_event.wait())
    try:
        done, _ = await asyncio.wait(
            {waiter, stopper},
            timeout=max(0.0, run.deadline - run.loop.time()),
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        stopper.cancel()
        killed = await untrusted.kill_leftovers(proc.pid, marker)
        if not waiter.done():
            await waiter
    if killed:
        log.info("processes an untrusted command left were killed", extra={"run_id": run.id, "killed": killed})
    if waiter not in done:
        reader.cancel()
        if run.stop_reason is None:
            run.stop_reason = "timeout"
        raise Stopped(run.stop_reason)
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(reader, 5)
    reader.cancel()
    return proc.returncode, tail.decode(errors="replace")
