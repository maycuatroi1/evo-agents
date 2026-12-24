"""The run's own deadline on this worker: a run whose agent time passes its timeout by LOCAL_GRACE_S ends here,
whatever the hub says or fails to say.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from evo_agents.worker import verify_jobs
from evo_agents.worker.hubapi import Backoff, Outdated, Refused, Unreachable
from evo_agents.worker.runner.common import HARD_STOP_TRIES, asked_to_wait, log, pause_or_defer
from evo_agents.worker.runner.sender import Sender, transient
from evo_agents.worker.runner.transitions import end_fields, report_body, stop_ending

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from evo_agents.worker.runner.context import Run
    from evo_agents.worker.runner.host import RunHost
    from evo_agents.worker.spool import Spool

LOCAL_GRACE_S = 600.0
ENDING_BUDGET_S = 180.0
CHECK_S = 15.0
BODY_STOP_WAIT_S = 20.0
EVENTS_WAIT_S = 30.0
END_WAIT_S = 40.0
STOP_REASONS = ("cancel", "gone")

_later: set[asyncio.Task] = set()


def over_by(run: Run) -> float:
    clock = run.waiting_since if run.waiting_since is not None else run.loop.time()
    return clock - run.deadline


async def watch(run: Run) -> None:
    fire_at = LOCAL_GRACE_S - ENDING_BUDGET_S
    while True:
        late = over_by(run)
        if late >= fire_at and not run.ended:
            return
        await asyncio.sleep(min(CHECK_S, max(fire_at - late, 0.05)))


async def bounded(run: Run, work: Callable[[], Awaitable[None]]) -> None:
    body = asyncio.ensure_future(work())
    watcher = asyncio.ensure_future(watch(run))
    try:
        done, _ = await asyncio.wait({body, watcher}, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        watcher.cancel()
        body.cancel()
        await asyncio.wait({body}, timeout=BODY_STOP_WAIT_S)
        raise
    if body in done:
        watcher.cancel()
        body.result()
        return
    await end_late(run, body)


async def end_late(run: Run, body: asyncio.Future) -> None:
    reason = run.stop_reason if run.stop_reason in STOP_REASONS else "timeout"
    late_min = int(over_by(run) // 60)
    log.warning(
        "run past its local deadline: the worker ends it",
        extra={"run_id": run.id, "state": run.state, "over_by_min": late_min, "reason": reason},
    )
    run.stop_reason = reason
    run.stop_event.set()
    body.cancel()
    await asyncio.wait({body}, timeout=BODY_STOP_WAIT_S)
    with contextlib.suppress(OSError):
        await asyncio.to_thread(verify_jobs.stop_all, run.daemon.home.run_dir(run.id) / verify_jobs.JOBS_DIR)
    await run.agent.interrupt()
    if run.ended:
        return
    ending = stop_ending(
        reason,
        timeout_s=run.timeout_s,
        state=run.state,
        worker=run.daemon.config.name,
        watchdog=run.watchdog.reason,
        verify=run.verify,
    )
    if ending is None:
        return
    with contextlib.suppress(Exception):
        run.note(
            f"{ending.note} The worker ended it itself, {late_min} minutes past its timeout, after its work and its "
            "reports did not end in time.",
            **ending.extra,
        )
    adapter = run.agent.adapter
    fields = end_fields(
        {**run.agent.model_fields(), **ending.fields}, adapter.session_id if adapter is not None else None
    )
    body_of_end = report_body(ending.state, fields)
    try:
        run.spool.save_end(body_of_end)
    except OSError:
        log.exception("the report that ends the run could not be kept", extra={"run_id": run.id})
    run.ended = True
    run.end_pending = True
    run.state = ending.state
    run.record["state"] = ending.state
    with contextlib.suppress(OSError):
        run.daemon.home.save_run(run.record)
    log.info("run ended here", extra={"run_id": run.id, "state": ending.state, "error": fields.get("error")})
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(run.sender.drained(), EVENTS_WAIT_S)
    if not run.sender.settled:
        return
    try:
        sent = await asyncio.wait_for(send_end_once(run.daemon, run.spool), END_WAIT_S)
    except (TimeoutError, Unreachable) as exc:
        run.send_deferred = isinstance(exc, Unreachable) and run.daemon.hard_stop.is_set()
        return
    if sent:
        run.end_pending = False


async def send_end_once(daemon: RunHost, spool: Spool) -> bool:
    body = spool.load_end()
    if body is None:
        return True
    hub = daemon.hub
    if hub is None:
        raise Unreachable("no hub")
    try:
        await hub.report(spool.run_id, body)
    except Refused as exc:
        if transient(exc) or isinstance(exc, Outdated) or exc.status in (401, 403):
            if not transient(exc):
                daemon.fatal(exc)
            again = Unreachable(str(exc), exc.status)
            again.retry_after = exc.retry_after
            raise again from None
        log.warning(
            "the hub does not take the report that ends the run; dropping it",
            extra={"run_id": spool.run_id, "status": exc.status, "error": str(exc)},
        )
    else:
        log.info("report that ends the run sent", extra={"run_id": spool.run_id, "state": body.get("state")})
    spool.clear_end()
    return True


async def send_end(daemon: RunHost, spool: Spool) -> bool:
    sender = Sender(daemon, spool)
    sender.close()
    await sender.run()
    if not sender.settled:
        return False
    backoff = Backoff()
    while True:
        try:
            return await send_end_once(daemon, spool)
        except Unreachable as exc:
            asked = asked_to_wait(exc)
            if daemon.hard_stop.is_set() and (backoff.misses >= HARD_STOP_TRIES or asked):
                return False
            delay = backoff.delay_for(exc)
            if backoff.failures <= 3 or backoff.failures % 10 == 0:
                log.warning(
                    "report that ends the run not sent; it waits in the spool",
                    extra={"run_id": spool.run_id, "retry_in_s": round(delay, 1), "error": str(exc)},
                )
            if await pause_or_defer(daemon.hard_stop, delay, asked):
                return False


def deliver_later(daemon: RunHost, spool: Spool) -> asyncio.Task:

    async def deliver() -> None:
        if await send_end(daemon, spool):
            with contextlib.suppress(OSError):
                spool.remove()

    task = asyncio.create_task(deliver())
    _later.add(task)

    def over(done: asyncio.Task) -> None:
        _later.discard(done)
        if not done.cancelled() and done.exception() is not None:
            log.error("sending what a run left failed", extra={"run_id": spool.run_id}, exc_info=done.exception())

    task.add_done_callback(over)
    return task
