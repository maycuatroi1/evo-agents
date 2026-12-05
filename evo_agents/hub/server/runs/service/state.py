"""How the hub moves a run, and what each move does to the queue, the run's log and its step in the plan.

Every move goes through ``move_run``: it checks the move against ``runs.TRANSITIONS`` for its actor, changes the row
only while the run is still in the state the caller read (under the caller's row lock), writes the ``state`` event
the hub numbers in the run's log, and then records in the plan what the move means for the step:

- a run that starts (``leased`` to ``running`` or ``interactive``) sets the step ``in_progress`` with the note
  ``run #N on worker W``;
- a run that ends ``done`` sets the step ``done`` with ``done_at`` (UTC date) and the evidence the run holds;
- a run that ends ``failed`` or ``cancelled`` sets the step back to ``pending`` with a note saying why. A ``lost``
  run is not the end of its dispatch: the next attempt is queued at once, and the step is left as it is.

A plan run has no step of its own: its worker reports each step (POST /v1/worker/runs/{id}/steps/{key}, which writes it
through ``write_step``), and the hub keeps each report as a ``system`` event of the run with a ``step_report`` key. A
review run has no plan: its moves write none, and its end hands the owner the tier 2 proposals the day's Inbox has room
for, and the notice ``run_failed`` when it failed (``proposals.review_ended``). A chat run has none either: its moves
put its agent's reaction on the message that started it (``chats.service.runs.chat_run_moved``). A judge run writes no step
either: its end moves its change of the Curator on, and a failure sends the notice ``run_failed``
(``change_shift.judge_ended``); a replay run writes none either: its end moves its replay on, and a failure sends the
notice ``run_failed`` (``replays.service.replay_ended``), as does a history run's (``history.service.runs.history_ended``); a release run
writes none either: one that fails stops its release cycle, and one done with its branch waits for the hub to land it
(``releases.service.claims.release_run_moved``); and a plan run of a plan the Curator made moves its change on as it ends
(``change_shift.builder_ended``). Its moves write no step, except that a plan run that ends ``failed`` or
``cancelled`` sets back to ``pending``, with the same notes, the steps that it, or an earlier attempt or run it went on
from, reported and that are still ``in_progress``, and so does one that ends ``done`` because its owner chose an option
of a decision that ends it (``finish_requested_at``). Any other plan run that ends ``done`` writes nothing.

The plan is written as the member who dispatched the run, through PATCH's own write (``plans.apply_patch``: the
item update of ``evo harness step``, with ``if_revision``), and retried up to PLAN_TRIES times when another write
took the revision in between. The write is the step's record, not the run's truth: it runs in a savepoint, so a plan
the dispatcher can no longer write (the writer role gone, the plan deleted or no longer valid) leaves the move in
place and logs a warning. A step that is ``done`` already is never set back.

A move also drops the owner's ask for a takeover once the run leaves leased and running, and for a handback once it
leaves interactive, and notifies EVENTS_CHANNEL with the run's id, as every write of a run's events does, so the
streams of the run (``run_events``) send the new event at once. It settles the run's agent time: ``run_seconds`` takes
the whole seconds since ``counted_at`` (else since the agent started, else since the claim) while the run was in one
of ``runs.CLOCK_STATES``, and ``counted_at`` moves on to where the count stopped, or is cleared when the run leaves
those states; a heartbeat settles it the same way (``settle``). A move to ``waiting`` sets ``waiting_since`` (any other
move clears it) and one to ``parked`` sets ``parked_at``. A run that ends cancels its decisions still open, unless the
caller deals with them (``decisions=None``): the reaper lets those of a run parked too long expire, and an answer to a
parked run hands them to the run that resumes it. The hub's decisions about what the run stands for
(``runs.OUTLIVING_DECISION_CATEGORIES``: a stopped release cycle's, a Loop work item's) stay open, since what they
decide outlives the run. A plan run that ends ``failed`` sends its owner the notice
``run_failed``, and one that ends ``done`` with every step of its plan done the notice ``plan_finished``
(``NOTIFIER.notify``); one that ends ``done`` because a new run resumes it sends nothing. A run of one step or an
author run sends ``run_failed`` when its worker failed it with a cause of ``runs.PREFLIGHT_CAUSES`` (a repo the project
lists no origin for, a credential or a program missing: ``notifications.service.run_notices.notify_preflight_failure``),
and the move keeps the cause the worker reported as the run's failure_cause.

What happens to the runs that lose their worker, and the reaper's passes over the runs, is ``runs.service.reaper``.

A ``local`` run (``runs.routes.local``) is none of this: no worker holds it, so it has no lease, timeout, slot or attempts,
and none of the passes above takes it (each leaves ``kind = 'local'`` out); the reaper's one pass over it ends the ones
that sent nothing for ``runs.LOCAL_SILENT_SECONDS`` (``runs.service.local.end_silent``).

A run that leaves the held states (it ends, waits in review, or is parked) gives back its credentials: ``move_run``
marks its leases revoked in the same transaction (``credentials.end_leases``), and the GitHub tokens among them are
revoked at GitHub once it commits, by the route that moved it and by every pass of the reaper
(``credentials.revoke_tokens``).
"""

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

RUNS_CHANNEL = "evo_runs"  # notified with a run's id when it is queued, so a waiting claim looks again
EVENTS_CHANNEL = "evo_run_events"  # notified with a run's id when an event of it is written, so its streams look again
PLAN_TRIES = 5  # writes of a step tried before giving up on revision conflicts
MAX_NOTE_CHARS = 1000  # a note the hub sets on a step
LEASE = timedelta(seconds=runs.LEASE_SECONDS)  # the api's own comes from EVO_HUB_RUN_LEASE_SECONDS
# The kinds whose failed runs always carry a failure_cause: the worker's, else the hub's guess from the error. The
# Curator's (review, judge, replay, history, probe, evolve; its Builder's are plan runs) for the night shift's breakers.
CAUSED_KINDS = ("step", "plan", "author", "chat", "review", "judge", "replay", "history", "probe", "evolve")
# Columns a move may set besides the state, its times and the lease.
MOVE_COLUMNS = frozenset({"worker_id", "runtime", "environment", "session_id", "commit_sha", "diffstat", "verify"})
MOVE_COLUMNS |= {
    "evidence",
    "usage",
    "failure_cause",
    "model_used",
    "routing",
    "proofs",
    "cancel_reason",
    "cancelled_by",
}


# Agent time, in an UPDATE of runs (whose right-hand sides read the row as it was) or a query of it.


def _clock_from():
    """When the count last stopped: counted_at, else when the agent started, else the claim."""
    r = tables.runs
    return func.coalesce(r.c.counted_at, r.c.started_at, r.c.leased_at, func.now())


def _elapsed():
    """The whole seconds since the count last stopped while the run is in one of runs.CLOCK_STATES, else 0."""
    r = tables.runs
    since = func.greatest(0, func.floor(extract("epoch", func.now() - _clock_from())))
    return case((r.c.state.in_(runs.CLOCK_STATES), cast(since, Integer)), else_=0)


def _seconds(count):
    """``make_interval(secs => count)``: make_interval's seventh argument is the seconds."""
    return func.make_interval(0, 0, 0, 0, 0, 0, count)


def settle() -> dict:
    """What a heartbeat sets to settle a run's agent time without moving it, as values of an update of runs; the
    fraction of a second left goes on counting."""
    r = tables.runs
    return {
        "run_seconds": r.c.run_seconds + _elapsed(),
        "counted_at": case((r.c.state.in_(runs.CLOCK_STATES), _clock_from() + _seconds(_elapsed()))),
    }


def past_timeout():
    """Whether the run's agent time is over its timeout_s, the time since it was last settled counted."""
    r = tables.runs
    return r.c.run_seconds + _elapsed() > r.c.timeout_s


def _column_value(value):
    """A value a move sets: None is SQL NULL, also in a JSONB column, which would store a JSON null for it."""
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
    """The UPDATE of a move: ``new`` is known here, so what it sets is decided in Python; the right-hand sides that
    read the row (the agent time) are SQL and read it as it was."""
    r = tables.runs
    values = {
        "state": new,
        "event_seq": r.c.event_seq + 1,
        "last_event_at": func.now(),  # the state event the move writes is the run's last event (0272)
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
    elif old in runs.TERMINAL_STATES:  # a lost run re-attached (``runs.service.reattach``): it did not end after all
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
    if new == "cancelled":  # who and why, unless the owner's request of a held run kept them already (0280)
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
    """Wake the claims waiting on RUNS_CHANNEL once the caller's transaction commits; a run of the hub runtime, which
    no worker claims, gets the job that takes its turn instead (``hub_runtime.core``), queued in the same transaction."""
    r = tables.runs
    runtime = (await conn.execute(select(r.c.requested_runtime).where(r.c.id == run_id))).scalar_one_or_none()
    if runtime == runs.HUB_RUNTIME:
        from evo_agents.hub import jobs  # procrastinate is read only when a hub run queues

        queue = jobs.JobQueue.in_transaction()
        await queue.defer(jobs.HUB_TURN, queueing_lock=f"hub-turn:{run_id}", connection=conn, run_id=run_id)
        return
    await wake.notify(conn, RUNS_CHANNEL, str(run_id))


async def notify_events(conn: AsyncConnection, run_id: int) -> None:
    """Wake the streams of run ``run_id`` on EVENTS_CHANNEL once the caller's transaction commits; the notifications
    of one transaction with the same run arrive as one."""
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
    """Move run ``run_id``, whose row the caller holds locked, from ``old`` to ``new`` as ``actor``, setting ``columns``
    (of MOVE_COLUMNS) too; write the ``state`` event, the plugins' ``run.state`` event and, for a run that fails, is
    lost or is parked, the hub's operations event (``ops_events.run_moved``), then record the move in the
    plan (see the module's docstring), as the dispatcher with ``token_id`` in the audit row, unless ``recorded`` is
    false. A run that comes to be held without a lease (the claim) is leased for ``lease``. A run that ends puts its
    decisions still open in the state ``decisions`` (but those of ``runs.OUTLIVING_DECISION_CATEGORIES``), or leaves
    them open when it is None. With ``reattach`` the move is the one out of an end state, the reaper's from lost back to
    a held state (``runs.service.reattach``), which TRANSITIONS does not hold. Returns the plan revision the move wrote, or None.
    Raises ``runs.TransitionRefused`` for a move the table refuses or a run that is no longer in ``old``."""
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
    if actor == "reaper" and new in reaped_usage.ENDS:  # no report of its worker ends it, nor says what it spent
        await reaped_usage.keep_usage(conn, run_id)
    elif new in runs.TERMINAL_STATES and columns.get("usage") is not None:  # a total that may hold a lost run's spend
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
        )  # it reads runs through the routes that import this module

        await tool_stats.record(conn, run_id)
    if new in runs.TERMINAL_STATES and decisions is not None:
        d = tables.decisions
        own = (d.c.run_id == run_id, d.c.state == "open", d.c.category.not_in(runs.OUTLIVING_DECISION_CATEGORIES))
        closed = await conn.execute(update(d).values(state=decisions).where(*own).returning(d.c.id))
        if closed.first() is not None:  # the channels that sent their messages edit them (notifications.queue_edits)
            await bus.soon(jobs.DELIVER_NOTIFICATIONS, conn)
    if new not in runs.HELD_STATES:  # no worker holds it now: the hub takes back what it leased the run
        from evo_agents.hub.server import (
            lease_ending,  # its routes read runs through the routes that import this module
        )

        await lease_ending.end_leases(conn, run_id=run_id, by=f"run-{new}")
    await browser_holds.follow(conn, run_id, new)
    await notify_events(conn, run_id)
    if not recorded:
        return None
    return await record_move(conn, run_id, old, new, reason=reason, token_id=token_id)


async def infer_failure_cause(conn: AsyncConnection, run_id: int, error: str | None) -> str:
    """Give failed run ``run_id``, whose row the caller holds locked and which carries no failure_cause (its worker
    sent none, or the hub ended it), the one ``review.run_cause`` reads in its ``error`` (the way the Curator's figures
    count it), and write a ``system`` event saying the cause is a guess, so triage knows how far to trust it."""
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


# The plan


@dataclass(frozen=True)
class RunStep:
    """What a plan write needs to know of a run."""

    run_id: int
    project: str
    plan_id: str | None  # None for a review run, which works on no plan
    step_key: str | None  # None for a plan run, whose writes name the step they are for
    dispatcher_id: int
    dispatcher: str
    worker: str | None
    runtime: str
    attempt: int
    max_attempts: int
    repo: str | None  # None for a plan run
    branch: str | None
    commit_sha: str | None
    diffstat: dict | None
    verify: list | None
    evidence: str | None
    error: str | None
    kind: str = "step"
    repos: list | None = None  # a plan run's repos, each {"repo", "branch"}
    project_id: int | None = None
    failure_cause: str | None = None  # why it failed, as its worker reported it
    proofs: list | None = None  # the proof of each criterion its step names, as a run of one step reported them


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
    """The hub's next number in the log of run ``run_id``, whose row the caller holds locked, counted on the run."""
    r = tables.runs
    stmt = update(r).values(event_seq=r.c.event_seq + 1).where(r.c.id == run_id).returning(r.c.event_seq)
    return (await conn.execute(stmt)).scalar_one()


async def write_event(conn: AsyncConnection, run_id: int, body: dict) -> int:
    """Write a ``system`` event of the hub's own into the log of run ``run_id``, whose row the caller holds locked,
    and wake its streams; its seq. Like the ``state`` events, it is written past the run's limit of events."""
    seq = await next_seq(conn, run_id)
    await _insert_event(conn, run_id, seq, "system", body)
    await notify_events(conn, run_id)
    return seq


async def write_state(conn: AsyncConnection, run_id: int, old: str, new: str, actor: str, reason: str) -> int:
    """Write the ``state`` event of a move that ``move_run`` does not make (a local run's, which no table of moves
    governs) into the log of run ``run_id``, whose row the caller holds locked, and wake its streams; its seq."""
    seq = await next_seq(conn, run_id)
    await _insert_event(conn, run_id, seq, "state", {"from": old, "to": new, "actor": actor, "reason": reason})
    await notify_events(conn, run_id)
    return seq


def _note(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_NOTE_CHARS else text[: MAX_NOTE_CHARS - 3] + "..."


def evidence(found: RunStep, summary: str | None = None) -> str:
    """The evidence a run gives its step: the run, the commit and its diffstat, each verify command with its exit
    code, and the agent's summary, within MAX_EVIDENCE_BYTES."""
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
    """A function from the step as the plan holds it to the keys the move sets on it (None: leave the step alone),
    or None when the move means nothing for the plan."""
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
    """The keys a plan run's report of step ``found.step_key`` sets on it: ``in_progress`` with the note a run of one
    step sets when it starts, ``pending`` with a note that the run handed it back, or ``done`` with ``done_at``; and the
    evidence (``evidence``, the agent's ``summary`` last) when the step is done or the report carries evidence."""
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
    """The plan as held, without a lock: the revision the write is made against."""
    return await plan_service.held(conn, access, plan_id)


class _Skipped(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class StepNotWritten(Exception):
    """A strict ``write_step`` could not write the step: ``status`` and ``message`` are the HTTP answer."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def _patched_step(conn: AsyncConnection, access, actor: Principal, found: RunStep, updates_for, where: dict):
    """Set on the run's step what ``updates_for`` gives for it, trying again on a revision conflict up to PLAN_TRIES
    times; the new revision, or None when nothing was written. Raises _Skipped when the plan has no such step to set."""
    plan_id = found.plan_id
    if plan_id is None:  # a run of no plan (a browser login session, a chat): no step to write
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
            # A savepoint per try: a conflict rolls it back, which frees the plan's row for the other
            # writer until the next try reads the plan again.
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
    """Queue, in the write's transaction, the job that records as passed each criterion of a use case that a criterion
    of the step done names, with the output or URL that proves it (``proofs.use_case_results`` of ``done``: the plan,
    the step and its proofs), the run as its recorder (``srs.service.acceptance.record_step_proofs``)."""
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
    """Set on the run's step what ``updates_for`` gives for it, as the dispatcher, in a savepoint of the caller's
    transaction; the new revision, or None when nothing was written. A write the plan refuses is logged and skipped,
    or, when ``strict``, raised as StepNotWritten (an HTTPException ``updates_for`` raises goes up as it is)."""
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
    """Open the triage thread of a failed run and send the owner the notice its end calls for
    (``notifications.service.run_notices``)."""
    from evo_agents.hub.server.notifications.service import (
        run_notices,  # it reads runs through the routes that import this module
    )

    await run_notices.run_ended(conn, found, old, new, reason=reason)


async def record_move(
    conn: AsyncConnection, run_id: int, old: str, new: str, *, reason: str, token_id: int | None = None
) -> int | None:
    """Record in the plan what moving run ``run_id`` from ``old`` to ``new`` means for its step, or for the steps a
    plan run left in progress."""
    found = await run_step(conn, run_id)
    if found.kind == "review":
        # imported here: it reads runs through the routes that import this module
        from evo_agents.hub.server.curator.service import review_inbox

        await review_inbox.review_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "judge":
        from evo_agents.hub.server.changes.service import (
            shift as change_shift,  # it reads runs through the routes that import this module
        )

        await change_shift.judge_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "replay":
        # it reads runs through the routes that import this module
        from evo_agents.hub.server.replays import service as replays

        await replays.replay_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "probe":  # it writes no step: its sessions reach the hub through its own route
        from evo_agents.hub.server.probes.service import (
            runs as probe_runs,
        )  # it reads runs through the routes that import this module

        await probe_runs.probe_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "evolve":  # it writes no step: its candidates and its end reach the hub through its own routes
        # it reads runs through the routes that import this module
        from evo_agents.hub.server.evolve.service import runs as evolve_runs

        await evolve_runs.evolve_ended(conn, found, new, reason=reason)
        return None
    if found.kind == "history":  # it writes no step: its facets reach the hub through its own routes
        from evo_agents.hub.server.history.service import (
            runs as history,
        )  # it reads runs through the routes that import this module

        await history.history_ended(conn, found, new, reason=reason)
        return None
    if found.kind == "author":  # it writes no step: the plan it authors reaches the hub through the run's own command
        await run_ended(conn, found, old, new, reason=reason)
        return None
    if found.kind == "chat":  # it writes no step: its agent's reactions and replies are in its chat
        from evo_agents.hub.server.chats.service.runs import (
            chat_run_moved,  # it queues runs through the routes that import this
        )

        await chat_run_moved(conn, run_id, new, old)
        return None
    if found.kind == "task":  # it writes no step: its plugin gets the event task.result when it ends
        from evo_agents.hub.server.runs.service.task_dispatch import task_run_ended

        await task_run_ended(conn, run_id, new, old)
        return None
    if found.kind == "question":  # it writes no step: its plugin gets the event agent.answer when it ends
        from evo_agents.hub.server.question_dispatch import question_run_ended  # it queues runs through the routes too

        await question_run_ended(conn, run_id, new)
        return None
    if found.kind == "release":  # it writes no step: its end moves its release cycle on
        from evo_agents.hub.server.releases.service.claims import (
            release_run_moved,  # it reads runs through the routes too
        )

        await release_run_moved(conn, run_id, new, reason=reason)
        return None
    if found.kind == "plan":
        revision = await release_plan_steps(conn, found, new, reason=reason, token_id=token_id)
        await run_ended(conn, found, old, new, reason=reason)
        from evo_agents.hub.server.changes.service import (
            shift as change_shift,  # it reads runs through the routes that import this module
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
    """When plan run ``found`` ends ``failed`` or ``cancelled``, or ``done`` because its owner chose an option of a
    decision that ends it (``finish_requested_at``, ``decisions.service.resume.end_by_answer``), set back to
    ``pending`` each step it reported (it, or an earlier attempt or parked run it went on from) that is still
    ``in_progress``, with the note a run of one step leaves; the last revision written, or None. Any other move writes
    nothing."""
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


async def _owner_ended(conn: AsyncConnection, run_id: int) -> bool:
    """Whether the owner of run ``run_id`` asked it to finish (``finish_requested_at``)."""
    r = tables.runs
    return bool(await conn.scalar(select(r.c.finish_requested_at.is_not(None)).where(r.c.id == run_id)))


def _natural(key: str) -> tuple:
    """Step keys in the order people number them: 2 before 10, numbers before names."""
    return (0, int(key), "") if key.isascii() and key.isdigit() else (1, 0, key)


def _reported_steps(run_id: int):
    """The steps a plan run reported, its earlier attempts and the parked runs it went on from included, in no
    order: a recursive CTE walks parent_run_id and resume_of_run_id (UNION, so a cycle ends), and the ``system``
    events of the chain whose body holds a ``step_report`` object with a string ``step`` name them."""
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
    """The steps plan run ``run_id`` reported, it or an earlier attempt or parked run it went on from, in the order
    people number them."""
    keys = (await conn.execute(_reported_steps(run_id))).scalars().all()
    return sorted(keys, key=_natural)
