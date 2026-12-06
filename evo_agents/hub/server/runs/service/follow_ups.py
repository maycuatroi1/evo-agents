"""A follow-up of a finished run: a message to a plan, step or author run that ended done or failed queues a run that
goes on from it, reopened on its worker while that worker keeps the session, else fresh."""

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
    return kind in runs.FOLLOW_UP_KINDS and state in runs.FOLLOW_UP_STATES


def _refused(run_id: int, reason: str) -> FollowUpRefused:
    return FollowUpRefused(f"run {run_id} takes no follow-up: {reason}", reason)


async def _refuse_busy(conn: AsyncConnection, old, kind: str) -> None:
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
