"""The daemon's doctor report (feature ``runs.DOCTOR_REPORT``; plan credential-sharing, criterion a6).

When it starts and every ``runs.DOCTOR_EVERY_SECONDS`` (24 hours) the daemon runs the checks of ``evo-agents worker
doctor`` (``doctor.examine``, the same as ``worker doctor --json``) on its machine, in a thread, and sends the findings
to ``POST /v1/worker/doctor``: for each, the code, the severity and the detail the doctor prints, the detail redacted
(``evo_agents.hub.redact``, the worker's token among the values) so a credential never leaves the machine. Neither the
subject, the fix, the admins nor the PATH goes. The hub keeps the newest report; a worker narrowed to units of the org
chart takes their members' runs only while it has no high finding (``evo_agents.hub.server.workers.service.doctor``).

The daemon also sends one when a run of its own is over (``Daemon.doctor_due``, the runs that end within GATHER_SECONDS
of the first making one report), when the hub's heartbeat answer says ``doctor_now``, and when the private keys of
``~/.ssh`` are no longer those of its last report, which it looks at every LOOK_EVERY_SECONDS: a key the run of
another worker of the user left there, or that worker moved out (``run_keys``), shows in the hub within minutes
rather than a day (docs/workers.md, "Keys a run leaves").

A hub of an older release answers 404: the daemon logs it once at info and tries again at the next turn. Any other
failure is a warning, and the loop goes on.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Mapping

from evo_agents.hub.redact import redact
from evo_agents.hub.runs import core as runs
from evo_agents.worker.doctor import core as doctor
from evo_agents.worker.hubapi import HubProblem, Refused, WorkerHub
from evo_agents.worker.runner import keys as run_keys
from evo_agents.worker.runner.common import first_of

log = logging.getLogger(__name__)

LOOK_EVERY_SECONDS = 120.0  # between two looks at ~/.ssh, so a key another worker's run left or moved is seen soon
GATHER_SECONDS = 10.0  # runs that end within this of the first make one report


def examine_here(env: Mapping[str, str]) -> doctor.Report:
    """The doctor's report of this machine, as the daemon's environment ``env`` sees it."""
    return doctor.examine(doctor.Machine.here(env=env))


def payload(report: doctor.Report, secrets: tuple[str | None, ...] = ()) -> dict:
    """What the hub gets of ``report``: code, severity and redacted detail of each finding, in the doctor's order."""
    return {
        "findings": [
            {"code": f.code, "severity": f.severity, "detail": redact(f.detail, secrets)} for f in report.ordered()
        ]
    }


async def send_once(
    hub: WorkerHub, examine: Callable[[], doctor.Report], secrets: tuple[str | None, ...] = ()
) -> dict | None:
    """Examine the machine and send the report; the hub's answer, or None when it could not be sent."""
    try:
        report = await asyncio.to_thread(examine)
    except Exception:  # a bug of a check must not end the daemon's loop
        log.exception("the doctor could not examine the machine")
        return None
    body = payload(report, secrets)
    counts = report.counts()
    try:
        answer = await hub.doctor(body)
    except Refused as exc:
        level = logging.INFO if exc.status == 404 else logging.WARNING
        log.log(level, "the hub took no doctor report", extra={"status": exc.status, "error": str(exc)})
        return None
    except HubProblem as exc:
        log.warning("doctor report not sent", extra={"status": exc.status, "error": str(exc)})
        return None
    log.info("doctor report sent", extra={"high": counts[doctor.HIGH], "medium": counts[doctor.MEDIUM]})
    return answer


def ssh_keys_here(env: Mapping[str, str]) -> frozenset[tuple[str, int]]:
    """The private keys of ``~/.ssh`` as the daemon's environment ``env`` sees it, each path with its inode: what
    ``report_loop`` watches between two reports, as a run of any worker of the user may add or move one."""
    root = run_keys.ssh_dir(env)
    found = set()
    for path in doctor._private_keys(root) if root.is_dir() else ():
        with contextlib.suppress(OSError):
            found.add((str(path), path.stat().st_ino))
    return frozenset(found)


async def report_loop(
    hub: WorkerHub,
    stopping: asyncio.Event,
    examine: Callable[[], doctor.Report],
    *,
    secrets: tuple[str | None, ...] = (),
    every: float = runs.DOCTOR_EVERY_SECONDS,
    due: asyncio.Event | None = None,
    watch: Callable[[], object] | None = None,
    look_every: float = LOOK_EVERY_SECONDS,
    gather: float = GATHER_SECONDS,
) -> None:
    """Send a report now, then every ``every`` seconds, until ``stopping`` is set; and sooner, when ``due`` is set
    (a run ended, or the hub asked in a heartbeat answer), the times it is set within ``gather`` seconds of the first
    making one report, or when what ``watch`` returns (``ssh_keys_here``, read in a thread every ``look_every``
    seconds) is no longer what it returned at the last report."""
    loop = asyncio.get_running_loop()
    while not stopping.is_set():
        if due is not None:
            due.clear()
        await send_once(hub, examine, secrets)
        seen = await _look(watch)
        next_at = loop.time() + every
        while not stopping.is_set():
            events = [stopping] if due is None else [stopping, due]
            wait = min(next_at - loop.time(), look_every if watch is not None else every)
            await first_of(events, wait)
            if stopping.is_set():
                return
            if due is not None and due.is_set():
                with contextlib.suppress(asyncio.TimeoutError):  # runs that end close together make one report
                    await asyncio.wait_for(stopping.wait(), gather)
                break
            if loop.time() >= next_at:
                break
            looked = await _look(watch)
            if looked is not None and looked != seen:
                break


async def _look(watch: Callable[[], object] | None) -> object:
    if watch is None:
        return None
    try:
        return await asyncio.to_thread(watch)
    except Exception:  # a look that fails is no change
        log.debug("the doctor's look at ~/.ssh failed", exc_info=True)
        return None
