"""Runs that lose their worker, and the reaper's passes over the runs: past their timeout, lease run out, waiting or
parked too long (docs/workers.md, Run states)."""

from __future__ import annotations

import logging
from collections import Counter
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.hub_admin.repository import reaper_pass
from evo_agents.hub.server.runs.repository.retry import next_attempt
from evo_agents.hub.server.runs.service.state import move_run, notify_queued, past_timeout
from evo_agents.hub.server.workers.repository import quarantine
from evo_agents.hub.tables import core as tables

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from evo_agents.hub.server.credentials.models.sealing import Sealer
    from evo_agents.hub.server.forge.client.github_app import GitHubApp

log = logging.getLogger("evo_agents.hub.server.runs.service.state")

RECOVER_BATCH = 500
REAPER_GAP = timedelta(seconds=runs.REAPER_GAP_SECONDS)
LEASE = timedelta(seconds=runs.LEASE_SECONDS)
DECISION_WAIT = timedelta(seconds=runs.DECISION_WAIT_SECONDS)
PARKED_FOR = timedelta(days=runs.PARKED_DAYS)


async def end_held(
    conn: AsyncConnection,
    run_id: int,
    state: str,
    *,
    attempt: int,
    max_attempts: int,
    cancel: bool,
    pinned_here: bool,
    reason: str,
) -> str:
    if cancel:
        await move_run(conn, run_id, state, "cancelled", "reaper", reason=reason)
        return "cancelled"
    stays = await _stays(conn, run_id)
    if pinned_here or attempt >= max_attempts or stays == "twice":
        why = "the run was pinned to it" if pinned_here else f"it was attempt {attempt} of {max_attempts}"
        why = TWICE if stays == "twice" and not pinned_here and attempt < max_attempts else why
        await move_run(conn, run_id, state, "failed", "reaper", reason=reason, error=f"{reason}, and {why}")
        return "failed"
    await move_run(conn, run_id, state, "lost", "reaper", reason=reason, error=reason)
    next_id = (await conn.execute(next_attempt(run_id))).scalar_one()
    await _move_off(conn, next_id, stays)
    await notify_queued(conn, next_id)
    return "lost"


TWICE = "it lost the run before too, and the next attempt could go to no other machine"


async def _stays(conn: AsyncConnection, run_id: int) -> str | None:
    r = tables.runs
    query = select(r.c.worker_id, r.c.pinned_worker_id, r.c.profile_id, r.c.parent_run_id).where(r.c.id == run_id)
    row = (await conn.execute(query)).one_or_none()
    if row is None or row.worker_id is None or row.pinned_worker_id != row.worker_id:
        return None
    if await _other_node(conn, row.profile_id, row.worker_id):
        return "move"
    if row.parent_run_id is not None and await quarantine.lost_in_a_row(conn, row.parent_run_id, row.worker_id):
        return "twice"
    return "wait"


async def _other_node(conn: AsyncConnection, profile_id: int | None, worker_id: int) -> bool:
    if profile_id is None:
        return False
    from evo_agents.hub.server.agents.repository import placement as homes
    from evo_agents.hub.server.agents.service import placement

    home = await homes.home_of(conn, profile_id)
    if home is None or not await homes.pinned_inside(conn, home, worker_id):
        return False
    return any(node.id != worker_id for node in await placement.ready_nodes(conn, home))


async def _move_off(conn: AsyncConnection, next_id: int, stays: str | None) -> None:
    if stays != "move":
        return
    r = tables.runs
    row = (await conn.execute(select(r.c.pinned_worker_id, r.c.parent_run_id).where(r.c.id == next_id))).one()
    lost_before = await quarantine.lost_in_a_row(conn, row.parent_run_id, row.pinned_worker_id) >= 2
    if lost_before or await quarantine.quarantine_of(conn, row.pinned_worker_id) is not None:
        await conn.execute(update(r).where(r.c.id == next_id).values(pinned_worker_id=None))


async def release_runs(conn: AsyncConnection, worker_id: int, reason: str) -> int:
    r = tables.runs
    moved = 0
    held = (
        select(
            r.c.id,
            r.c.state,
            r.c.attempt,
            r.c.max_attempts,
            r.c.pinned_worker_id,
            r.c.cancel_requested_at.is_not(None).label("cancel"),
        )
        .where(r.c.worker_id == worker_id, r.c.state.in_(runs.HELD_STATES))
        .order_by(r.c.id)
        .with_for_update()
    )
    for row in (await conn.execute(held)).all():
        await end_held(
            conn,
            row.id,
            row.state,
            attempt=row.attempt,
            max_attempts=row.max_attempts,
            cancel=row.cancel,
            pinned_here=row.pinned_worker_id == worker_id,
            reason=reason,
        )
        moved += 1
    pinned_queued = (
        select(r.c.id, r.c.state)
        .where(r.c.pinned_worker_id == worker_id, r.c.state == "queued")
        .order_by(r.c.id)
        .with_for_update()
    )
    for row in (await conn.execute(pinned_queued)).all():
        error = f"{reason}, and the run was pinned to it"
        await move_run(conn, row.id, row.state, "failed", "reaper", reason=reason, error=error)
        moved += 1
    parked_on = (
        select(r.c.id).where(r.c.worker_id == worker_id, r.c.state == "parked").order_by(r.c.id).with_for_update()
    )
    for run_id in (await conn.execute(parked_on)).scalars().all():
        why = f"{reason}, and only it has the session of the parked run"
        await move_run(conn, run_id, "parked", "cancelled", "reaper", reason=why)
        moved += 1
    return moved


@asynccontextmanager
async def _row_transaction(
    engine: AsyncEngine, run_id: int, message: str, failed: set[int]
) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            yield conn
        except Exception as exc:
            if conn.invalidated or (isinstance(exc, DBAPIError) and exc.connection_invalidated):
                raise
            await trans.rollback()
            failed.add(run_id)
            log.exception(message, extra={"run_id": run_id})
            return
        await trans.commit()


async def end_timed_out(engine: AsyncEngine, batch: int, ended: Counter) -> set[int]:
    r = tables.runs
    late_held = (r.c.state.in_(runs.HELD_STATES), r.c.kind != "local", past_timeout())
    failed: set[int] = set()
    async with engine.begin() as conn:
        late = (await conn.execute(select(r.c.id).where(*late_held).order_by(r.c.id).limit(batch))).scalars().all()
    for run_id in late:
        async with _row_transaction(engine, run_id, "a run past its timeout was not ended", failed) as conn:
            await _end_late(conn, run_id, late_held, ended)
    return failed


async def _end_late(conn: AsyncConnection, run_id: int, late_held: tuple, ended: Counter) -> None:
    r = tables.runs
    lock = (
        select(r.c.state, r.c.timeout_s, r.c.cancel_requested_at.is_not(None).label("cancel"))
        .where(r.c.id == run_id, *late_held)
        .with_for_update(skip_locked=True)
    )
    row = (await conn.execute(lock)).one_or_none()
    if row is None:
        return
    state, timeout_s, cancel = row.state, row.timeout_s, row.cancel
    reason = f"it ran past its timeout of {timeout_s // 60} minutes"
    new = "cancelled" if cancel else "failed"
    await move_run(
        conn,
        run_id,
        state,
        new,
        "reaper",
        reason=reason,
        error=None if cancel else reason,
        columns={"cancel_reason": "timeout"} if cancel else None,
    )
    ended[new] += 1


async def park_waiting(engine: AsyncEngine, batch: int, wait: timedelta, ended: Counter) -> None:
    r, d = tables.runs, tables.decisions
    open_of_run = (d.c.run_id == r.c.id, d.c.state == "open")
    is_wait = d.c.category == runs.WAIT_DECISION_CATEGORY
    waits = exists().where(*open_of_run, is_wait)
    asks = exists().where(*open_of_run, ~is_wait)
    wakes_soon = exists().where(*open_of_run, is_wait, d.c.wake_at <= func.now() + wait)
    only_waits = and_(r.c.kind != "author", waits, ~asks, ~wakes_soon)
    waited_long = (
        r.c.state == "waiting",
        r.c.kind != "local",
        or_(r.c.waiting_since < func.now() - wait, only_waits, _slot_wanted()),
    )
    async with engine.begin() as conn:
        query = select(r.c.id).where(*waited_long).order_by(r.c.waiting_since).limit(batch)
        waited = (await conn.execute(query)).scalars().all()
    failed: set[int] = set()
    for run_id in waited:
        async with _row_transaction(engine, run_id, "a waiting run was not parked", failed) as conn:
            lock = (
                select(r.c.cancel_requested_at.is_not(None).label("cancel"), r.c.kind, only_waits.label("waits"))
                .add_columns(_slot_wanted().label("wanted"))
                .where(r.c.id == run_id, *waited_long)
                .with_for_update(of=r, skip_locked=True)
            )
            row = (await conn.execute(lock)).one_or_none()
            if row is None:
                continue
            if row.wanted:
                reason = "a run queued for its node waits for the slot it holds"
            elif row.kind == "author":
                reason = f"nobody replied in its chat within {_hours(wait)}"
            elif row.waits:
                reason = "it waits for a time or an event of the hub, which resumes it"
            else:
                reason = f"nobody answered its decision within {_hours(wait)}"
            new = "cancelled" if row.cancel else "parked"
            await move_run(conn, run_id, "waiting", new, "reaper", reason=reason)
            ended[new] += 1


def _slot_wanted():
    r, w = tables.runs, tables.workers
    queued, held = tables.runs.alias("queued"), tables.runs.alias("held")
    pinned = exists().where(queued.c.state == "queued", queued.c.pinned_worker_id == r.c.worker_id)
    holds = select(func.count()).where(held.c.worker_id == r.c.worker_id, held.c.state.in_(runs.HELD_STATES))
    slots = select(w.c.slots).where(w.c.id == r.c.worker_id)
    return and_(pinned, holds.scalar_subquery() >= slots.scalar_subquery())


async def expire_parked(engine: AsyncEngine, batch: int, parked_for: timedelta, ended: Counter) -> None:
    r, d = tables.runs, tables.decisions
    waits = exists().where(
        d.c.run_id == r.c.id,
        d.c.state == "open",
        d.c.category == runs.WAIT_DECISION_CATEGORY,
        d.c.wake_at > func.now(),
    )
    parked_long = (r.c.state == "parked", r.c.parked_at < func.now() - parked_for, ~waits)
    async with engine.begin() as conn:
        query = select(r.c.id).where(*parked_long).order_by(r.c.parked_at).limit(batch)
        parked = (await conn.execute(query)).scalars().all()
    failed: set[int] = set()
    for run_id in parked:
        async with _row_transaction(engine, run_id, "a parked run was not expired", failed) as conn:
            lock = select(r.c.id).where(r.c.id == run_id, *parked_long).with_for_update(skip_locked=True)
            if (await conn.execute(lock)).one_or_none() is None:
                continue
            reason = f"it stayed parked for {_hours(parked_for)} without an answer"
            await move_run(
                conn,
                run_id,
                "parked",
                "cancelled",
                "reaper",
                reason=reason,
                decisions="expired",
                columns={"cancel_reason": "parked_too_long"},
            )
            ended["cancelled"] += 1


def _hours(span: timedelta) -> str:
    seconds = int(span.total_seconds())
    if seconds % 60 == 0 and seconds < 3600:
        return f"{seconds // 60} minute{'s' if seconds != 60 else ''}"
    if seconds % 3600 == 0 and seconds <= 2 * 86400:
        return f"{seconds // 3600} hour{'s' if seconds != 3600 else ''}"
    if seconds % 86400 == 0:
        return f"{seconds // 86400} days"
    return f"{seconds} seconds"


async def expire_seats(engine: AsyncEngine, sealer, github_app) -> dict:
    from evo_agents.hub.server import principals
    from evo_agents.hub.server.orgs.service import expiry as org_expiry

    return {**await org_expiry.expire_seats(engine, sealer, github_app), "escalated": await principals.escalate(engine)}


async def reap_pool_nodes(engine: AsyncEngine, sealer, github_app) -> dict:
    from evo_agents.hub.server.workers.service import reaper as worker_reaper

    return await worker_reaper.reap_pool_nodes(engine, sealer, github_app)


async def open_threads(engine: AsyncEngine, github_app: GitHubApp | None) -> None:
    from evo_agents.hub.server.triage.service import threads as triage

    await triage.open_stale(engine)
    from evo_agents.hub.server.merge.service import draft_pulls
    from evo_agents.hub.server.orchestrator.service import threads as orchestrator

    await orchestrator.open_idle(engine)
    await orchestrator.close_recovered(engine)
    await draft_pulls.settle_pass(engine, github_app, orchestrator.on_draft)


async def renew_after_gap(engine: AsyncEngine) -> int:
    r = tables.runs
    async with engine.begin() as conn:
        silent = await reaper_pass.silent_for(conn)
        if silent is None or silent <= REAPER_GAP:
            return 0
        held = (r.c.state.in_(runs.HELD_STATES), r.c.kind != "local", r.c.cancel_requested_at.is_(None))
        renewed = await conn.execute(
            update(r)
            .where(*held, r.c.lease_expires_at < func.now() + LEASE)
            .values(lease_expires_at=func.now() + LEASE)
        )
    log.warning("the reaper did not pass for a while: held runs got a new lease", extra={"runs": renewed.rowcount})
    return renewed.rowcount


async def end_lease_expired(
    engine: AsyncEngine, batch: int, ended: Counter, *, not_these: frozenset[int] | set[int] = frozenset()
) -> Sequence[int]:
    r, w = tables.runs, tables.workers
    lapsed = (
        r.c.state.in_(runs.HELD_STATES),
        r.c.kind != "local",
        r.c.lease_expires_at < func.now(),
        r.c.id.not_in(not_these),
    )
    async with engine.begin() as conn:
        query = select(r.c.id).where(*lapsed).order_by(r.c.lease_expires_at).limit(batch)
        expired = (await conn.execute(query)).scalars().all()
    failed: set[int] = set()
    for run_id in expired:
        async with _row_transaction(engine, run_id, "a run whose lease ran out was not ended", failed) as conn:
            lock = (
                select(
                    r.c.state,
                    r.c.attempt,
                    r.c.max_attempts,
                    r.c.cancel_requested_at.is_not(None).label("cancel"),
                    w.c.name.label("worker"),
                )
                .select_from(r.outerjoin(w, w.c.id == r.c.worker_id))
                .where(r.c.id == run_id, *lapsed)
                .with_for_update(of=r, skip_locked=True)
            )
            row = (await conn.execute(lock)).one_or_none()
            if row is None:
                continue
            reason = f"its worker {row.worker} stopped extending the lease"
            ended[
                await end_held(
                    conn,
                    run_id,
                    row.state,
                    attempt=row.attempt,
                    max_attempts=row.max_attempts,
                    cancel=row.cancel,
                    pinned_here=False,
                    reason=reason,
                )
            ] += 1
    return expired


async def recover_runs(
    engine: AsyncEngine,
    batch: int = RECOVER_BATCH,
    *,
    decision_wait: timedelta = DECISION_WAIT,
    parked_for: timedelta = PARKED_FOR,
    sealer: Sealer | None = None,
    github_app: GitHubApp | None = None,
) -> dict:
    r, w = tables.runs, tables.workers
    ended: Counter[str] = Counter()
    timeout_failed = await end_timed_out(engine, batch, ended)
    await renew_after_gap(engine)
    expired = await end_lease_expired(engine, batch, ended, not_these=timeout_failed)
    from evo_agents.hub.server import workflow_waits
    from evo_agents.hub.server.runs.service import run_waits

    await workflow_waits.poll(engine, github_app, batch)
    await workflow_waits.poll_pulls(engine, github_app, batch)
    await run_waits.wake_waits(engine, batch)  # first, so a wait that came wakes before its run is parked or expires
    await run_waits.wake_network_waits(engine, batch)
    await park_waiting(engine, batch, decision_wait, ended)
    await run_waits.resume_answered(engine, batch)
    from evo_agents.hub.server import wait_cycles

    await wait_cycles.answer_ended(engine)
    await wait_cycles.break_cycles(engine)
    from evo_agents.hub.server.decisions.service import autopilot, reminders, twins

    await twins.twins_pass(engine, batch)
    await autopilot.autopilot_pass(engine, batch)
    await reminders.remind_pass(engine, batch, parked_for)  # before the expiry, so no decision expires unreminded
    await expire_parked(engine, batch, parked_for, ended)
    from evo_agents.hub.server.runs.service import local as local_runs

    await local_runs.end_silent(engine, batch)
    from evo_agents.hub.server import question_dispatch

    await question_dispatch.expire_queued(engine, batch, ended)
    await open_threads(engine, github_app)
    from evo_agents.hub.server.browser.service import (
        install as browser_install,
    )

    await browser_install.ask_for_queued(engine)
    from evo_agents.hub.server.ops.service import queue as ops_queue
    from evo_agents.hub.server.systems.service import seed as system_seed

    await system_seed.seed_pass(engine)
    await ops_queue.ops_pass(engine)
    from evo_agents.hub.server.runs.service import stuck

    await stuck.sweep(engine)
    from evo_agents.hub.server.runs.service import follow_ups

    async with engine.begin() as conn:  # before the pass below: a follow-up pinned to a revoked worker goes fresh
        await follow_ups.send_stranded_fresh(conn, batch)
    async with engine.begin() as conn:
        unclaimable = (
            select(r.c.id, w.c.name)
            .join_from(r, w, w.c.id == r.c.pinned_worker_id)
            .where(r.c.state == "queued", w.c.revoked_at.is_not(None))
            .order_by(r.c.id)
            .limit(batch)
            .with_for_update(of=r, skip_locked=True)
        )
        for run_id, worker in (await conn.execute(unclaimable)).all():
            reason = f"its pinned worker {worker} was revoked"
            error = f"{reason}, so no worker may claim it"
            await move_run(conn, run_id, "queued", "failed", "reaper", reason=reason, error=error)
            ended["failed"] += 1
    report = {state: ended.get(state, 0) for state in ("lost", "failed", "cancelled", "parked")}
    if expired or ended:
        log.warning("runs recovered", extra=report)
    from evo_agents.hub.server import lease_ending
    from evo_agents.hub.server.credentials.service import share_leases

    async with engine.begin() as conn:
        await share_leases.end_lapsed(conn)
    await lease_ending.revoke_tokens(engine, sealer, github_app)
    return report


async def prune_run_events(engine: AsyncEngine, days: int, store=None) -> dict:
    from evo_agents.hub import attachment_prune, output_prune
    from evo_agents.hub.server import lease_ending
    from evo_agents.hub.server.runs.service import tool_stats

    r, e = tables.runs, tables.run_events
    old = [r.c.finished_at.is_not(None), r.c.finished_at < func.now() - timedelta(days=days)]
    logged = select(r.c.id).where(*old, exists().where(e.c.run_id == r.c.id)).order_by(r.c.id)
    prune = delete(e).where(e.c.run_id == r.c.id, *old)
    async with engine.begin() as conn:
        counted = (await conn.execute(logged)).scalars().all()
        for run_id in counted:
            await tool_stats.record(conn, run_id)
        deleted = (await conn.execute(prune)).rowcount
        dropped = await lease_ending.drop_expired(conn)
    log.info(
        "run events pruned",
        extra={"deleted": deleted, "runs": len(counted), "days": days, "tokens_dropped": dropped},
    )
    pruned = await output_prune.prune_tool_outputs(engine, store, days)
    pruned |= await attachment_prune.prune_run_files(engine, store, days)
    return {"deleted": deleted, "days": days, "tokens_dropped": dropped, **pruned}
