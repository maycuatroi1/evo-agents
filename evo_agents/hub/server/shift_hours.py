"""When the night shift may queue which runs: inside its window, or outside it for the Curator's changes."""

from __future__ import annotations

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.curator import judge, replay
from evo_agents.hub.server.runs.service.state import move_run
from evo_agents.hub.tables import core as tables

WAITING_STATES = ("planned", *replay.REPLAY_STATES)


async def cancel_queued(
    conn: AsyncConnection, schedule_ids: list[int], reason: str, *, changes_too: bool = True
) -> list[int]:
    r = tables.runs
    query = (
        select(r.c.id)
        .where(r.c.schedule_id.in_(schedule_ids), r.c.state == "queued", r.c.resume_of_run_id.is_(None))
        .order_by(r.c.id)
        .with_for_update(skip_locked=True)
    )
    if not changes_too:
        query = query.where(r.c.plan_id.is_(None) | ~r.c.plan_id.startswith(judge.CURATOR_PLAN_PREFIX))
        o = tables.kg_optimize_runs
        asked = select(o.c.agent_run_id).where(o.c.via == "manual", o.c.agent_run_id.is_not(None))
        query = query.where(r.c.id.not_in(asked))
    cancelled = []
    for run_id in (await conn.execute(query)).scalars().all():
        await move_run(conn, run_id, "queued", "cancelled", "owner", reason=reason)
        cancelled.append(run_id)
    return cancelled


async def changes_waiting(conn: AsyncConnection, project_id: int) -> bool:
    c = tables.curator_changes
    query = select(exists().where(c.c.project_id == project_id, c.c.state.in_(WAITING_STATES)))
    return bool((await conn.execute(query)).scalar_one())
