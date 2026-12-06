"""The daemon's periodic doctor report to the hub (docs/workers.md, Keys a run leaves)."""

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

LOOK_EVERY_SECONDS = 120.0
GATHER_SECONDS = 10.0


def examine_here(env: Mapping[str, str]) -> doctor.Report:
    return doctor.examine(doctor.Machine.here(env=env))


def payload(report: doctor.Report, secrets: tuple[str | None, ...] = ()) -> dict:
    return {
        "findings": [
            {"code": f.code, "severity": f.severity, "detail": redact(f.detail, secrets)} for f in report.ordered()
        ]
    }


async def send_once(
    hub: WorkerHub, examine: Callable[[], doctor.Report], secrets: tuple[str | None, ...] = ()
) -> dict | None:
    try:
        report = await asyncio.to_thread(examine)
    except Exception:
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
                with contextlib.suppress(asyncio.TimeoutError):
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
    except Exception:
        log.debug("the doctor's look at ~/.ssh failed", exc_info=True)
        return None
