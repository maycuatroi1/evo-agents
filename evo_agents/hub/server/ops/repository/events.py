"""Writing the operations events of a project into hub_events."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import hub_events, machines
from evo_agents.hub.server.ops.models.threads import WAITS_ACCOUNT, WAITS_NODE_OFFLINE, WAITS_SLOT
from evo_agents.hub.tables import core as tables

ENDED_STATES = ("failed", "lost")
VERSION = hub_events.VERSION


async def run_moved(
    conn: AsyncConnection,
    *,
    project_id: int | None,
    run_id: int,
    kind: str,
    new: str,
    failure_cause: str | None,
    worker_id: int | None,
) -> int | None:
    if project_id is None:
        return None
    if new in ENDED_STATES:
        payload = {
            "v": VERSION,
            "run_id": run_id,
            "run_kind": kind,
            "state": new,
            "failure_cause": failure_cause,
            "worker_id": worker_id,
        }
        return await hub_events.record(conn, hub_events.RUN_ENDED, project_id, payload)
    if new == "parked":
        payload = {"v": VERSION, "run_id": run_id, "run_kind": kind, "state": new, "worker_id": worker_id}
        return await hub_events.record(conn, hub_events.RUN_PARKED, project_id, payload)
    return None


async def decision_opened(
    conn: AsyncConnection,
    *,
    project_id: int | None,
    decision_id: int,
    category: str,
    run_id: int,
    asked_of: int | None,
) -> int | None:
    if project_id is None:
        return None
    payload = {
        "v": VERSION,
        "decision_id": decision_id,
        "category": category,
        "run_id": run_id,
        "asked_of": asked_of,
    }
    return await hub_events.record(conn, hub_events.DECISION_OPENED, project_id, payload)


async def plan_stalled(
    conn: AsyncConnection, *, project_id: int, plan_id: str, revision: int, run_id: int | None, steps: list[str]
) -> int:
    payload = {
        "v": VERSION,
        "plan_id": plan_id,
        "revision": revision,
        "run_id": run_id,
        "steps": steps,
        "state": "stalled",
    }
    return await hub_events.record(conn, "plan.stalled", project_id, payload)


async def run_queued_long(
    conn: AsyncConnection,
    *,
    project_id: int,
    run_id: int,
    worker_id: int | None,
    priority: str,
    waits: str = WAITS_SLOT,
) -> int:
    payload = {"v": VERSION, "run_id": run_id, "run_kind": "chat", "state": "queued", "worker_id": worker_id}
    return await hub_events.record(
        conn, "run.queued_long", project_id, {**payload, "priority": priority, "waits": waits}
    )


STUCK_REASONS = ("no_worker", "no_decision")


async def run_stuck(
    conn: AsyncConnection, *, project_id: int, run_id: int, kind: str, state: str, reason: str, worker_id: int | None
) -> int:
    if reason not in STUCK_REASONS:
        raise ValueError(f"{reason!r} is not a reason a run is stuck")
    payload = {"v": VERSION, "run_id": run_id, "run_kind": kind, "state": state, "reason": reason}
    return await hub_events.record(conn, hub_events.RUN_STUCK, project_id, {**payload, "worker_id": worker_id})


async def mention_refused(
    conn: AsyncConnection,
    *,
    project_id: int,
    profile_id: int,
    handle: str,
    reason: str,
    chat_id: int | None,
    message_id: int | None,
) -> int:
    payload = {
        "v": VERSION,
        "profile_id": profile_id,
        "handle": handle,
        "reason": reason,
        "chat_id": chat_id,
        "message_id": message_id,
        "state": "refused",
    }
    return await hub_events.record(conn, "mention.refused", project_id, payload)


WORK_STATE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
WORK_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/#-]{0,199}$")


async def work_stuck(
    conn: AsyncConnection,
    *,
    project_id: int,
    plugin_id: str,
    ref: str,
    state: str,
    since: datetime,
    link: str | None,
) -> int:
    payload = {"v": VERSION, "plugin": plugin_id, "ref": ref, "state": state, "since": since.isoformat()}
    return await hub_events.record(conn, hub_events.WORK_STUCK, project_id, {**payload, "link": link})


def pause_class(causes: list[str | None], reverts: int) -> str:
    counted = Counter(cause or "agent" for cause in causes)
    if reverts and reverts >= max(counted.values(), default=0):
        return "revert"
    if not counted:
        return "unknown"
    return sorted(counted.items(), key=lambda item: (-item[1], item[0]))[0][0]


async def curator_paused(
    conn: AsyncConnection, *, project_id: int, schedule_ids: list[int], run_ids: list[int], reverts: int
) -> int:
    causes: list[str | None] = []
    if run_ids:
        r = tables.runs
        found = await conn.execute(select(r.c.failure_cause).where(r.c.id.in_(run_ids)))
        causes = [row.failure_cause for row in found]
    payload = {
        "v": VERSION,
        "reason": "circuit_breaker",
        "cause_class": pause_class(causes, reverts),
        "schedule_ids": sorted(schedule_ids),
        "run_ids": run_ids,
        "reverts": reverts,
    }
    return await hub_events.record(conn, hub_events.CURATOR_PAUSED, project_id, payload)


def with_band(health: dict | None, before: dict | None) -> dict | None:
    disk = (health or {}).get("disk")
    if isinstance(disk, dict):
        disk.pop("band", None)
        band = machines.disk_band(health, machines.disk_band(before))
        if band is not None:
            disk["band"] = band
    return health


def health_state(health: dict | None) -> tuple | None:
    if not health:
        return None
    logins = health.get("logins") or {}
    return machines.disk_band(health), tuple(sorted((str(name), str(state)) for name, state in logins.items()))


async def worker_health(conn: AsyncConnection, worker_id: int, before: dict | None, after: dict | None) -> list[int]:
    state = health_state(after)
    if state is None or state == health_state(before):
        return []
    w = tables.workers
    stopped = await conn.scalar(
        select((w.c.drained_at.is_not(None)) | (w.c.revoked_at.is_not(None))).where(w.c.id == worker_id)
    )
    if stopped:
        return []
    assert after is not None
    disk = after.get("disk") or {}
    payload = {
        "v": VERSION,
        "worker_id": worker_id,
        "disk": state[0],
        "disk_free_pct": disk.get("free_pct"),
        "logins": dict(state[1]),
    }
    wp = tables.worker_projects
    served = await conn.scalars(select(wp.c.project_id).where(wp.c.worker_id == worker_id).order_by(wp.c.project_id))
    return [await hub_events.record(conn, hub_events.WORKER_HEALTH, project_id, payload) for project_id in served]


__all__ = [
    "ENDED_STATES",
    "STUCK_REASONS",
    "WAITS_ACCOUNT",
    "WAITS_NODE_OFFLINE",
    "WAITS_SLOT",
    "curator_paused",
    "decision_opened",
    "health_state",
    "mention_refused",
    "pause_class",
    "plan_stalled",
    "run_moved",
    "run_queued_long",
    "run_stuck",
    "with_band",
    "worker_health",
]
