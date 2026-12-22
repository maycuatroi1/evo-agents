"""How the hub moves a run, and what each move does to the queue, the run's log and its step in the plan. Every move
goes through ``move_run``, which checks it against ``runs.TRANSITIONS`` and changes the row only while the run is still
in the state the caller read."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy import Integer, case, cast, extract, func, insert, null, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import bus, jobs, proofs, wake
from evo_agents.hub.curator import review
from evo_agents.hub.plans.core import PlanProblem, step_index
from evo_agents.hub.plugin import events as plugin_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.runs.core import MAX_EVIDENCE_BYTES
from evo_agents.hub.server import reaped_usage
from evo_agents.hub.server.browser.service import holds as browser_holds
from evo_agents.hub.server.ops.repository import events as ops_events
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.plans.service import core as plan_service
from evo_agents.hub.server.project_registry.service.access import project_access
from evo_agents.hub.server.security import MACHINE, Principal, holds
from evo_agents.hub.tables import core as tables

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)

RUNS_CHANNEL = "evo_runs"
EVENTS_CHANNEL = "evo_run_events"
PLAN_TRIES = 5
MAX_NOTE_CHARS = 1000
LEASE = timedelta(seconds=runs.LEASE_SECONDS)
CAUSED_KINDS = ("step", "plan", "author", "chat", "review", "judge", "replay", "history", "probe", "evolve")
MOVE_COLUMNS = frozenset({"worker_id", "runtime", "environment", "session_id", "commit_sha", "diffstat", "verify"})
MOVE_COLUMNS |= {
    "evidence",
    "usage",
    "failure_cause",
    "model_used",
    "effort_used",
    "routing",
    "proofs",
    "cancel_reason",
    "cancelled_by",
}


def _clock_from():
    r = tables.runs
    return func.coalesce(r.c.counted_at, r.c.started_at, r.c.leased_at, func.now())


def _elapsed():
    r = tables.runs
    since = func.greatest(0, func.floor(extract("epoch", func.now() - _clock_from())))
    return case((r.c.state.in_(runs.CLOCK_STATES), cast(since, Integer)), else_=0)


def _seconds(count):
    return func.make_interval(0, 0, 0, 0, 0, 0, count)


def settle() -> dict:
    r = tables.runs
    return {
        "run_seconds": r.c.run_seconds + _elapsed(),
        "counted_at": case((r.c.state.in_(runs.CLOCK_STATES), _clock_from() + _seconds(_elapsed()))),
    }


def past_timeout():
    r = tables.runs
    return r.c.run_seconds + _elapsed() > r.c.timeout_s


def _column_value(value):
    return null() if value is None else value


def _move(
    run_id: int,
    old: str,
    new: str,
    error: str | None,
    columns: dict,
    lease: timedelta,
    reason: str = "",
    actor: str = "",
):
    r = tables.runs
    values = {
        "state": new,
        "event_seq": r.c.event_seq + 1,
        "last_event_at": func.now(),
        "run_seconds": r.c.run_seconds + _elapsed(),
        "waiting_since": func.now() if new == "waiting" else None,
    }
    if error is not None:
        values["error"] = error
    if new == "leased":
        values["leased_at"] = func.now()
    if new in ("running", "interactive"):
        values["started_at"] = func.coalesce(r.c.started_at, func.now())
    held = new in runs.HELD_STATES
    values["lease_expires_at"] = func.coalesce(r.c.lease_expires_at, func.now() + lease) if held else None
    if new in runs.TERMINAL_STATES:
        values["finished_at"] = func.now()
    elif old in runs.TERMINAL_STATES:
        values |= {"finished_at": None, "error": None}
    if new in runs.CLOCK_STATES:
        in_clock = r.c.state.in_(runs.CLOCK_STATES)
        values["counted_at"] = case((in_clock, _clock_from() + _seconds(_elapsed())), else_=func.now())
    else:
        values["counted_at"] = None
    if new == "parked":
        values["parked_at"] = func.now()
    if new not in runs.TAKEOVER_STATES:
        values["takeover_requested_at"] = None
    if new not in runs.HANDBACK_STATES:
        values["handback_requested_at"] = None
    if new == "cancelled":
        for name, value in (("cancel_reason", reason or None), ("cancelled_by", actor or None)):
            values[name] = func.coalesce(r.c[name], columns.pop(name, value))
    values |= {name: _column_value(value) for name, value in columns.items()}
    moved = update(r).values(**values).where(r.c.id == run_id, r.c.state == old)
    return moved.returning(
        r.c.event_seq.label("seq"),
        r.c.project_id,
        r.c.kind,
        r.c.plan_id,
        r.c.step_key,
        r.c.error,
        r.c.failure_cause,
        r.c.worker_id,
    )


async def _insert_event(conn: AsyncConnection, run_id: int, seq: int, kind: str, body: dict) -> None:
    await conn.execute(insert(tables.run_events).values(run_id=run_id, seq=seq, kind=kind, body=runs.without_nul(body)))


async def notify_queued(conn: AsyncConnection, run_id: int) -> None:
    r = tables.runs
    runtime = (await conn.execute(select(r.c.requested_runtime).where(r.c.id == run_id))).scalar_one_or_none()
    if runtime == runs.HUB_RUNTIME:
        from evo_agents.hub import jobs

        queue = jobs.JobQueue.in_transaction()
        await queue.defer(jobs.HUB_TURN, queueing_lock=f"hub-turn:{run_id}", connection=conn, run_id=run_id)
        return
    await wake.notify(conn, RUNS_CHANNEL, str(run_id))


async def notify_events(conn: AsyncConnection, run_id: int) -> None:
    await wake.notify(conn, EVENTS_CHANNEL, str(run_id))


async def move_run(
    conn: AsyncConnection,
    run_id: int,
    old: str,
    new: str,
    actor: str,
    *,
    reason: str,
    error: str | None = None,
    columns: dict | None = None,
    token_id: int | None = None,
    lease: timedelta = LEASE,
    decisions: str | None = "cancelled",
    reattach: bool = False,
    recorded: bool = True,
) -> int | None:
    if reattach:
        runs.check_reattach(old, new, actor)
    else:
        runs.check_transition(old, new, actor)
    columns = dict(columns or {})
    unknown = set(columns) - MOVE_COLUMNS
    if unknown:
        raise ValueError(f"a move cannot set {', '.join(sorted(unknown))}")
    row = (await conn.execute(_move(run_id, old, new, error, columns, lease, reason, actor))).one_or_none()
    if row is None:
        raise runs.TransitionRefused(f"run {run_id} is no longer {old}: it moved meanwhile")
    if actor == "reaper" and new in reaped_usage.ENDS:
        await reaped_usage.keep_usage(conn, run_id)
    elif new in runs.TERMINAL_STATES and columns.get("usage") is not None:
        await reaped_usage.count_lost_once(conn, run_id)
    await _insert_event(conn, run_id, row.seq, "state", {"from": old, "to": new, "actor": actor, "reason": reason})
    cause, guessed = row.failure_cause, False
    if new == "failed" and row.kind in CAUSED_KINDS and not row.failure_cause:
        cause, guessed = await infer_failure_cause(conn, run_id, row.error), True
    await plugin_events.emit_run_state(conn, run_id, row, old, new, actor, failure_cause=cause, inferred=guessed)
    await ops_events.run_moved(
        conn,
        project_id=row.project_id,
        run_id=run_id,
        kind=row.kind,
        new=new,
        failure_cause=cause,
        worker_id=row.worker_id,
    )
    if new in runs.TERMINAL_STATES:
        from evo_agents.hub.server.runs.service import (
            tool_stats,
        )

        await tool_stats.record(conn, run_id)
    if new in runs.TERMINAL_STATES and decisions is not None:
        d = tables.decisions
        own = (d.c.run_id == run_id, d.c.state == "open", d.c.category.not_in(runs.OUTLIVING_DECISION_CATEGORIES))
        closed = await conn.execute(update(d).values(state=decisions).where(*own).returning(d.c.id))
        if closed.first() is not None:
            await bus.soon(jobs.DELIVER_NOTIFICATIONS, conn)
    if new not in runs.HELD_STATES:
        from evo_agents.hub.server import (
            lease_ending,
        )

        await lease_ending.end_leases(conn, run_id=run_id, by=f"run-{new}")
    await browser_holds.follow(conn, run_id, new)
    await notify_events(conn, run_id)
    if not recorded:
        return None
    return await record_move(conn, run_id, old, new, reason=reason, token_id=token_id)


async def infer_failure_cause(conn: AsyncConnection, run_id: int, error: str | None) -> str:
    cause = review.run_cause(None, error, "failed")
    r = tables.runs
    await conn.execute(update(r).values(failure_cause=cause).where(r.c.id == run_id))
    await write_event(
        conn,
        run_id,
        {
            "message": f"The worker named no cause for this failure; the hub guessed {cause} from the error.",
            "failure_cause": cause,
            "failure_cause_inferred": True,
        },
    )
    return cause


@dataclass(frozen=True)
class RunStep:
    run_id: int
    project: str
    plan_id: str | None
    step_key: str | None
    dispatcher_id: int
    dispatcher: str
    worker: str | None
    runtime: str
    attempt: int
    max_attempts: int
    repo: str | None
    branch: str | None
    commit_sha: str | None
    diffstat: dict | None
    verify: list | None
    evidence: str | None
    error: str | None
    kind: str = "step"
    repos: list | None = None
    project_id: int | None = None
    failure_cause: str | None = None
    proofs: list | None = None


def _run_step(run_id: int):
    r, p, u, w = tables.runs, tables.projects, tables.users, tables.workers
    return (
        select(
            r.c.id.label("run_id"),
            p.c.name.label("project"),
            r.c.plan_id,
            r.c.step_key,
            r.c.dispatched_by.label("dispatcher_id"),
            u.c.login.label("dispatcher"),
            w.c.name.label("worker"),
            r.c.runtime,
            r.c.attempt,
            r.c.max_attempts,
            r.c.repo,
            r.c.branch,
            r.c.commit_sha,
            r.c.diffstat,
            r.c.verify,
            r.c.evidence,
            r.c.error,
            r.c.kind,
            r.c.repos,
            r.c.project_id,
            r.c.failure_cause,
            r.c.proofs,
        )
        .select_from(
            r.join(p, p.c.id == r.c.project_id)
            .join(u, u.c.id == r.c.dispatched_by)
            .outerjoin(w, w.c.id == r.c.worker_id)
        )
        .where(r.c.id == run_id)
    )


async def run_step(conn: AsyncConnection, run_id: int) -> RunStep:
    row = (await conn.execute(_run_step(run_id))).one()
    return RunStep(**row._mapping)


async def next_seq(conn: AsyncConnection, run_id: int) -> int:
    r = tables.runs
    stmt = update(r).values(event_seq=r.c.event_seq + 1).where(r.c.id == run_id).returning(r.c.event_seq)
    return (await conn.execute(stmt)).scalar_one()


async def write_event(conn: AsyncConnection, run_id: int, body: dict) -> int:
    seq = await next_seq(conn, run_id)
    await _insert_event(conn, run_id, seq, "system", body)
    await notify_events(conn, run_id)
    return seq


async def write_state(conn: AsyncConnection, run_id: int, old: str, new: str, actor: str, reason: str) -> int:
    seq = await next_seq(conn, run_id)
    await _insert_event(conn, run_id, seq, "state", {"from": old, "to": new, "actor": actor, "reason": reason})
    await notify_events(conn, run_id)
    return seq


def _note(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_NOTE_CHARS else text[: MAX_NOTE_CHARS - 3] + "..."


def evidence(found: RunStep, summary: str | None = None) -> str:
    where = "the hub" if found.worker is None and found.runtime == runs.HUB_RUNTIME else f"worker {found.worker or '?'}"
    head = f"run #{found.run_id} on {where} ({found.runtime}, attempt {found.attempt})"
    if found.commit_sha and found.repo:
        head += f": {found.repo}@{found.commit_sha[:12]}"
        if found.branch:
            head += f" on {found.branch}"
    stat = found.diffstat or {}
    if all(isinstance(stat.get(key), int) for key in ("files", "insertions", "deletions")):
        head += f", {stat['files']} files +{stat['insertions']} -{stat['deletions']}"
    lines = [head + "."]
    checks = [
        f"`{' '.join(str(item.get('command', '')).split())}` exit {item.get('exit_code')}"
        for item in found.verify or []
        if isinstance(item, dict)
    ]
    if checks:
        lines.append("verify: " + "; ".join(checks) + ".")
    if summary and summary.strip():
        lines.append(summary.strip())
    return runs.clip("\n".join(lines), MAX_EVIDENCE_BYTES)


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def step_updates(found: RunStep, old: str, new: str, reason: str):
    if old == "leased" and new in ("running", "interactive"):
        updates = {"status": "in_progress", "note": _note(f"run #{found.run_id} on worker {found.worker}")}
    elif new == "done":
        updates = {"status": "done", "done_at": _today(), "evidence": found.evidence or evidence(found)}
        if found.proofs:
            updates["proofs"] = found.proofs
    elif new == "failed":
        updates = {"status": "pending", "note": _note(f"run #{found.run_id} failed: {found.error or reason}")}
    elif new == "cancelled":
        updates = {"status": "pending", "note": _note(f"run #{found.run_id} was cancelled: {reason}")}
    else:
        return None
    return lambda step: None if step.get("status") == "done" else updates


def report_updates(found: RunStep, status: str, summary: str | None) -> dict:
    on = f"run #{found.run_id} on worker {found.worker}"
    if status == "in_progress":
        updates = {"status": "in_progress", "note": _note(on)}
    elif status == "pending":
        updates = {"status": "pending", "note": _note(f"{on} handed it back")}
    else:
        updates = {"status": "done", "done_at": _today()}
    if status == "done" or (summary and summary.strip()):
        updates["evidence"] = evidence(found, summary)
    return updates


async def read_plan(conn, access, plan_id: str):
    return await plan_service.held(conn, access, plan_id)


class _Skipped(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class StepNotWritten(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def _patched_step(conn: AsyncConnection, access, actor: Principal, found: RunStep, updates_for, where: dict):
    plan_id = found.plan_id
    if plan_id is None:
        raise _Skipped(404, "the run is of no plan")
    for attempt in range(1, PLAN_TRIES + 1):
        held = await read_plan(conn, access, plan_id)
        if held is None:
            raise _Skipped(404, "the plan is not on the hub any more")
        index = step_index(held.body, found.step_key)
        step = held.body["steps"][index]
        if not isinstance(step, dict):
            raise _Skipped(422, "the step is a bare string, which has no status to set")
        updates = updates_for(step)
        if updates is None:
            return None
        try:
            # a savepoint per try: a conflict rolls it back and frees the plan's row for the other writer
            async with conn.begin_nested():
                stored, changed, _ = await plan_service.apply_patch(
                    conn,
                    access,
                    actor,
                    plan_id,
                    "steps",
                    updates,
                    if_revision=held.revision,
                    step=found.step_key,
                    hub=True,
                )
        except plan_models.PlanError as exc:
            if exc.code != plan_models.REVISION_CONFLICT or attempt == PLAN_TRIES:
                raise
            log.info("plan revision conflict on a run's step; trying again", extra={**where, "try": attempt})
            continue
        if changed and updates.get("status") == "done" and updates.get("proofs"):
            await _use_case_results(conn, access.project_id, found, (held.body, step, updates["proofs"]))
        return stored.revision if changed else None
    return None


async def _use_case_results(conn: AsyncConnection, project_id: int, found: RunStep, done: tuple) -> None:
    named = proofs.use_case_results(*done)
    if not named:
        return
    queue = jobs.JobQueue.in_transaction()
    await queue.defer(
        jobs.SRS_PROOFS,
        connection=conn,
        project_id=project_id,
        run_id=found.run_id,
        recorder_id=found.dispatcher_id,
        found=[list(item) for item in named],
        note=f"proof of step {found.step_key} of plan {found.plan_id}",
    )


async def write_step(
    conn: AsyncConnection, found: RunStep, updates_for, *, token_id: int | None = None, strict: bool = False
) -> int | None:
    actor = Principal(found.dispatcher_id, found.dispatcher, False, token_id, MACHINE, "")
    where = {"run_id": found.run_id, "project": found.project, "plan_id": found.plan_id, "step": found.step_key}
    try:
        async with conn.begin_nested():  # a savepoint: a refused write leaves the move in place
            access = await project_access(conn, actor, found.project)
            if not holds(access.role, "writer"):
                raise _Skipped(403, f"{found.dispatcher} no longer holds the writer role on {found.project}")
            return await _patched_step(conn, access, actor, found, updates_for, where)
    except _Skipped as exc:
        log.warning("run step not written to the plan", extra={**where, "why": str(exc)})
        refused = StepNotWritten(exc.status, str(exc))
    except HTTPException as exc:
        if strict:
            raise
        log.warning("run step not written to the plan", extra={**where, "status": exc.status_code, "why": exc.detail})
        return None
    except plan_models.PlanError as exc:
        log.warning("run step not written to the plan", extra={**where, "status": exc.status, "why": exc.message})
        refused = StepNotWritten(exc.status, exc.message)
    except PlanProblem as exc:
        log.warning("run step not written to the plan", extra={**where, "why": str(exc)})
        refused = StepNotWritten(422, str(exc))
    except DBAPIError as exc:  # the database refused or went away; Core wraps the driver's error
        if strict:
            raise
        log.error("run step not written to the plan", extra={**where, "error": f"{type(exc).__name__}: {exc}"})
        return None
    if strict:
        raise refused
    return None


async def run_ended(conn: AsyncConnection, found: RunStep, old: str, new: str, *, reason: str) -> None:
    from evo_agents.hub.server.notifications.service import (
        run_notices,
    )

    await run_notices.run_ended(conn, found, old, new, reason=reason)


async def record_move(
    conn: AsyncConnection, run_id: int, old: str, new: str, *, reason: str, token_id: int | None = None
) -> int | None:
    found = await run_step(conn, run_id)
    if found.kind == "review":
        from evo_agents.hub.server.curator.service import review_inbox

        await review_inbox.review_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "judge":
        from evo_agents.hub.server.changes.service import (
            shift as change_shift,
        )

        await change_shift.judge_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "replay":
        from evo_agents.hub.server.replays import service as replays

        await replays.replay_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "probe":
        from evo_agents.hub.server.probes.service import (
            runs as probe_runs,
        )

        await probe_runs.probe_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "evolve":
        from evo_agents.hub.server.evolve.service import runs as evolve_runs

        await evolve_runs.evolve_ended(conn, found, new, reason=reason)
        return None
    if found.kind == "history":
        from evo_agents.hub.server.history.service import (
            runs as history,
        )

        await history.history_ended(conn, found, new, reason=reason)
        return None
    if found.kind == "author":
        await run_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "chat":
        from evo_agents.hub.server.chats.service.runs import (
            chat_run_moved,
        )

        await chat_run_moved(conn, run_id, new, old)
        return await release_named_steps(conn, found, old, new, token_id=token_id)
    if found.kind == "task":
        from evo_agents.hub.server.runs.service.task_dispatch import task_run_ended

        await task_run_ended(conn, run_id, new, old)
        return None
    if found.kind == "question":
        from evo_agents.hub.server.question_dispatch import question_run_ended

        await question_run_ended(conn, run_id, new)
        return None
    if found.kind == "release":
        from evo_agents.hub.server.releases.service.claims import (
            release_run_moved,
        )

        await release_run_moved(conn, run_id, new, reason=reason)
        return None
    if found.kind == "plan":
        revision = await release_plan_steps(conn, found, new, reason=reason, token_id=token_id)
        await run_ended(conn, found, old, new, reason=reason)
        from evo_agents.hub.server.changes.service import (
            shift as change_shift,
        )

        await change_shift.builder_ended(conn, found, old, new, reason=reason)
        return revision
    await run_ended(conn, found, old, new, reason=reason)
    updates_for = step_updates(found, old, new, reason)
    if updates_for is None:
        return None
    return await write_step(conn, found, updates_for, token_id=token_id)


async def release_plan_steps(
    conn: AsyncConnection, found: RunStep, new: str, *, reason: str, token_id: int | None = None
) -> int | None:
    if new == "failed":
        note = _note(f"run #{found.run_id} failed: {found.error or reason}")
    elif new == "cancelled":
        note = _note(f"run #{found.run_id} was cancelled: {reason}")
    elif new == "done" and await _owner_ended(conn, found.run_id):
        note = _note(f"run #{found.run_id} ended: its owner chose an option of a decision that ends it")
    else:
        return None

    def back(step):
        return {"status": "pending", "note": note} if step.get("status") == "in_progress" else None

    keys = await reported_steps(conn, found.run_id)
    revision = None
    for key in sorted(keys, key=_natural):
        written = await write_step(conn, replace(found, step_key=key), back, token_id=token_id)
        revision = written or revision
    return revision


async def release_named_steps(
    conn: AsyncConnection, found: RunStep, old: str, new: str, *, token_id: int | None = None
) -> int | None:
    if new not in ("done", "failed", "cancelled") or old == "parked":
        return None
    from evo_agents.hub.server.runs.service.views import plan_activity
    from evo_agents.hub.server.systems.service import traces as system_traces

    note = _note(f"run #{found.run_id} ended {new} with the step still in progress: handed back")

    def back(step):
        return {"status": "pending", "note": note} if step.get("status") == "in_progress" else None

    revision = None
    for project_id, plan_id, key in await system_traces.plan_work(conn, found.run_id):
        if key is None or project_id != found.project_id:
            continue
        activity = await plan_activity(conn, project_id, plan_id)
        if key in activity.steps or activity.plan_run is not None:
            continue
        written = await write_step(conn, replace(found, plan_id=plan_id, step_key=key), back, token_id=token_id)
        revision = written or revision
    return revision


async def _owner_ended(conn: AsyncConnection, run_id: int) -> bool:
    r = tables.runs
    return bool(await conn.scalar(select(r.c.finish_requested_at.is_not(None)).where(r.c.id == run_id)))


def _natural(key: str) -> tuple:
    return (0, int(key), "") if key.isascii() and key.isdigit() else (1, 0, key)


def _reported_steps(run_id: int):
    r, e = tables.runs, tables.run_events
    chain = select(r.c.id, r.c.parent_run_id, r.c.resume_of_run_id).where(r.c.id == run_id).cte("chain", recursive=True)
    earlier = tables.runs.alias("r")
    chain = chain.union(
        select(earlier.c.id, earlier.c.parent_run_id, earlier.c.resume_of_run_id).join_from(
            earlier,
            chain,
            or_(earlier.c.id == chain.c.parent_run_id, earlier.c.id == chain.c.resume_of_run_id),
        )
    )
    report = e.c.body["step_report"]
    return (
        select(report["step"].astext)
        .distinct()
        .join_from(e, chain, chain.c.id == e.c.run_id)
        .where(
            e.c.kind == "system",
            func.jsonb_typeof(report) == "object",
            func.jsonb_typeof(report["step"]) == "string",
        )
    )


async def reported_steps(conn: AsyncConnection, run_id: int) -> list[str]:
    keys = (await conn.execute(_reported_steps(run_id))).scalars().all()
    return sorted(keys, key=_natural)
