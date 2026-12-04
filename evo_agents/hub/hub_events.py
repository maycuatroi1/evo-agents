"""The hub's own events of a project, which the Loop reads by cursor (plan living-lean-canvas, criterion a6; plan
loop-engine, criterion a3, adds an approved version of an SRS document and a change of a task's status to the same
table), and on which the wait of a plan run wakes (``evo_agents.hub.server.runs.routes.run_waits``); a step's status of a plan,
set or changed, joined them so a run can wait on another plan's step (``evo_agents.hub.server.plans.service.step_status``), and a
run of a GitHub Actions workflow that completed or had a job fail, which the hub reads for the waits that name it
(``evo_agents.hub.server.workflow_waits``), so a run can wait on the CI of a tag or a deploy; and a moment of a
GitHub pull request a wait names (its checks finished, it conflicts, it was merged or closed), which the same module
reads for the open waits that name it, so a plan or chat run can wait on a pull request.

The table hub_events (0077) is only ever added to: one row per event, its project, its kind, its payload and when it
was written, with an id that only grows. ``record`` writes one in the caller's transaction, the transaction that made
the event, so an event exists exactly when what it tells of was committed; ``plugin_events.emit`` calls it for the
kinds of KINDS beside the deliveries to plugins, from the same call. Nothing updates or deletes a row: a project
deleted takes its rows with it, nothing else does.

A cursor is the id of the last row read. Ids come from one identity, but two transactions may take ids in one order
and commit in the other, and a reader that saw the later id first would pass the earlier one. So ``record`` first
takes a transaction-level advisory lock of the project, held until commit: the events of one project are written one
transaction after the other, and their ids grow in the order they become visible. ``after`` reads the rows of one
project past a cursor in that order; a reader keeps one cursor per project.

An event of a project whose Loop is on also queues a tick of the Loop in the same transaction
(``loop_jobs.on_event``), so a tick follows each event; a project whose Loop is off gets none (plan loop-engine,
criteria a4 and a11).

The payload carries ids and states, never a text a project's labels may keep from a reader: the same payload a plugin
granted the event's permission gets (``plugin_events``), whose ``v`` (VERSION) is the version of its shape.

SQLAlchemy Core on ``evo_agents.hub.tables.core``; nothing here imports ``evo_agents.hub.server``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import BigInteger, func, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import loop_jobs
from evo_agents.hub.tables import core as tables

CLAIM = "canvas.claim"  # a rev of a claim of a Lean Canvas (core plugin canvas)
BASELINE = "canvas.baseline"  # a baseline of a canvas, approved
SIGNALS = "signal.posted"  # a batch of a project's signals the hub took (``evo_agents.hub.signals``)
SRS_APPROVED = "srs.version.approved"  # a version of an SRS document, approved (core plugin srs)
SRS_USE_CASE_APPROVED = "srs.use_case.approved"  # one use case of a version in review, approved (core plugin srs)
TASK_STATUS = "tasks.status"  # a task's status, set or changed (``evo_agents.hub.tasks.status``)
PLAN_STEP = (
    "plan.step"  # a step's status of a plan, set or changed (``evo_agents.hub.server.plans.service.step_status``)
)
WORKFLOW_RUN = "github.workflow_run"  # a run of a GitHub Actions workflow a wait names, completed or with a job failed
PULL_REQUEST = "github.pull_request"  # a pull request a wait names: ci_finished, conflicted, merged or closed
# The operations events (plan hub-steward, criterion a1; ``evo_agents.hub.server.ops.repository.events``): no plugin takes them, and
# they queue no tick of the Loop, which has no rule for them.
RUN_ENDED = "run.ended"  # a run of the project failed or was lost
RUN_PARKED = "run.parked"  # a run of the project was parked for want of an answer
DECISION_OPENED = "decision.opened"  # a run of the project asked a person a decision
CURATOR_PAUSED = "curator.paused"  # the circuit breaker paused the project's night shift
WORKER_HEALTH = "worker.health"  # the health of a worker that serves the project changed
PLAN_STALLED = "plan.stalled"  # a plan a system ran has a ready step and nothing that works on it (``ops_stalls``)
RUN_QUEUED_LONG = "run.queued_long"  # a chat run waited for a slot longer than ops.plan_stall_minutes
MENTION_REFUSED = "mention.refused"  # a mention or an ask was refused for want of a node that can take its run
RUN_STUCK = "run.stuck"  # a run no worker can take, or one waiting with no open decision (``runs.service.stuck``)
WORK_STUCK = "work.stuck"  # work a core plugin keeps waits with no run and no decision (core plugin API report_stuck)
OPS = (
    RUN_ENDED,
    RUN_PARKED,
    DECISION_OPENED,
    CURATOR_PAUSED,
    WORKER_HEALTH,
    PLAN_STALLED,
    RUN_QUEUED_LONG,
    MENTION_REFUSED,
    RUN_STUCK,
    WORK_STUCK,
)
KINDS = (
    CLAIM,
    BASELINE,
    SIGNALS,
    SRS_APPROVED,
    TASK_STATUS,
    PLAN_STEP,
    SRS_USE_CASE_APPROVED,
    WORKFLOW_RUN,
    PULL_REQUEST,
    *OPS,
)  # what this release writes
KIND = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}$"  # hub_events.kind, as the check of 0077 holds it
OWN_PREFIX = "plugin."  # a kind a core plugin's Loop rule records of its own: plugin.<id, - made _>.<name>
OWN_KIND = re.compile(r"^plugin\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]{0,40}$")
VERSION = 1  # the ``v`` of every payload this release writes
LOCK_BASE = 0x6875626576000000  # "hubev" in ASCII, shifted: a project's lock is this plus its id
MAX_READ = 1000  # rows ``after`` reads at once


@dataclass(frozen=True)
class HubEvent:
    id: int
    kind: str
    payload: dict
    created_at: datetime


def own_kind(plugin_id: str, name: str) -> str:
    """The kind of the event ``name`` that core plugin ``plugin_id`` records of its own (extension point loop_rules)."""
    kind = f"{OWN_PREFIX}{plugin_id.replace('-', '_')}.{name}"
    if not OWN_KIND.fullmatch(kind):
        raise ValueError(f"{kind!r} is not a kind of event a plugin records of its own")
    return kind


async def record(conn: AsyncConnection, kind: str, project_id: int, payload: dict) -> int:
    """Write event ``kind`` of project ``project_id`` in the caller's transaction, after every event of the project
    an earlier transaction wrote, and queue a tick of its Loop when that is on and ``kind`` is none of OPS; its id."""
    if kind not in KINDS and not OWN_KIND.fullmatch(kind):
        raise ValueError(f"{kind!r} is not a kind of hub event this release writes")
    await conn.execute(select(func.pg_advisory_xact_lock(literal(LOCK_BASE, BigInteger) + project_id)))
    e = tables.hub_events
    statement = insert(e).values(project_id=project_id, kind=kind, payload=payload)
    event_id = await conn.scalar(statement.returning(e.c.id))
    if kind not in OPS:
        await loop_jobs.on_event(conn, project_id)
    return event_id


async def after(conn: AsyncConnection, project_id: int, cursor: int = 0, limit: int = MAX_READ) -> list[HubEvent]:
    """The events of project ``project_id`` past ``cursor`` (an id read before, 0 for the first), oldest first, at
    most ``limit`` of them."""
    e = tables.hub_events
    query = (
        select(e.c.id, e.c.kind, e.c.payload, e.c.created_at)
        .where(e.c.project_id == project_id, e.c.id > cursor)
        .order_by(e.c.id)
        .limit(max(1, min(limit, MAX_READ)))
    )
    return [HubEvent(**row._mapping) for row in await conn.execute(query)]


__all__ = [
    "BASELINE",
    "CLAIM",
    "CURATOR_PAUSED",
    "DECISION_OPENED",
    "KINDS",
    "MENTION_REFUSED",
    "OPS",
    "PLAN_STALLED",
    "RUN_ENDED",
    "RUN_PARKED",
    "RUN_QUEUED_LONG",
    "RUN_STUCK",
    "WORK_STUCK",
    "WORKER_HEALTH",
    "PLAN_STEP",
    "PULL_REQUEST",
    "SIGNALS",
    "SRS_APPROVED",
    "SRS_USE_CASE_APPROVED",
    "TASK_STATUS",
    "WORKFLOW_RUN",
    "HubEvent",
    "OWN_PREFIX",
    "after",
    "own_kind",
    "record",
]
