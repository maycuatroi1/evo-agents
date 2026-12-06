"""The hub's own events of a project, which the Loop reads by cursor and on which the waits of runs wake. Only ever
added to; a project's events are written one transaction after the other (docs/loop.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import BigInteger, func, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import loop_jobs
from evo_agents.hub.tables import core as tables

CLAIM = "canvas.claim"
BASELINE = "canvas.baseline"
SIGNALS = "signal.posted"
SRS_APPROVED = "srs.version.approved"
SRS_USE_CASE_APPROVED = "srs.use_case.approved"
TASK_STATUS = "tasks.status"
PLAN_STEP = "plan.step"
WORKFLOW_RUN = "github.workflow_run"
PULL_REQUEST = "github.pull_request"
RUN_ENDED = "run.ended"
RUN_PARKED = "run.parked"
DECISION_OPENED = "decision.opened"
CURATOR_PAUSED = "curator.paused"
WORKER_HEALTH = "worker.health"
PLAN_STALLED = "plan.stalled"
RUN_QUEUED_LONG = "run.queued_long"
MENTION_REFUSED = "mention.refused"
RUN_STUCK = "run.stuck"
WORK_STUCK = "work.stuck"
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
)
KIND = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}$"
OWN_PREFIX = "plugin."
OWN_KIND = re.compile(r"^plugin\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]{0,40}$")
VERSION = 1
LOCK_BASE = 0x6875626576000000
MAX_READ = 1000


@dataclass(frozen=True)
class HubEvent:
    id: int
    kind: str
    payload: dict
    created_at: datetime


def own_kind(plugin_id: str, name: str) -> str:
    kind = f"{OWN_PREFIX}{plugin_id.replace('-', '_')}.{name}"
    if not OWN_KIND.fullmatch(kind):
        raise ValueError(f"{kind!r} is not a kind of event a plugin records of its own")
    return kind


async def record(conn: AsyncConnection, kind: str, project_id: int, payload: dict) -> int:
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
