"""The operations events of a project (plan hub-steward, criterion a1): what the hub writes into hub_events when a run
of the project fails or is lost (``run.ended``), is parked (``run.parked``), asks a person a decision
(``decision.opened``), when the circuit breaker pauses its night shift (``curator.paused``), when the health of a
worker that serves it changes (``worker.health``), when a plan a system ran stalls (``plan.stalled``) or a chat run
waits for a slot too long (``run.queued_long``), both found by the pass of ``ops_stalls``, when a run of any kind but
the quiet ones is stuck (``run.stuck``: no worker can take it, or it waits with no open decision; the reaper's pass
``server.runs.service.stuck``), and when a mention or an ask of one of its agents is refused for want of a node that
can take the run (``mention.refused``).

Each one is written in the transaction that made what it tells of, through ``hub_events.record``, so it exists exactly
when that was committed. Its payload carries ids and states alone (``mention.refused`` adds the agent's handle and a
reason code), never a text: no error, no question, no reason. No plugin takes these kinds (they are not in ``evo_agents.plugins.protocol.EVENT_KINDS``), and they queue no tick of the
Loop.

A worker belongs to no project, so its health is written once for each project it serves (worker_projects), and only
when its state changes: the band of its free disk (``disk_band``: low under the reserve its daemon says, ``DISK_LOW_GB``
when it says none, and ok again only over the reserve and its headroom, ``disk_headroom``, so free disk that hovers at
the reserve changes nothing) or the login of one of its runtimes. The percentage of free disk rides along but changes
nothing by itself.

SQLAlchemy Core on ``evo_agents.hub.tables.core``; nothing here imports ``evo_agents.hub.server``.
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import hub_events
from evo_agents.hub.tables import core as tables

ENDED_STATES = ("failed", "lost")  # the moves of a run that write run.ended
DISK_LOW_GB = 20.0  # below this much free disk on its worktrees' drive a worker's disk is low, when it says no reserve
# the headroom over its reserve a worker's disk is ok again past, when it says none: the larger of these gigabytes and
# this share of the reserve (``disk_headroom``), what its cleanup frees by default (evo_agents.worker.home.disk_headroom)
DISK_HEADROOM_GB = 5.0
DISK_HEADROOM_SHARE = 0.25
DISK_BANDS = ("low", "ok")
LOGIN_STATES = ("ok", "leased", "unauthorized", "missing", "unknown")  # a runtime's login, as its daemon checked it
# The logins a runtime works with: its own, or none on the machine while its last run there authenticated with a lease
# of the hub (``evo_agents.worker.health.LEASED``).
LOGGED_IN = ("ok", "leased")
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
    """Write ``run.ended`` for a run that came to be failed or lost, ``run.parked`` for one that came to be parked;
    nothing for any other move, nor for a run of no project. The event's id, or None."""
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
    """Write ``decision.opened`` for decision ``decision_id`` that run ``run_id`` asked user ``asked_of``."""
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
    """Write ``plan.stalled`` for plan ``plan_id`` at ``revision``, whose newest run is ``run_id`` (None for none) and
    whose ready steps are ``steps`` (their keys): nothing works on it (``ops_stalls``)."""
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
    conn: AsyncConnection, *, project_id: int, run_id: int, worker_id: int | None, priority: str
) -> int:
    """Write ``run.queued_long`` for chat run ``run_id``, still queued for a slot of worker ``worker_id`` (None: for
    any node of its pool) past ``ops.plan_stall_minutes``, at ``priority``."""
    payload = {"v": VERSION, "run_id": run_id, "run_kind": "chat", "state": "queued", "worker_id": worker_id}
    return await hub_events.record(conn, "run.queued_long", project_id, {**payload, "priority": priority})


STUCK_REASONS = ("no_worker", "no_decision")  # why a run is stuck: no worker can take it, or no decision of it is open


async def run_stuck(
    conn: AsyncConnection, *, project_id: int, run_id: int, kind: str, state: str, reason: str, worker_id: int | None
) -> int:
    """Write ``run.stuck`` for run ``run_id`` of ``kind``, in ``state``, stuck for ``reason`` (of STUCK_REASONS): the
    worker it is pinned to or held by is ``worker_id`` (None for none)."""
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
    """Write ``mention.refused`` for the mention or ask of agent ``profile_id`` (``handle``) that message ``message_id``
    of chat ``chat_id`` made, which no node of the agent's pool can take a run of, for a reason a free slot would not
    end: ``reason`` is its code from a closed set (``worker_fit.REASON_CODES``, ``placement``, ``deleted``,
    ``no_pool``), never the text of the refusal."""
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


def pause_class(causes: list[str | None], reverts: int) -> str:
    """The class of reason the circuit breaker paused a night shift for: the failure cause most of its failed runs
    share (``agent`` for a run that named none), or ``revert`` when changes that got worse figures were more."""
    counted = Counter(cause or "agent" for cause in causes)
    if reverts and reverts >= max(counted.values(), default=0):
        return "revert"
    if not counted:
        return "unknown"
    return sorted(counted.items(), key=lambda item: (-item[1], item[0]))[0][0]


async def curator_paused(
    conn: AsyncConnection, *, project_id: int, schedule_ids: list[int], run_ids: list[int], reverts: int
) -> int:
    """Write ``curator.paused`` for the night shift of project ``project_id`` that the circuit breaker paused: the
    schedules it paused, the runs that failed in a row, and the class of reason (``pause_class``)."""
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


def _size(value) -> float | None:
    return None if isinstance(value, bool) or not isinstance(value, int | float) else float(value)


def disk_reserve(health: dict | None) -> float:
    """The gigabytes a worker keeps free on its worktrees' drive, as its stored health report says (``reserve_gb``,
    its config's ``disk_reserve_gb``); ``DISK_LOW_GB`` when it says none."""
    found = _size(((health or {}).get("disk") or {}).get("reserve_gb"))
    return DISK_LOW_GB if found is None else found


def disk_headroom(health: dict | None) -> float:
    """The gigabytes over its reserve a worker's free disk passes for its band to be ok again, as its stored health
    report says (``headroom_gb``, its config's ``disk_headroom_gb``); when it says none, the larger of
    ``DISK_HEADROOM_GB`` and ``DISK_HEADROOM_SHARE`` of the reserve (``disk_reserve``)."""
    found = _size(((health or {}).get("disk") or {}).get("headroom_gb"))
    return max(DISK_HEADROOM_GB, DISK_HEADROOM_SHARE * disk_reserve(health)) if found is None else found


def disk_band(health: dict | None, previous: str | None = None) -> str | None:
    """``low`` or ``ok`` for the free disk a health report says; None when it says nothing of it. Low under the
    worker's reserve (``disk_reserve``), ok over the reserve and its headroom (``disk_headroom``); in between, the band
    it had: ``previous``, else the band the stored report keeps (``with_band``), else ok. The claim gives a worker
    whose disk is low no run (``claim_rules.Claimer.stops``)."""
    disk = (health or {}).get("disk") or {}
    free = _size(disk.get("free_gb"))
    if free is None:
        return None
    reserve = disk_reserve(health)
    if free < reserve:
        return "low"
    if free >= reserve + disk_headroom(health):
        return "ok"
    kept = previous or disk.get("band")
    return kept if kept in DISK_BANDS else "ok"


def with_band(health: dict | None, before: dict | None) -> dict | None:
    """``health``, a report a heartbeat stores, with the band of its disk kept in it (``disk.band``): ``disk_band``
    of it, given the band of the stored report ``before`` it replaces, so free disk between the reserve and its
    headroom keeps the band it had."""
    disk = (health or {}).get("disk")
    if isinstance(disk, dict):
        disk.pop("band", None)
        band = disk_band(health, disk_band(before))
        if band is not None:
            disk["band"] = band
    return health


def health_state(health: dict | None) -> tuple | None:
    """What a change of makes a ``worker.health`` event: the disk band and the login of each runtime; None for a
    worker that reported no health."""
    if not health:
        return None
    logins = health.get("logins") or {}
    return disk_band(health), tuple(sorted((str(name), str(state)) for name, state in logins.items()))


async def worker_health(conn: AsyncConnection, worker_id: int, before: dict | None, after: dict | None) -> list[int]:
    """Write ``worker.health`` for each project worker ``worker_id`` serves when its health went from ``before`` to
    ``after`` (each a stored report, workers.health) and the state changed (``health_state``); the event ids. A
    heartbeat that reports no health writes none, nor a worker drained or revoked: its owner already stopped it, and
    its alerts would only repeat (the login of a paused machine flaps between states)."""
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
    "DISK_BANDS",
    "DISK_HEADROOM_GB",
    "DISK_HEADROOM_SHARE",
    "DISK_LOW_GB",
    "ENDED_STATES",
    "LOGGED_IN",
    "LOGIN_STATES",
    "STUCK_REASONS",
    "curator_paused",
    "decision_opened",
    "disk_band",
    "disk_headroom",
    "disk_reserve",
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
