"""The waits of plan and chat runs' agents (``evo_agents.hub.server.runs.routes.run_waits`` has the protocol): asking one, and the hub's
answer when its time or its event comes, each transaction opened with UnitOfWork."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import chat_runs, hub_events
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import workflow_waits
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.decisions.models import Decision, OptionIn
from evo_agents.hub.server.decisions.service.asks import store_decision
from evo_agents.hub.server.decisions.service.resume import lock_run_of, resume_parked
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.runs.models.run_waits import (
    MAX_REASON_CHARS,
    MAX_WAIT,
    OPTIONS,
    PAYLOAD_IN_MESSAGE,
    WaitAsk,
    WaitIn,
)
from evo_agents.hub.server.runs.repository import run_waits as repository
from evo_agents.hub.server.runs.repository.retry import next_attempt
from evo_agents.hub.server.runs.service import networks as run_networks
from evo_agents.hub.server.runs.service.plan_runs import held_plan_run
from evo_agents.hub.server.runs.service.state import move_run, notify_queued, write_event
from evo_agents.hub.server.runs.service.views import lock_plan
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.runs.routes.run_waits")


def wake_time(body: WaitIn, now: datetime) -> datetime:
    """When a wait asked at ``now`` wakes at the latest: ``until``, or MAX_WAIT from now; 422 for a time past or past
    MAX_WAIT."""
    if body.until is None:
        return now + MAX_WAIT
    until = body.until.astimezone(UTC)
    if until <= now:
        raise HTTPException(422, f"until {until:%Y-%m-%dT%H:%M:%SZ} is past: a wait wakes at a time to come")
    if until > now + MAX_WAIT:
        latest = now + MAX_WAIT
        raise HTTPException(
            422,
            f"until is at most {runs.MAX_WAIT_DAYS} days ahead ({latest:%Y-%m-%dT%H:%MZ}): wait that long, and wait "
            "again when it wakes",
        )
    return until


def _context(project: str, wake_at: datetime, body: WaitIn) -> str:
    """The context of a wait: what the run waits for, and what an answer of the person asked does."""
    lines = ["## What the run waits for", ""]
    if body.network is not None:
        hours = runs.NETWORK_HANDOVER_SECONDS // 3600
        lines.append(f"- Network {body.network} of project {project}, reached again by the run's worker.")
        lines.append(
            f"- Past {hours} hour{'s' if hours != 1 else ''} without it, another ready node of the run's pool that "
            "reaches it takes the work over: this run is cancelled (network_unreachable) and the rest queued again."
        )
        lines.append(f"- At the latest, its time: {wake_at:%Y-%m-%d %H:%M} UTC.")
    elif body.on is not None:
        contains = f" whose payload contains `{json.dumps(body.contains, ensure_ascii=False)}`" if body.contains else ""
        lines.append(f"- An event `{body.on}` of project {project}{contains}.")
        lines.append(f"- At the latest, its time: {wake_at:%Y-%m-%d %H:%M} UTC.")
    else:
        lines.append(f"- Its time: {wake_at:%Y-%m-%d %H:%M} UTC.")
    lines += [
        "",
        "The hub answers this wait when the first of them comes, and the agent goes on in its session. Nobody needs to "
        "answer it; Go on now wakes the run sooner, and Stop waiting has it go on without what it waits for.",
    ]
    return "\n".join(lines)


def _ask(project: str, wake_at: datetime, body: WaitIn) -> WaitAsk:
    return WaitAsk(
        category=runs.WAIT_DECISION_CATEGORY,
        question=body.reason.strip(),
        context=_context(project, wake_at, body),
        options=[OptionIn(key=key, label=label, description=text) for key, label, text in OPTIONS],
        step_key=body.step_key,
    )


WAIT_KINDS = ("plan", "chat")  # the kinds of run whose agent waits (``runner.traits.Kind.waits`` of the worker)
CHECKS = {  # the event kinds the hub reads from GitHub, and what checks a wait on one in the route
    hub_events.WORKFLOW_RUN: workflow_waits.checked,
    hub_events.PULL_REQUEST: workflow_waits.checked_pull,
}


async def _within_limits(conn: AsyncConnection, run_id: int, row) -> None:
    """409 when one more wait of chat run ``run_id`` would pass the open waits of its thread
    (``chat_runs.MAX_THREAD_WAITS``) or of the person who dispatched it (``chat_runs.MAX_PERSON_WAITS``)."""
    thread, own = await repository.open_chat_waits(conn, run_id, row.dispatched_by)
    if thread >= chat_runs.MAX_THREAD_WAITS:
        raise HTTPException(
            409,
            f"this thread has {thread} open waits, the most it holds: stop one (Cancel wait in the thread) or reply "
            "in the thread rather than wait",
        )
    if own >= chat_runs.MAX_PERSON_WAITS:
        raise HTTPException(
            409,
            f"the chat runs of {row.login} have {own} open waits, the most they hold: stop one, or reply in the thread "
            "rather than wait",
        )


async def wait(engine: AsyncEngine, github_app, user: Principal, run_id: int, body: WaitIn) -> Decision:
    """Wait, in a plan or chat run the worker of ``user`` holds, for a time or an event of the hub: a decision of
    category wait the hub answers when either comes. ``github_app`` reads a workflow run or a pull request a wait
    names. A chat run waits within the limits of its thread and its person (``_within_limits``)."""
    wake_at = wake_time(body, datetime.now(UTC))
    check = CHECKS.get(body.on or "")
    if check is not None:  # a run or a pull request the hub can read, on a GitHub repo of the project
        async with UnitOfWork(engine) as conn:
            _, row = await held_plan_run(conn, user, run_id, kinds=WAIT_KINDS)
            repos = await workflow_waits.github_repos(conn, row.project_id)
        body.contains = await check(github_app, repos, body.contains)
    async with UnitOfWork(engine) as conn:
        _, row = await held_plan_run(conn, user, run_id, lock=True, kinds=WAIT_KINDS)
        if row.kind == "chat":
            await _within_limits(conn, run_id, row)
        wake: dict = {"wake_at": wake_at, "wake_on": None}
        if body.network is not None:
            wake["wake_on"] = await _network_wake(conn, row, body.network)
        elif body.on is not None:
            after = await repository.last_event(conn, row.project_id)
            wake["wake_on"] = {"kind": body.on, "contains": body.contains, "after": after}
        view = await store_decision(conn, run_id, row, _ask(row.name, wake_at, body), wake=wake)
    log.info("wait asked", extra={"run_id": run_id, "decision_id": view.id, "on": body.on})
    return view


async def _network_wake(conn: AsyncConnection, row, name: str) -> dict:
    """The wake_on of a wait of run ``row`` (``held_row``) for network ``name``: the network and the run's worker; 422
    for a network the project lacks, 409 for a run of no worker (the hub runtime's)."""
    if name not in await run_networks.known(conn, row.project_id):
        raise HTTPException(
            422,
            f"project {row.name} has no network {name}: see `evo-agents hub project network list --project {row.name}`",
        )
    if row.worker_id is None:
        raise HTTPException(409, "a run of no worker waits for no network: wait for a time or an event instead")
    return {"kind": runs.NETWORK_WAIT, "network": name, "worker_id": row.worker_id}


async def hub_wait(conn: AsyncConnection, run_id: int, row, reason: str, wake_at: datetime) -> Decision:
    """A wait the hub opens itself for run ``run_id``, whose row (``held_row``) the caller holds locked: one that wakes
    at ``wake_at``, on no event, with ``reason`` as its question, as the agent's own wait would be
    (``rate_limits``: a run whose account hit its usage limit waits for an account). A chat run's wait counts toward
    the limits of its thread and its person (409 past them, as ``store_decision`` is past MAX_OPEN_DECISIONS)."""
    if row.kind == "chat":
        await _within_limits(conn, run_id, row)
    body = WaitIn(reason=runs.clip(reason, MAX_REASON_CHARS), until=wake_at, on=None, step_key=None)
    view = await store_decision(
        conn, run_id, row, _ask(row.name, wake_at, body), wake={"wake_at": wake_at, "wake_on": None}
    )
    log.info("wait opened by the hub", extra={"run_id": run_id, "decision_id": view.id})
    return view


# Waking


def woke_message(decision_id: int, reason: str, *, time: datetime | None = None, event=None) -> str:
    """The inbox message that wakes the agent of a wait, which is the wait's answer_text too: the time or the event
    that came, with the event's payload, and what it waited for, within MAX_ANSWER_BYTES."""
    if event is not None:
        payload = runs.clip(json.dumps(event.payload, ensure_ascii=False, sort_keys=True), PAYLOAD_IN_MESSAGE)
        came = (
            f"Decision #{decision_id} (wait) woke: event {event.kind} #{event.id} of the project came at "
            f"{event.created_at:%Y-%m-%dT%H:%M:%SZ}, with the payload {payload}."
        )
    else:
        came = f"Decision #{decision_id} (wait) woke: its time came ({time:%Y-%m-%dT%H:%M:%SZ})."
    lines = [
        came,
        f"It waited for: {NOTIFIER.one_line(reason, 500)}",
        *([workflow_waits.WOKE_HINT] if event is not None and event.kind == hub_events.WORKFLOW_RUN else []),
        *([workflow_waits.PULL_WOKE_HINT] if event is not None and event.kind == hub_events.PULL_REQUEST else []),
        "Check on the hub that what you waited for is there before you rely on it, and wait again with `evo-agents "
        "worker wait` when it is not.",
    ]
    return runs.clip("\n".join(lines), runs.MAX_ANSWER_BYTES)


async def wake(conn: AsyncConnection, decision_id: int, project_id: int, plan_id: str | None, text: str) -> int | None:
    """Answer wait ``decision_id`` as the hub with ``text``, in the caller's transaction, under the locks an answer
    takes: the message goes to its run's inbox, or to the inbox of the run that resumes it when it is parked; that
    run's id, or None when the wait is no longer open or its run takes no answer. The inbox takes ``text`` whole, up to
    MAX_INBOX_BYTES (an asked agent's answer); the decision keeps it within MAX_ANSWER_BYTES."""
    run_id, run_state, _ = await lock_run_of(conn, project_id, plan_id, decision_id)
    state = await repository.locked_state(conn, decision_id)
    if state != "open" or (run_state != "parked" and run_state not in runs.MESSAGE_STATES):
        return None
    text = runs.clip(text, runs.MAX_INBOX_BYTES)
    await repository.answer(conn, decision_id, runs.clip(text, runs.MAX_ANSWER_BYTES))
    inbox_run = run_id
    if run_state == "parked":
        inbox_run = await resume_parked(conn, None, run_id, f"as its wait #{decision_id} woke", woken_by=text)
    await repository.to_inbox(conn, inbox_run, text, decision_id)
    await write_event(conn, inbox_run, {"text": text, "decision": {"id": decision_id, "category": "wait"}})
    return inbox_run


async def wake_waits(engine: AsyncEngine, batch: int) -> int:
    """Answer every open wait, at most ``batch``, whose event or time came, each in a transaction of its own; how many
    woke."""
    async with UnitOfWork(engine) as conn:
        waits = await repository.open_waits(conn, batch)
    woken = 0
    for row in waits:
        async with UnitOfWork(engine) as conn:
            on_event = row.wake_on is not None and row.wake_on.get("kind") != runs.NETWORK_WAIT
            event = await repository.event_for(conn, row.project_id, row.wake_on) if on_event else None
            if event is None and not row.due:
                continue
            text = woke_message(row.id, row.question, time=row.wake_at, event=event)
            inbox_run = await wake(conn, row.id, row.project_id, row.plan_id, text)
        if inbox_run is not None:
            woken += 1
            log.info("wait woke", extra={"decision_id": row.id, "run_id": inbox_run, "event": bool(event)})
    return woken


# A wait for a network


def network_woke_message(decision_id: int, reason: str, name: str, worker: str) -> str:
    """The inbox message that wakes the agent of a wait for network ``name``, which worker ``worker`` reaches again."""
    lines = [
        f"Decision #{decision_id} (wait) woke: worker {worker} reaches network {name} again (its daemon's latest probe "
        "of every target of it is green).",
        f"It waited for: {NOTIFIER.one_line(reason, 500)}",
        f"Go on with the work that needed {name}; when a host of it is unreachable again, wait again with "
        f"`evo-agents worker wait --network {name}`.",
    ]
    return runs.clip("\n".join(lines), runs.MAX_ANSWER_BYTES)


def _handover_text(decision_id: int, name: str, worker: str, nodes: list[str]) -> str:
    return (
        f"Decision #{decision_id} (wait) ended: worker {worker} did not reach network {name} for "
        f"{runs.NETWORK_HANDOVER_SECONDS // 60} minutes while {', '.join(nodes)} did, so the run was cancelled "
        f"({runs.NETWORK_UNREACHABLE}) and its remaining work queued again for a node that reaches it."
    )


async def _hand_over(conn: AsyncConnection, row, name: str, nodes: list[str]) -> int | None:
    """End the parked run of network wait ``row`` (``repository.open_network_waits``) cancelled, as
    network_unreachable, and queue the next attempt of it, unpinned and with its selector, which a node of ``nodes``
    reaching ``name`` takes; the new run's id, or None when the wait or its run moved meanwhile."""
    run_id, run_state, _ = await lock_run_of(conn, row.project_id, row.plan_id, row.id)
    if await repository.locked_state(conn, row.id) != "open" or run_state != "parked":
        return None
    await repository.answer(conn, row.id, _handover_text(row.id, name, row.worker, nodes))
    await move_run(
        conn,
        run_id,
        "parked",
        "cancelled",
        "reaper",
        reason=f"its worker {row.worker} did not reach network {name} for an hour, and {', '.join(nodes)} does",
        columns={"cancel_reason": runs.NETWORK_UNREACHABLE},
    )
    new_id = (await conn.execute(next_attempt(run_id))).scalar_one()
    await repository.unpin(conn, new_id)
    shown = f"takes over the work of run #{run_id}, whose worker {row.worker} lost network {name}"
    await write_event(conn, new_id, {"text": shown})
    await notify_queued(conn, new_id)
    return new_id


async def _tell_unreached(conn: AsyncConnection, row, name: str) -> None:
    """Tell the dispatcher of the run of network wait ``row`` once that no ready node of its pool reaches ``name``,
    so the run keeps waiting."""
    if not await repository.mark_notified(conn, row.id):
        return
    label = run_networks.label(name)
    await NOTIFIER.notify(
        conn,
        user_id=row.dispatched_by,
        kind="notice",
        notice_kind=run_networks.NETWORK_NOTICE,
        project_id=row.project_id,
        run_id=row.run_id,
        title=f"Run #{row.run_id} waits for network {name}, which no ready node reaches",
        body=(
            f"Run #{row.run_id} waits for network {name} ({label}): its worker {row.worker} has not reached it for "
            f"{runs.NETWORK_HANDOVER_SECONDS // 60} minutes and no other ready node of its pool reaches it, so it "
            "keeps waiting. It goes on once a node reaches it; see `evo-agents worker list`."
        ),
        details={"network": name, "run_id": row.run_id, "wait": row.id},
    )


async def wake_network_waits(engine: AsyncEngine, batch: int, now: datetime | None = None) -> int:
    """Each open wait for a network, at most ``batch``, each in a transaction of its own: woken when its worker
    reaches the network again in a probe made after the wait was asked; past NETWORK_HANDOVER_SECONDS with its run
    parked, handed over to another ready node of the run's pool that reaches it (``_hand_over``), or, with none, its
    dispatcher told once (``_tell_unreached``). How many woke or were handed over."""
    now = now or datetime.now(UTC)
    async with UnitOfWork(engine) as conn:
        waits = await repository.open_network_waits(conn, batch)
    moved = 0
    for row in waits:
        name = str(row.wake_on.get("network"))
        async with UnitOfWork(engine) as conn:
            if run_networks.reached(row.networks, name, row.asked_at, now):
                text = network_woke_message(row.id, row.question, name, row.worker)
                done = await wake(conn, row.id, row.project_id, row.plan_id, text) is not None
            elif row.run_state != "parked" or (now - row.asked_at).total_seconds() < runs.NETWORK_HANDOVER_SECONDS:
                continue
            else:
                found = await run_networks.reaching(conn, row.profile_id, [run_networks.label(name)])
                nodes = [node for node in found.get(name, []) if node != row.worker]
                if not nodes:
                    await _tell_unreached(conn, row, name)
                    continue
                done = await _hand_over(conn, row, name, nodes) is not None
        if done:
            moved += 1
            log.info("network wait moved", extra={"decision_id": row.id, "run_id": row.run_id, "network": name})
    return moved


async def resume_answered(engine: AsyncEngine, batch: int) -> int:
    """Resume every parked run, at most ``batch``, with no open decision and a message of its inbox no worker took
    (``run_waits`` says why), each in a transaction of its own under the locks an answer takes; how many resumed."""
    async with UnitOfWork(engine) as conn:
        parked = await repository.stranded_runs(conn, batch)
    resumed = 0
    for row in parked:
        async with UnitOfWork(engine) as conn:
            if row.plan_id is not None:
                await lock_plan(conn, row.project_id, row.plan_id)
            if not await repository.lock_stranded(conn, row.id):  # answered, resumed or ended meanwhile
                continue
            new_id = await resume_parked(conn, None, row.id, "as an answer it had not taken was in its inbox")
            await repository.move_untaken(conn, row.id, new_id)
        resumed += 1
        log.info("parked run resumed with its untaken answer", extra={"run_id": row.id, "new_run_id": new_id})
    return resumed
