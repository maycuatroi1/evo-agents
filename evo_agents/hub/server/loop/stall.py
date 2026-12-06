"""Triage at a work item's second failure and a decision of a person from its third."""

from __future__ import annotations

import logging
from collections import Counter

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql import literal

from evo_agents.hub import loop_jobs
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.loop import acceptance_gate
from evo_agents.hub.server.loop.model import (
    ASKED,
    CANCELLED,
    CANCELLED_EVENT,
    QUEUED,
    READY,
    TRIAGE_WAIT_MINUTES,
    TRIAGED,
    WAITING_HUMAN,
    WATCHING,
    ItemView,
    View,
)
from evo_agents.hub.server.loop.view import run_chains
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

OPTIONS = (
    ("retry", "Run it again", "the Loop hands it out again, its failures counted from 0"),
    ("drop", "Drop it", "the work item is cancelled; its chain stays as it is"),
    ("manual", "Leave it to a person", "the work item is cancelled and a person does the work by hand"),
)
ANSWERED = {"drop": "dropped", "manual": "manual"}
RECOMMENDED = "manual"
REASON = (
    "It failed {failures} times: unless its triage thread found and fixed the cause, another run is likely to fail "
    "too, and a person can carry its chain on by hand. Run it again when the cause is fixed."
)
SHOWN_FAILURES = 5


def _line(text) -> str:
    return " ".join(str(text or "").split())


async def _project(conn: AsyncConnection, project_id: int) -> str:
    p = tables.projects
    return await conn.scalar(select(p.c.name).where(p.c.id == project_id))


async def _failures(conn: AsyncConnection, item_id: int) -> list[dict]:
    e = tables.loop_item_events
    query = select(e.c.detail).where(e.c.item_id == item_id, e.c.kind == "failed").order_by(e.c.id)
    return [dict(detail or {}) for (detail,) in await conn.execute(query)]


async def last_run(conn: AsyncConnection, item: ItemView) -> int | None:
    if not item.runs:
        return None
    chains = await run_chains(conn, [max(item.runs)])
    return chains[max(item.runs)][-1]


async def _stands_for(conn: AsyncConnection, run_id: int | None, goal_id: int | None) -> int | None:
    if run_id is not None:
        return await conn.scalar(select(tables.runs.c.dispatched_by).where(tables.runs.c.id == run_id))
    from evo_agents.hub.server.loop.runs_of import goal_owner

    return await goal_owner(conn, goal_id)


def _chain(item: ItemView, view: View) -> str:
    goal = view.goals.get(item.goal_id) if item.goal_id is not None else None
    claim = view.claims.get(item.claim_id) if item.claim_id is not None else None
    parts = [f"goal {goal.code}" if goal is not None else None]
    parts += [f"claim {claim.code} of canvas {claim.canvas}" if claim is not None else None]
    parts += [f"use case {item.use_case} v{item.srs_version}" if item.use_case else None]
    task = view.tasks.get(item.task_id) if item.task_id is not None else None
    parts += [f"task #{task.number}" if task is not None else None, f"plan {item.plan_id}" if item.plan_id else None]
    return ", ".join(part for part in parts if part) or "no ancestor"


def _facts(item: ItemView, view: View, project: str, failed: list[dict]) -> list[str]:
    lines = [
        f"Work item #{item.id} ({item.kind}, {item.key}) of the Loop of project {project} failed "
        f"{item.failures} times. Its chain: {_chain(item, view)}.",
        "Failures:",
    ]
    for detail in failed[-SHOWN_FAILURES:]:
        run = f"run #{detail['run_id']}" if detail.get("run_id") else "no run"
        why = detail.get("why") or (f"the run ended {detail['run_state']}" if detail.get("run_state") else None)
        why = why or (f"merge requests reverted: {detail['reverted']}" if detail.get("reverted") else "unknown")
        lines.append(f"- {run}: {_line(why)}")
    return lines


async def _keep(conn: AsyncConnection, item: ItemView, state: str, reason: str, key: str, kept: dict) -> bool:
    i = tables.loop_items
    values = {"detail": i.c.detail.op("||")(literal({key: kept}, JSONB)), "updated_at": func.now()}
    query = update(i).where(i.c.id == item.id, i.c.state == state, i.c.reason == reason).values(values)
    return await conn.scalar(query.returning(i.c.id)) is not None


async def _ledger(conn: AsyncConnection, item_id: int, kind: str, state: str, reason, detail, run_id=None) -> None:
    row = {"item_id": item_id, "kind": kind, "state": state, "reason": reason, "detail": dict(detail or {})}
    await conn.execute(insert(tables.loop_item_events).values(**row, run_id=run_id))


async def _triage(conn: AsyncConnection, project_id: int, project: str, item: ItemView, view: View) -> bool:
    from evo_agents.hub.server.triage.service import (
        threads as triage,  # it reads runs through the routes that import this
    )

    run_id = await last_run(conn, item)
    lines = _facts(item, view, project, await _failures(conn, item.id))
    lines.append(
        f"The Loop hands it out once more when the agent of this thread is done, within {TRIAGE_WAIT_MINUTES} minutes; "
        "a third failure asks a person what next."
    )
    body, told = "\n".join(lines), None
    try:
        async with conn.begin_nested():
            told = await triage.tell_thread(conn, run_id, body) if run_id is not None else None
            if told is None:
                owner = await _stands_for(conn, run_id, item.goal_id)
                told = await triage.asking_thread(conn, project_id, project, owner, body) if owner else None
    except Exception as exc:  # a thread is a help: the work item waits out its wait without one
        log.warning("loop triage not opened", extra={"item_id": item.id, "error": f"{type(exc).__name__}: {exc}"})
    thread, chat_run = told if told is not None else (None, None)
    kept = {**_round(item), "at": view.now.isoformat(), "thread": thread.link if thread else None}
    kept["run_id"] = chat_run
    if not await _keep(conn, item, WATCHING, "triage", "triage", kept):
        return False
    await _ledger(conn, item.id, TRIAGED, WATCHING, "triage", kept, run_id=chat_run)
    return True


def _options() -> list[dict]:
    options = [{"key": key, "label": label, "description": text} for key, label, text in OPTIONS]
    return [{**option, "recommended": True} if option["key"] == RECOMMENDED else option for option in options]


async def _ask(conn: AsyncConnection, project_id: int, project: str, item: ItemView, view: View) -> bool:
    from evo_agents.hub.server.notifications.service.notifier import NOTIFIER

    run_id = await last_run(conn, item)
    owner = await _stands_for(conn, run_id, item.goal_id) if run_id is not None else None
    if run_id is None or owner is None:
        return False
    lines = _facts(item, view, project, await _failures(conn, item.id))
    question = runs.clip(
        f"Work item #{item.id} of the Loop ({item.kind}, {_chain(item, view)}) failed {item.failures} times: run it "
        "again, drop it, or leave it to a person?",
        runs.MAX_QUESTION_CHARS,
    )
    d = tables.decisions
    values = {"run_id": run_id, "project_id": project_id, "category": runs.LOOP_DECISION_CATEGORY}
    values |= {"question": question, "context": "\n".join(lines), "options": _options()}
    values["recommended_reason"] = REASON.format(failures=item.failures)
    decision_id = await conn.scalar(insert(d).values(**values).returning(d.c.id))
    kept = {"id": decision_id, **_round(item), "run_id": run_id}
    if not await _keep(conn, item, WAITING_HUMAN, "loop_decision", "decision", kept):
        return False
    await _ledger(conn, item.id, ASKED, WAITING_HUMAN, "loop_decision", kept, run_id=run_id)
    await NOTIFIER.notify(
        conn,
        user_id=owner,
        kind="decision",
        project_id=project_id,
        run_id=run_id,
        decision_id=decision_id,
        title=f"The Loop of {project}: work item #{item.id} failed {item.failures} times",
        body=f"{question}\n\n" + "\n".join(lines[1:]),
        link=NOTIFIER.decision_link(decision_id),
    )
    return True


def _round(item: ItemView) -> dict:
    return {"failures": item.failures, "attempts": item.attempts}


def _due(item: ItemView, key: str) -> bool:
    done = item.detail.get(key)
    return not (isinstance(done, dict) and {name: done.get(name) for name in ("failures", "attempts")} == _round(item))


async def handle(conn: AsyncConnection, project_id: int, view: View) -> Counter:
    report: Counter = Counter()
    project = None
    for item in view.items:
        triage = item.state == WATCHING and item.reason == "triage" and _due(item, "triage")
        ask = item.state == WAITING_HUMAN and item.reason == "loop_decision" and _due(item, "decision")
        if not (triage or ask):
            continue
        project = project or await _project(conn, project_id)
        if triage and await _triage(conn, project_id, project, item, view):
            report["triaged"] += 1
        elif ask and await _ask(conn, project_id, project, item, view):
            report["asked"] += 1
    report["asked"] += await acceptance_gate.ask(conn, project_id, view)
    return report


async def answer_loop(conn: AsyncConnection, user, decision_id: int, option: str, text: str | None = None) -> None:
    if await acceptance_gate.answer(conn, user, decision_id, option, text):
        return
    i = tables.loop_items
    query = select(i.c.id, i.c.project_id).where(
        i.c.detail["decision"]["id"].astext == str(decision_id),
        i.c.state == WAITING_HUMAN,
        i.c.reason == "loop_decision",
    )
    found = (await conn.execute(query.with_for_update())).first()
    if found is None:
        log.info("loop decision answered for no work item", extra={"decision_id": decision_id, "option": option})
        return
    said = {"decision": decision_id, "answer": option, "by": user.login}
    values: dict = {"updated_at": func.now()}
    if option == "retry":
        values |= {"state": QUEUED, "reason": None, "failures": 0}
        kind, state, reason = READY, QUEUED, None
    else:
        reason = ANSWERED[option]
        values |= {"state": CANCELLED, "reason": reason, "finished_at": func.now()}
        kind, state = CANCELLED_EVENT, CANCELLED
    await conn.execute(update(i).where(i.c.id == found.id).values(values))
    await _ledger(conn, found.id, kind, state, reason, said)
    await loop_jobs.defer_tick(conn, found.project_id)
    log.info("loop decision answered", extra={"item_id": found.id, "decision_id": decision_id, "option": option})


__all__ = ["OPTIONS", "answer_loop", "handle", "last_run"]
