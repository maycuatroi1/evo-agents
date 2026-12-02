"""The passes of the job curator.collect over the KG runs in flight: each wires a service's ``advance`` to the reads
of the graph and the steps it takes, the kg_init runs (``evo_agents.hub.server.kg.service.init``) with their starter
measure and the phase that waits for the starter questions (``service.questions``), the entity map runs
(``service.entity_map_run``), the KG optimize runs (``service.optimize``), which apply the fixes of the review queue
as decisions of the night shift's owner, and the answer jobs (``service.answers``). The routes of the starter
questions read the graph through ``check_questions`` here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.jobs import JobQueue
from evo_agents.hub.kg.eval import health as kg_health_eval
from evo_agents.hub.kg.runs import entity_map as entity_map_model
from evo_agents.hub.kg.runs import questions as questions_model
from evo_agents.hub.kg.serve import snapshots as kg_snapshots
from evo_agents.hub.kg.serve.graph import GraphUnavailable, HubSession, reading
from evo_agents.hub.server.kg.models.health import GRAPHS_TRIED
from evo_agents.hub.server.kg.models.init import MAX_TUNE, Measure
from evo_agents.hub.server.kg.models.optimize import LOOP, MAX_DECISIONS
from evo_agents.hub.server.kg.models.questions import Count, Queue
from evo_agents.hub.server.kg.models.review import ApplyBody
from evo_agents.hub.server.kg.repository.init import asker_of
from evo_agents.hub.server.kg.service import answers as answers_service
from evo_agents.hub.server.kg.service import entity_map_run as entity_map_service
from evo_agents.hub.server.kg.service import init as init_service
from evo_agents.hub.server.kg.service import optimize as optimize_service
from evo_agents.hub.server.kg.service import questions as questions_service
from evo_agents.hub.server.kg.service import review as review_service
from evo_agents.hub.server.kg.service.eval_sets import latest_set
from evo_agents.hub.server.kg.service.health import owner_reads, snapshot_of
from evo_agents.hub.server.kg.service.init import queue_repoless
from evo_agents.hub.server.kg.service.optimize import Measure as OptimizeMeasure
from evo_agents.hub.server.security import MACHINE, Principal
from evo_agents.kg import init_run
from evo_agents.kg.eval.core import TUNE

log = logging.getLogger(__name__)


# The answer jobs


async def advance_answers(engine: AsyncEngine, *, now: datetime | None = None) -> dict:
    """One pass over the running answer jobs, each in a transaction of its own: how many ended in each outcome
    (asking, queued, waiting, done, failed)."""
    return await answers_service.advance(engine, now=now, asker_of=asker_of, queue_repoless=queue_repoless)


# The kg_init runs: the starter measure


def _starter(project: str, access, sink: str, graphs, found_set, audience, loaded=None) -> dict:
    """The tune split of ``found_set`` asked of the latest graph by words and by meaning, read with ``audience``: of
    ``loaded``, the snapshot of the hub's tables, when it is of one of ``graphs``, else of the graph file. Blocking:
    run it in a thread. {"why": ...} when it cannot; the holdout is never asked."""
    question_set = found_set[0] if found_set else None
    questions = [q for q in (question_set.part(TUNE) if question_set else []) if q.project in (None, project)]
    if not questions:
        return {"why": "the project's eval set has no tune question"}
    questions = questions[:MAX_TUNE]
    ceiling = access.rules.ceiling(access.max_level, sink, audience)
    with reading(project, snapshot_of(loaded, graphs, ceiling)) as (store, graph):
        if store.latest_ready() is None:
            return {"why": f"build {graph.build_id} holds no ready graph"}
        session = HubSession(project, access.rules.policy, ceiling, sink, store, graph, graphs[0])

        def asked(*, meaning: bool):
            session.semantic = meaning
            found = kg_health_eval.score(questions, [], 0, session, plan_steps=0, sink=sink)
            return init_run.figures((found.get("methods") or {}).get("kg_search"))

        found = {"build_id": graph.build_id, "words": asked(meaning=False), "meaning": None}
        if store.vector_info() is not None:
            try:
                found["meaning"] = asked(meaning=True)
            except Exception as exc:  # no model here: the figures by words stand
                found["why_meaning"] = f"{type(exc).__name__}: {exc}"[:200]
        return found


async def measure_starter(engine: AsyncEngine, row, blobs, data_dir: Path | None) -> dict:
    """The starter measure of ``row``'s project (project_id, project, owner_id, owner), as its owner's agents read the
    graph; {"why": ...} when it cannot."""
    graphs, access, sink, found_set, audience, why = await init_service.starter_view(
        engine, row, GRAPHS_TRIED, owner_reads, latest_set
    )
    if why is not None:
        return {"why": why}
    try:
        loaded = await kg_snapshots.load(engine, row.project_id)
        return await asyncio.to_thread(_starter, row.project, access, sink, graphs, found_set, audience, loaded=loaded)
    except GraphUnavailable as exc:
        return {"why": str(exc)}
    except Exception as exc:  # a run goes on without figures
        log.exception("the starter measure of a kg init run failed", extra={"project": row.project})
        return {"why": f"the measure failed: {type(exc).__name__}"}


async def advance_init(
    engine: AsyncEngine,
    *,
    blobs=None,
    data_dir=None,
    now: datetime | None = None,
    measure: Measure | None = None,
    count: Count | None = None,
) -> dict:
    """Move each kg_init run in flight one phase on (see the module), each on its own; how many did what. ``measure``
    and ``count`` stand for the reads of the graph (the starter measure, what the questions run's sink reads)."""
    return await init_service.advance(
        engine,
        measure=measure or measure_starter,
        phase=questions_phase,
        blobs=blobs,
        data_dir=data_dir,
        now=now,
        count=count,
    )


# Reading the graph as the agents' sink does


async def _read_graph(engine: AsyncEngine, row, blobs, data_dir: Path | None, read: Callable) -> dict:
    """``read(store, ceiling, sink)`` on the latest graph of ``row``'s project (project_id, project, owner_id, owner),
    as its owner's agents read it, in a thread; {"why": ...} when it cannot."""
    graphs, access, sink, audience, why = await questions_service.owner_view(engine, row, GRAPHS_TRIED, owner_reads)
    if why is not None:
        return {"why": why}
    label = access.rules.ceiling(access.max_level, sink, audience)
    ceiling = (label.level, label.location) if label else None

    def blocking(loaded) -> dict:
        snapshot = snapshot_of(loaded, graphs, None)
        with reading(row.project, snapshot) as (store, _):
            store.reader = audience
            return {"sink": sink, **read(store, ceiling)}

    try:
        loaded = await kg_snapshots.load(engine, row.project_id)
        return await asyncio.to_thread(blocking, loaded)
    except GraphUnavailable as exc:
        return {"why": str(exc)}
    except Exception as exc:
        log.exception("reading the graph for starter questions failed", extra={"project": row.project})
        return {"why": f"the graph could not be read: {type(exc).__name__}"}


async def count_questions(engine: AsyncEngine, row, blobs, data_dir: Path | None) -> dict:
    """What the agents' sink reads of the project's latest graph (``kg_questions.Readable.to_json`` and the sink), or
    {"why": ...}."""
    return await _read_graph(
        engine, row, blobs, data_dir, lambda store, ceiling: questions_model.readable(store, ceiling).to_json()
    )


async def check_questions(engine: AsyncEngine, row, blobs, data_dir: Path | None, questions: list, found: dict) -> dict:
    """``kg_questions.check`` of ``questions`` against the project's latest graph as the agents' sink reads it:
    {"entries", "classes", "problems"}, or {"why": ...}."""
    readable = questions_model.Readable(int(found.get("documents") or 0), 0, dict(found.get("classes") or {}))

    def read(store, ceiling) -> dict:
        checked = questions_model.check(store, ceiling, questions, readable)
        return {"entries": checked.entries, "classes": checked.classes, "problems": checked.problems}

    return await _read_graph(engine, row, blobs, data_dir, read)


# The phase of the kg_init run that waits for its starter questions


async def questions_phase(
    engine: AsyncEngine,
    ctx,
    body: dict,
    reader,
    now: datetime,
    *,
    blobs=None,
    data_dir=None,
    count: Count | None = None,
    queue: Queue,
) -> tuple[bool, dict]:
    """(whether kg_init run ``ctx`` waits for its questions run, its body). ``reader`` is the row its graph is read as
    (project_id, project, owner_id, owner), None without one; ``queue`` queues a review run (``kg_init._queue_agent``)."""
    return await questions_service.phase(
        engine, ctx, body, reader, now, blobs=blobs, data_dir=data_dir, count=count or count_questions, queue=queue
    )


# The entity map runs


async def count_entity_map(engine: AsyncEngine, row, blobs, data_dir: Path | None, before: dict | None) -> dict:
    """What the agents' sink of ``row``'s owner reads of the project's latest graph: {"sink", "readable", "revs"}, or
    {"why": ...}."""

    def read(store, ceiling) -> dict:
        found, revs = entity_map_model.readable(store, ceiling, before)
        return {"readable": found.to_json(), "revs": revs}

    return await _read_graph(engine, row, blobs, data_dir, read)


async def advance_entity_map(
    engine: AsyncEngine, *, blobs=None, data_dir=None, now: datetime | None = None, count=None
) -> dict:
    """Move each entity map run in flight one phase on (see the module), each on its own; how many did what.
    ``count`` stands for the read of the graph (``count_entity_map``)."""
    return await entity_map_service.advance(
        engine, count=count or count_entity_map, blobs=blobs, data_dir=data_dir, now=now
    )


# The KG optimize runs: the fixes of the review queue


def _shim(engine: AsyncEngine, blobs, data_dir: Path) -> Any:
    """What the routes of the review queue read of the request, ``app.state`` and an empty query (no ``branch``: the
    main graph), for the job."""
    state = SimpleNamespace(
        engine=engine,
        blobs=blobs,
        jobs=JobQueue.in_transaction(),
        kg_snapshots=kg_snapshots.SnapshotCoordinator(engine),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state), query_params={})


def _owner(ctx) -> Principal:
    return Principal(user_id=ctx.owner_id, login=ctx.owner, admin=False, token_id=None, kind=MACHINE, token_hash="")  # type: ignore[arg-type]


async def _apply(engine: AsyncEngine, ctx, blobs, data_dir: Path, body: dict) -> None:
    """Apply the fixes of the open review items as decisions through POST /v1/kg/{project}/review/apply, as the owner
    of the night shift; what was decided in ``body["decisions"]``."""
    from evo_agents.hub.server.kg_decisions.service import apply_fixes

    if ctx.owner_id is None:
        body["decisions"] = {"numbers": [], "why": "the project has no night shift owner to decide as"}
        return
    request = _shim(engine, blobs, data_dir)
    asked = ApplyBody(origin=LOOP, run_id=ctx.agent_run_id, max_decisions=MAX_DECISIONS, rules=None, dry_run=False)
    try:
        owner = _owner(ctx)
        read = partial(review_service.read_queue, request, owner, ctx.project, required=True)
        found = await review_service.apply(engine, read, partial(apply_fixes, request), owner, ctx.project, asked)
    except HTTPException as exc:
        body["decisions"] = {"numbers": [], "why": f"not applied: {exc.detail}"}
        return
    numbers = [d.number for item in found.items for d in item.decisions if d.number is not None]
    body["decisions"] = {"numbers": numbers, "rev": found.rev, "left": found.left, "why": "the review queue's fixes"}


async def advance_optimize(
    engine: AsyncEngine,
    *,
    blobs=None,
    data_dir=None,
    now: datetime | None = None,
    measure: OptimizeMeasure | None = None,
) -> dict:
    """Move each KG optimize run in flight one phase on (see the module), each on its own; how many did what."""
    return await optimize_service.advance(
        engine, apply=_apply, blobs=blobs, data_dir=data_dir, now=now, measure=measure
    )
