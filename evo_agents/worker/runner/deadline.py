"""The run's own deadline on this worker: a run whose agent time passes its timeout by LOCAL_GRACE_S has ended here,
whatever the hub says or fails to say.

The run's own checks (``Run.check``) stop it once its agent time passes its timeout, and the hub's reaper ends it at its
next pass however its heartbeats go. Neither holds when the worker hangs after the agent's turn on a hub that does not
answer (a report sent again forever, events that never drain, a plan read again and again) and the hub's reaper does
not pass: the run held its slot and its agent for hours. ``bounded`` races the run's work against ``watch``. Once agent
time is past the timeout by LOCAL_GRACE_S less ENDING_BUDGET_S, ``end_late`` stops the work, the agent and the verify
jobs, and ends the run failed with cause ``timeout`` (cancelled when the owner asked for it): the report that ends it
goes to the spool (``Spool.save_end``) at once, is tried once within END_WAIT_S, and is otherwise sent with the
run's events by ``deliver_later`` once the hub answers, or by the next daemon (``Leftovers.send_events``). Every wait
on that path is bounded, so the run has ended here by its timeout plus LOCAL_GRACE_S.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from evo_agents.worker import verify_jobs
from evo_agents.worker.hubapi import Backoff, Outdated, Refused, Unreachable
from evo_agents.worker.runner.common import HARD_STOP_TRIES, log, wait_or
from evo_agents.worker.runner.sender import Sender, transient
from evo_agents.worker.runner.transitions import end_fields, report_body, stop_ending

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from evo_agents.worker.runner.context import Run
    from evo_agents.worker.runner.host import RunHost
    from evo_agents.worker.spool import Spool

LOCAL_GRACE_S = 600.0  # agent time past the timeout by which the run has ended on this worker
ENDING_BUDGET_S = 180.0  # what ending it may take at most: the watch fires this much before LOCAL_GRACE_S
CHECK_S = 15.0  # seconds between two looks at the run's agent time
BODY_STOP_WAIT_S = 20.0  # seconds the run's cancelled work has to unwind
EVENTS_WAIT_S = 30.0  # seconds the run's events have to reach the hub before the report that ends it
END_WAIT_S = 40.0  # seconds the first try of that report has, past the hub call's own 30
STOP_REASONS = ("cancel", "gone")  # a stop asked before the deadline that keeps its own ending

_later: set[asyncio.Task] = set()  # deliver_later tasks, kept until they are over


def over_by(run: Run) -> float:
    """Seconds the run's clock is past its deadline (negative before it): agent time once its agent started, the time
    since the claim before; the wait for its owner's answer does not count."""
    clock = run.waiting_since if run.waiting_since is not None else run.loop.time()
    return clock - run.deadline


async def watch(run: Run) -> None:
    """Return once the run is past its timeout by LOCAL_GRACE_S less ENDING_BUDGET_S."""
    fire_at = LOCAL_GRACE_S - ENDING_BUDGET_S
    while True:
        late = over_by(run)
        if late >= fire_at and not run.ended:
            return
        await asyncio.sleep(min(CHECK_S, max(fire_at - late, 0.05)))


async def bounded(run: Run, work: Callable[[], Awaitable[None]]) -> None:
    """Run ``work()`` (the run's steps and its last report) until it is over, or until ``watch`` says the run is too
    late, then end it here (``end_late``)."""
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
    """End ``run`` here: its work (``body``) and agent stopped, its verify jobs too, and the report that ends it in the
    spool, sent once within END_WAIT_S. A run the hub let go of (``gone``) takes no report."""
    reason = run.stop_reason if run.stop_reason in STOP_REASONS else "timeout"
    late_min = int(over_by(run) // 60)
    log.warning(
        "run past its local deadline: the worker ends it",
        extra={"run_id": run.id, "state": run.state, "over_by_min": late_min, "reason": reason},
    )
    run.stop_reason = reason
    run.stop_event.set()  # the verify commands of the run stop on it (runner.verify)
    body.cancel()
    await asyncio.wait({body}, timeout=BODY_STOP_WAIT_S)
    with contextlib.suppress(OSError):
        await asyncio.to_thread(verify_jobs.stop_all, run.daemon.home.run_dir(run.id) / verify_jobs.JOBS_DIR)
    await run.agent.interrupt()  # STOP_GRACE at most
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
        return  # the report goes after the events, with deliver_later
    try:
        sent = await asyncio.wait_for(send_end_once(run.daemon, run.spool), END_WAIT_S)
    except (TimeoutError, Unreachable):
        return
    if sent:
        run.end_pending = False


async def send_end_once(daemon: RunHost, spool: Spool) -> bool:
    """Send the report kept in the spool once; whether the hub is done with it (it took it, or never will). A call
    that may succeed later raises Unreachable."""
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
                daemon.fatal(exc)  # the daemon stops; the next one sends it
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
    """Send the spool's events, then the report kept in it, again with the backoff until the hub answers; whether the
    hub is done with both. A stopping daemon gives up after HARD_STOP_TRIES and leaves them to the next."""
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
            if daemon.hard_stop.is_set() and backoff.failures >= HARD_STOP_TRIES:
                return False
            delay = exc.retry_after if exc.retry_after is not None else backoff.next()
            if backoff.failures <= 3 or backoff.failures % 10 == 0:
                log.warning(
                    "report that ends the run not sent; it waits in the spool",
                    extra={"run_id": spool.run_id, "retry_in_s": round(delay, 1), "error": str(exc)},
                )
            await wait_or(daemon.hard_stop, delay)


def deliver_later(daemon: RunHost, spool: Spool) -> asyncio.Task:
    """Send what the run left in the spool, its end last, once the hub answers, then remove the spool; in the
    background, past the run's own end here."""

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
