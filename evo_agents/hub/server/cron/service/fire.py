"""Firing due cron jobs each minute, with catch-up, busy and breaker rules (``docs/hub.md``, Cron jobs)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chats, command_runs, cron
from evo_agents.hub.curator import core as curator
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.agents.repository.tasking import project_role
from evo_agents.hub.server.chats.models.runs import Hand
from evo_agents.hub.server.chats.repository.store import insert_mentions
from evo_agents.hub.server.chats.service.access import chat_access
from evo_agents.hub.server.chats.service.direct import direct_chat
from evo_agents.hub.server.chats.service.messages import resolve_mentions
from evo_agents.hub.server.chats.service.posting import insert_message
from evo_agents.hub.server.chats.service.runs import hand_mentions, hub_reply
from evo_agents.hub.server.command_dispatch import command_workers, queue_command_run
from evo_agents.hub.server.cron.repository import core as store
from evo_agents.hub.server.cron.repository import store as cron_store
from evo_agents.hub.server.cron.service.offers import NO_REPLY_HINT
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.orgs.repository.chart import ended_refusal
from evo_agents.hub.server.profile_store import by_id
from evo_agents.hub.server.runs.models import PlanRunDispatch
from evo_agents.hub.server.runs.service.dispatch import NO_PENDING, queue_plan_run
from evo_agents.hub.server.runs.service.views import plan_activity
from evo_agents.hub.server.security import MACHINE, Principal, holds
from evo_agents.hub.server.systems.service import traces as system_traces

log = logging.getLogger(__name__)

CATCH_UP = timedelta(minutes=60)
LOOK_BACK = timedelta(days=1)
MAX_MISSED = 100
BREAKER_FAILURES = 3
PAUSED_NOTICE = "cron_paused"
MISSED_NOTICE = "cron_missed"
VIA = "machine"
MISSED = "the hub was not firing jobs at this minute, and a later one is due or it is past the catch-up window"


@dataclass
class Outcome:
    outcome: str
    reason: str | None = None
    run_id: int | None = None
    pause: str | None = None


def _owner(job: cron_store.Job) -> Principal:
    return Principal(job.owner_id, job.owner, False, None, MACHINE, "")  # type: ignore[arg-type]


async def cron_pass(engine: AsyncEngine, *, now: datetime | None = None) -> dict:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    async with engine.connect() as conn:
        ids = await cron_store.live_ids(conn)
    counts: dict[str, int] = {}
    for job_id in ids:
        try:
            async with engine.begin() as conn:
                done = await _job_pass(conn, job_id, now)
        except Exception:
            log.exception("cron job could not be fired", extra={"cron_job_id": job_id})
            done = ["error"]
        for outcome in done:
            counts[outcome] = counts.get(outcome, 0) + 1
    return counts


async def _job_pass(conn: AsyncConnection, job_id: int, now: datetime) -> list[str]:
    job = await cron_store.held(conn, job_id)
    if job is None or job.paused_at is not None:
        return []
    done: list[str] = ["missed"] * await _due(conn, job, now)
    tripped = await _breaker(conn, job)
    if tripped is not None:
        await _pause(conn, job, tripped)
        done.append("paused")
    pending = await cron_store.pending_fires(conn, job.id)
    paused = tripped
    for fire in pending:
        if paused is not None:
            outcome = Outcome("refused", f"the job is paused: {paused}")
        else:
            outcome = await _fire(conn, job, fire)
            if outcome.pause is not None:
                paused = outcome.pause
                await _pause(conn, job, paused)
                done.append("paused")
        await cron_store.settle_fire(conn, fire["id"], outcome.outcome, outcome.reason, outcome.run_id)
        done.append(outcome.outcome)
        log.info(
            "cron job fired",
            extra={
                "cron_job_id": job.id,
                "outcome": outcome.outcome,
                "run_id": outcome.run_id,
                "manual": fire["manual"],
            },
        )
    return done


async def _due(conn: AsyncConnection, job: cron_store.Job, now: datetime) -> int:
    minute = now.replace(second=0, microsecond=0)
    last = await cron_store.last_scheduled(conn, job.id)
    since = max(at for at in (last, job.created_at, job.resumed_at, minute - LOOK_BACK) if at is not None)
    due = cron.fires_between(job.cron, job.timezone, since, minute)
    latest = due[-1] if due and due[-1] > minute - CATCH_UP else None
    missed = 0
    for at in [at for at in due if at != latest][-MAX_MISSED:]:
        fire = await cron_store.add_fire(conn, job.id, at)
        if fire is not None:
            await cron_store.settle_fire(conn, fire["id"], "missed", MISSED)
            missed += 1
    if missed:
        await _missed_notice(conn, job, missed)
    if latest is not None:
        await cron_store.add_fire(conn, job.id, latest)
    return missed


async def _missed_notice(conn: AsyncConnection, job: cron_store.Job, missed: int) -> None:
    fires = "fire" if missed == 1 else "fires"
    await NOTIFIER.notify(
        conn,
        user_id=job.owner_id,
        kind="notice",
        notice_kind=MISSED_NOTICE,
        project_id=job.project_id,
        title=f"Cron job {job.name} of {job.project} missed {missed} {fires}",
        body=f"The hub recorded {missed} {fires} of cron job {job.name} missed: {MISSED}.",
        details={"project": job.project, "cron_job": job.name, "missed": missed},
    )


async def _owner_refusal(conn: AsyncConnection, job: cron_store.Job) -> str | None:
    role = await project_role(conn, job.owner_id, job.project_id)
    if not holds(role, "writer"):
        return f"its owner {job.owner} is no longer a writer of project {job.project}"
    return await ended_refusal(conn, job.owner_id, job.owner, what=f"cron job {job.name}")


async def _busy(conn: AsyncConnection, job: cron_store.Job) -> str | None:
    active = await store.active_run(conn, job.id)
    if active is not None:
        return f"run #{active.id} of the job's last fire is {active.state}"
    if job.kind == "plan" and job.plan_id is not None:
        activity = await plan_activity(conn, job.project_id, job.plan_id)
        if activity.plan_run is not None:
            return f"plan {job.plan_id} has plan run #{activity.plan_run.id}, {activity.plan_run.state}"
        if activity.steps:
            step = min(activity.steps.values(), key=lambda run: run.id)
            return f"plan {job.plan_id} has run #{step.id} of a step, {step.state}"
    return None


async def _fire(conn: AsyncConnection, job: cron_store.Job, fire: dict) -> Outcome:
    refusal = await _owner_refusal(conn, job)
    if refusal is not None:
        return Outcome("refused", refusal, pause=refusal)
    busy = await _busy(conn, job)
    if busy is not None:
        return Outcome("busy", busy)
    try:
        async with conn.begin_nested():
            return await START[job.kind](conn, job)
    except HTTPException as exc:
        detail = str(exc.detail)
        pause = detail if job.kind == "plan" and NO_PENDING in detail else None
        return Outcome("refused", detail, pause=pause)
    except ValueError as exc:
        return Outcome("refused", str(exc))


async def _agent(conn: AsyncConnection, job: cron_store.Job) -> Outcome:
    profile = None if job.profile_id is None else await by_id(conn, job.profile_id)
    if profile is None or profile.deleted_at is not None:
        return Outcome("refused", f"the job's agent @{job.agent or '?'} is gone")
    owner = _owner(job)
    chat_id = job.chat_id if job.chat_id is not None else (await direct_chat(conn, owner, profile.handle))[0]
    chat = await chat_access(conn, owner, chat_id)
    text = runs.clip(f"Cron job {job.name} of {job.owner}:\n\n{job.prompt or ''}", chats.MAX_MESSAGE_BYTES - 400)
    text = f"{text}\n\n{NO_REPLY_HINT}"
    body = f"{text}\n\n@{profile.handle}"
    message_id, _ = await insert_message(conn, chat, body, thread_root_id=None)
    kept, _, _ = await resolve_mentions(conn, chat, owner, [profile.handle])
    hand = Hand(chat, message_id, message_id, profile, owner.user_id, owner.login, VIA, 1, "the hub", body)
    refusals = await hand_mentions(conn, hand, kept)
    await insert_mentions(conn, message_id, kept)
    refusals += [mention["refusal"] for mention in kept if mention["refusal"] and mention["refusal"] not in refusals]
    if refusals:
        await hub_reply(conn, chat.chat_id, message_id, "\n".join(refusals))
    run_id = next((mention.get("run_id") for mention in kept if mention.get("run_id")), None)
    if run_id is None:
        return Outcome("refused", "\n".join(refusals) or f"@{profile.handle} took no work")
    await system_traces.join(conn, run_id, opened_by=owner.user_id)
    await store.mark_run(conn, run_id, job.id)
    return Outcome("started", run_id=run_id)


async def _plan(conn: AsyncConnection, job: cron_store.Job) -> Outcome:
    body = PlanRunDispatch(plan_id=job.plan_id or "")  # pyright: ignore[reportCallIssue]
    run_id = await queue_plan_run(conn, _owner(job), job.project, body, cron_job_id=job.id)
    return Outcome("started", run_id=run_id)


async def _command(conn: AsyncConnection, job: cron_store.Job) -> Outcome:
    if not await command_workers(conn, job.project_id, job.owner_id, VIA):
        return Outcome(
            "refused",
            f"no worker of {job.owner}'s serves project {job.project} and runs command runs: start one with "
            "`evo-agents worker start`, on a release that runs them",
        )
    run_id = await queue_command_run(
        conn,
        project_id=job.project_id,
        owner_id=job.owner_id,
        command=job.command or "",
        repo=job.repo,
        timeout_min=max(command_runs.MIN_TIMEOUT_MINUTES, job.timeout_minutes or 30),
        via=VIA,
        title=command_runs.title_of(job.name, job.command or ""),
        cron_job_id=job.id,
    )
    return Outcome("started", run_id=run_id)


START = {"agent": _agent, "plan": _plan, "command": _command}


async def _breaker(conn: AsyncConnection, job: cron_store.Job) -> str | None:
    ended = [
        row
        for row in await store.ended_runs(conn, job.id, job.resumed_at or job.created_at)
        if not (row.state == "failed" and curator.breaks_nothing(row.failure_cause))
    ][:BREAKER_FAILURES]
    if len(ended) < BREAKER_FAILURES or any(row.state != "failed" for row in ended):
        return None
    named = ", ".join(f"#{row.id}" for row in reversed(ended))
    return (
        f"its last {BREAKER_FAILURES} runs failed in a row ({named}); resume it with `evo-agents hub cron resume` once "
        "the cause is fixed"
    )


async def _pause(conn: AsyncConnection, job: cron_store.Job, reason: str) -> None:
    await cron_store.pause(conn, job.id, None, reason)
    await NOTIFIER.notify(
        conn,
        user_id=job.owner_id,
        kind="notice",
        notice_kind=PAUSED_NOTICE,
        project_id=job.project_id,
        title=f"Cron job {job.name} of {job.project} paused",
        body=f"The hub paused cron job {job.name}: {reason}.",
        details={"project": job.project, "cron_job": job.name},
    )
