"""One tick of a project's Loop: the job ``hub.loop_tick``, which writes what the engine returns."""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from functools import partial

import httpx
from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import hub_events
from evo_agents.hub.server.credentials.models.sealing import Sealer
from evo_agents.hub.server.forge.client.github_app import GitHubApp
from evo_agents.hub.server.loop import breaker, github_merges, release_reads, srs_ledger, stall
from evo_agents.hub.server.loop.admit import Dispatch, admit
from evo_agents.hub.server.loop.dispatch import hand_out
from evo_agents.hub.server.loop.model import (
    CREATED,
    CYCLE_OF,
    FINISHED,
    NOTED,
    PLUGIN_KINDS,
    SRS_BUILD,
    Effect,
    Engine,
    Event,
    Note,
    Transition,
    WorkSpec,
)
from evo_agents.hub.server.loop.plugin_rules import RuleSet, load_rules
from evo_agents.hub.server.loop.rules2 import RULES
from evo_agents.hub.server.loop.view import load
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

ARMED = "armed"
MAX_KEY_CHARS = 500
KEY_DIGEST_CHARS = 16


def fit_key(key: str) -> str:
    if len(key) <= MAX_KEY_CHARS:
        return key
    digest = hashlib.sha256(key.encode()).hexdigest()[:KEY_DIGEST_CHARS]
    return f"{key[: MAX_KEY_CHARS - KEY_DIGEST_CHARS - 1]}~{digest}"


async def _state(conn: AsyncConnection, project_id: int):
    s = tables.loop_states
    query = select(s.c.enabled, s.c.cursor, s.c.breaker).where(s.c.project_id == project_id).with_for_update()
    return (await conn.execute(query)).first()


async def _ledger(
    conn: AsyncConnection, item_id: int, kind: str, state: str, reason, detail, event_id=None, run_id=None
):
    row = {"item_id": item_id, "kind": kind, "state": state, "reason": reason, "detail": dict(detail or {})}
    await conn.execute(insert(tables.loop_item_events).values(**row, event_id=event_id, run_id=run_id))


async def make(conn: AsyncConnection, project_id: int, spec: WorkSpec, event_id: int | None, engine: str) -> bool:
    i = tables.loop_items
    values = {
        "project_id": project_id,
        "kind": spec.kind,
        "cycle": CYCLE_OF[spec.kind],
        "key": fit_key(spec.key),
        "goal_id": spec.goal_id,
        "claim_id": spec.claim_id,
        "srs_document_id": spec.srs_document_id,
        "use_case": spec.use_case,
        "srs_version": spec.srs_version,
        "task_id": spec.task_id,
        "plan_id": spec.plan_id,
        "parent_id": spec.parent_id,
        "state": spec.state,
        "reason": spec.reason,
        "detail": dict(spec.detail),
        "owner": spec.owner,
        "engine": engine,
        "event_id": event_id,
        "finished_at": func.now() if spec.state in FINISHED else None,
        "problem_id": spec.problem_id,
        "opportunity_id": spec.opportunity_id,
    }
    query = pg_insert(i).values(values).on_conflict_do_nothing(index_elements=[i.c.project_id, i.c.key])
    item_id = await conn.scalar(query.returning(i.c.id))
    if item_id is None:
        return False
    await _ledger(conn, item_id, CREATED, spec.state, spec.reason, {"key": values["key"]}, event_id)
    srs = spec.detail.get("backlog") if spec.key.startswith(SRS_BUILD) else None
    if srs and spec.srs_document_id is not None:
        codes = [case["code"] for case in srs["use_cases"]]
        await srs_ledger.hold(
            conn, project_id, spec.srs_document_id, codes, item_id, spec.goal_id, {"key": values["key"]}
        )
    return True


async def _move(conn: AsyncConnection, project_id: int, move: Transition, event_id: int | None, engine: str) -> bool:
    i = tables.loop_items
    values: dict = {"state": move.state, "reason": move.reason, "updated_at": func.now()}
    if move.detail:
        values["detail"] = i.c.detail.op("||")(literal(dict(move.detail), JSONB))
    if move.task_id is not None:
        values["task_id"] = move.task_id
    if move.plan_id is not None:
        values["plan_id"] = move.plan_id
    if move.failed:
        values.update(failures=i.c.failures + 1, run_id=None)
    if move.state in FINISHED:
        values["finished_at"] = func.now()
    query = update(i).where(i.c.id == move.item_id, i.c.project_id == project_id, i.c.state.not_in(FINISHED))
    if await conn.scalar(query.values(values).returning(i.c.id)) is None:
        return False
    await _ledger(conn, move.item_id, move.event, move.state, move.reason, move.detail, event_id)
    for spec in move.spawn:
        await make(conn, project_id, spec, event_id, engine)
    return True


async def _note(conn: AsyncConnection, project_id: int, note: Note, event_id: int | None) -> bool:
    i, e = tables.loop_items, tables.loop_item_events
    chain = (i.c.project_id == project_id) & (i.c.claim_id == note.claim_id)
    newest = (await conn.execute(select(i.c.id, i.c.state, i.c.reason).where(chain).order_by(i.c.id.desc()))).first()
    if newest is None:
        return False
    noted = select(e.c.id).join_from(e, i, i.c.id == e.c.item_id).where(chain, e.c.kind == NOTED)
    if await conn.scalar(noted.where(e.c.detail["key"].astext == note.key).limit(1)) is not None:
        return False
    await _ledger(conn, newest.id, NOTED, newest.state, newest.reason, {**note.detail, "key": note.key}, event_id)
    if note.comment and note.author_id is not None:
        comments = [{"task_id": task, "author_id": note.author_id, "body": note.comment} for task in note.comment_on]
        if comments:
            await conn.execute(insert(tables.tasks.comments).values(comments))
    return True


async def apply(conn: AsyncConnection, project_id: int, effect: Effect, event_id: int | None, engine: str) -> bool:
    if isinstance(effect, WorkSpec):
        return await make(conn, project_id, effect, event_id, engine)
    if isinstance(effect, Transition):
        return await _move(conn, project_id, effect, event_id, engine)
    return await _note(conn, project_id, effect, event_id)


async def _read(
    conn: AsyncConnection, project_id: int, events: Sequence[Event], engine: Engine, plugins: RuleSet
) -> int:
    view, changed = await load(conn, project_id, events), 0
    for event in events:
        made = 0
        for effect in engine.rules(event, view):
            made += await apply(conn, project_id, effect, event.id, engine.name)
        for found in await plugins.rules_for(event, view):
            made += await apply(conn, project_id, found.effect, event.id, found.engine)
        if made:
            changed += made
            view = await load(conn, project_id, events)  # a later event may answer a work item this one made
    return changed


async def _events(engine: AsyncEngine, project_id: int, rules: Engine, report: Counter, plugins: Loader) -> bool:
    s = tables.loop_states
    while True:
        async with engine.begin() as conn:
            state = await _state(conn, project_id)
            if state is None or not state.enabled:
                return False
            if state.breaker != ARMED:
                report["breaker"] = 1
                return True
            found = await hub_events.after(conn, project_id, state.cursor)
            if not found:
                return True
            events = [Event(event.id, event.kind, event.payload, event.created_at) for event in found]
            report["changed"] += await _read(conn, project_id, events, rules, await plugins(conn, project_id, engine))
            moved = update(s).where(s.c.project_id == project_id).values(cursor=events[-1].id, updated_at=func.now())
            await conn.execute(moved)
            report["events"] += len(events)
        if len(events) < hub_events.MAX_READ:
            return True


async def _clock_and_reconcile(
    conn: AsyncConnection, project_id: int, *, rules: Engine, plugins: Loader, engine: AsyncEngine, report: Counter
) -> None:
    view = await load(conn, project_id)
    ruled = await plugins(conn, project_id, engine)
    for effect in rules.scheduled(view):
        report["changed"] += await apply(conn, project_id, effect, None, rules.name)
    for found in await ruled.scheduled(view):
        report["changed"] += await apply(conn, project_id, found.effect, None, found.engine)
    for item in view.items:
        move = ruled.reconcile(item, view) if item.kind in PLUGIN_KINDS else rules.reconcile(item, view)
        if move is not None:
            report["changed"] += await apply(conn, project_id, move, None, rules.name)
    report["changed"] += await srs_ledger.sync(conn, project_id)


async def _stalls(conn: AsyncConnection, project_id: int, *, report: Counter) -> None:
    view = await load(conn, project_id)
    if await breaker.check(conn, project_id, view):
        report["tripped"] = 1
    report.update(await stall.handle(conn, project_id, view))


Loader = Callable[[AsyncConnection, int, AsyncEngine], Awaitable[RuleSet]]


async def tick(
    engine: AsyncEngine,
    project_id: int,
    *,
    rules: Engine = RULES,
    dispatch: Dispatch | None = hand_out,
    plugins: Loader = load_rules,
    github_app: GitHubApp | None = None,
    sealer: Sealer | None = None,
    gitlab_transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    report: Counter = Counter()
    if not await _events(engine, project_id, rules, report, plugins):
        return {"off": 1}
    report["merged"] += await github_merges.settle(engine, project_id, github_app, sealer, gitlab_transport)
    report["release_read"] += await release_reads.settle(engine, project_id, github_app, sealer, gitlab_transport)
    for step in (partial(_clock_and_reconcile, rules=rules, plugins=plugins, engine=engine), _stalls):
        async with engine.begin() as conn:
            state = await _state(conn, project_id)
            if state is None or not state.enabled:
                return {"off": 1}
            await step(conn, project_id, report=report)
    async with engine.begin() as conn:
        state = await _state(conn, project_id)
        if state is None or not state.enabled:
            return {"off": 1}
        admitted = await admit(conn, project_id, await load(conn, project_id), dispatch, tripped=state.breaker != ARMED)
        s = tables.loop_states
        await conn.execute(update(s).where(s.c.project_id == project_id).values(ticked_at=func.now()))
    found = {"events": report["events"], "changed": report["changed"]}
    for key in ("breaker", "merged", "release_read", "tripped", "triaged", "asked"):
        if report[key]:
            found[key] = report[key]
    found.update({key: count for key, count in sorted(admitted.items()) if count})
    log.info("loop tick", extra={"project_id": project_id, **found})
    return found


__all__ = ["apply", "fit_key", "tick"]
