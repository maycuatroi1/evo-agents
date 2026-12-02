"""A follow-up of a finished run: a message its owner sends to a plan, step or author run that ended done or failed
queues a run that goes on from it (resume_of_run_id), whose inbox takes the message.

The follow-up is reopened, pinned to the old run's worker to go on in its session and worktrees, while that worker
may still keep them: it ran the run, beats and is not revoked, the run left a session, and it ended at most
``runs.FOLLOW_UP_KEEP`` ago, the days a daemon keeps a run's worktrees. Otherwise it is fresh: on any fitting worker,
in a new session, its prompt opening with the old run's summary and evidence (``run_specs``). A reopened follow-up
whose worker stays offline goes fresh (``send_stranded_fresh``, which the reaper calls). The follow-up is refused when
there is nothing to go on from: the run failed before its agent started (``runs.PREFLIGHT_CAUSES``), it was lost or
cancelled, or a later run already goes on from it. Like a dispatch, a follow-up of a plan or a step waits for no run:
while the plan has an active plan run, or the step (or, for a plan run, any step) an active one, the answer is 409.

A done step stays done: the follow-up of its run reports with ``worker step`` as any run, and the hub never sets a
done step back (``runs.service.state.step_updates``). The table of moves (``runs.TRANSITIONS``) is the same: the old run stays
in its terminal state, and the new one starts queued.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.runs.models.run_events import FollowUp, FollowUpRefused
from evo_agents.hub.server.runs.repository import follow_ups as repository
from evo_agents.hub.server.runs.service.state import notify_queued, write_event
from evo_agents.hub.server.runs.service.views import busy, cancel_first, lock_plan, plan_activity, plan_busy, trace_busy

KEEP_DAYS = runs.FOLLOW_UP_KEEP.days


def follows_up(kind: str, state: str) -> bool:
    """Whether a message to a run of ``kind`` in ``state`` is a follow-up's to weigh, not one for its inbox. A cancelled
    run is not: the message is refused with the reason the run's kind gives (``run_events._check_messageable``)."""
    return kind in runs.FOLLOW_UP_KINDS and state in runs.FOLLOW_UP_STATES


def _refused(run_id: int, reason: str) -> FollowUpRefused:
    return FollowUpRefused(f"run {run_id} takes no follow-up: {reason}", reason)


async def _refuse_busy(conn: AsyncConnection, old, kind: str) -> None:
    """409 while a run of the old run's plan holds what its follow-up would: a plan run of the plan, a trace of a
    system that runs it, the step's run, or for a plan run, any step's."""
    await lock_plan(conn, old.project_id, old.plan_id)
    activity = await plan_activity(conn, old.project_id, old.plan_id)
    if activity.plan_run is not None:
        busy_now = plan_busy(old.plan_id, activity.plan_run)
        raise HTTPException(409, f"{busy_now}; no follow-up was queued: {cancel_first(activity.plan_run)}")
    if activity.trace is not None:
        raise HTTPException(409, f"{trace_busy(old.plan_id, activity.trace)}; no follow-up was queued")
    held = activity.steps if kind == "plan" else {k: v for k, v in activity.steps.items() if k == old.step_key}
    if held:
        key, active = min(held.items(), key=lambda item: item[1].id)
        raise HTTPException(
            409, f"step {key} of plan {old.plan_id} {busy(active)}; no follow-up was queued: {cancel_first(active)}"
        )


def _how(old) -> tuple[runs.FollowUp, str]:
    """(reopened or fresh, why) for the follow-up of ``old`` (``repository.finished_run``)."""
    if old.worker_id is None:
        return "fresh", "no worker ran it"
    if not old.session_id:
        return "fresh", "it left no agent session to go on in"
    if old.session_per_step:
        return "fresh", "it ran a session for each step, and the follow-up runs in one"
    if not old.recent:
        return "fresh", f"it ended more than {KEEP_DAYS} days ago, and its worker keeps a run's worktrees that long"
    if not old.worker_up:
        return "fresh", f"its worker {old.worker} is offline"
    return "reopened", f"its worker {old.worker} still keeps its session and worktrees"


async def follow_up(
    conn: AsyncConnection, run_id: int, kind: str, state: str
) -> tuple[int, FollowUp] | FollowUpRefused:
    """Queue the follow-up of run ``run_id`` of ``kind`` in terminal ``state``, whose row the caller holds locked:
    (the new run's id, how it goes on), or why it is refused. 409
    (HTTPException) while another run holds the plan or the step (``_refuse_busy``)."""
    if state not in runs.FOLLOW_UP_STATES:
        return _refused(run_id, f"it is {state}; rerun it instead")
    old = await repository.finished_run(conn, run_id)
    if old.failure_cause in runs.PREFLIGHT_CAUSES:
        return _refused(
            run_id, f"it failed before its agent started ({old.failure_cause}); fix that and rerun it instead"
        )
    later = await repository.gone_on_from(conn, run_id)
    if later is not None:
        return _refused(run_id, f"run #{later} goes on from it already; send the message to that run")
    if kind in ("plan", "step") and old.plan_id:
        await _refuse_busy(conn, old, kind)
    outcome, reason = _how(old)
    new_id = await repository.insert_follow_up(conn, run_id, outcome)
    await write_event(conn, run_id, {"text": f"Sent follow-up to run #{new_id}", "follow_up_run_id": new_id})
    shown = f"Follow-up of run #{run_id}, " + ("reopened: " if outcome == "reopened" else "fresh: ") + reason
    await write_event(conn, new_id, {"text": shown, "resume_of_run_id": run_id, "follow_up": outcome})
    await notify_queued(conn, new_id)
    worker = old.worker if outcome == "reopened" else None
    return new_id, FollowUp(outcome=outcome, reason=reason, of_run_id=run_id, worker=worker)


async def send_stranded_fresh(conn: AsyncConnection, batch: int) -> list[int]:
    """Send fresh at most ``batch`` queued reopened follow-ups whose pinned worker was revoked or stayed offline
    ``runs.FOLLOW_UP_OFFLINE`` (``repository.stranded_follow_ups``), each with an event that says why; their ids."""
    stranded = await repository.stranded_follow_ups(conn, batch)
    minutes = int(runs.FOLLOW_UP_OFFLINE.total_seconds() // 60)
    for run_id in stranded:
        await repository.send_fresh(conn, run_id)
        why = (
            f"Follow-up goes fresh: its worker was revoked or offline for {minutes} minutes, so any fitting worker "
            "starts it anew"
        )
        await write_event(conn, run_id, {"text": why, "follow_up": "fresh"})
        await notify_queued(conn, run_id)
    return stranded
