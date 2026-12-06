"""Ends an author run of the Loop once its plan is on the hub and its turn left no question."""

from __future__ import annotations

import logging

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.server.loop.runs_of import earlier_runs, item_of_run
from evo_agents.hub.tables import core as tables

log = logging.getLogger(__name__)

BUILD = "build"


async def written_plan(conn: AsyncConnection, run_id: int) -> str | None:
    pr = tables.plan_revisions
    chain = await earlier_runs(conn, run_id)
    return await conn.scalar(select(pr.c.plan_id).where(pr.c.run_id.in_(chain)).order_by(pr.c.revision).limit(1))


async def turn_ended(conn: AsyncConnection, run_id: int) -> bool:
    found = await item_of_run(conn, run_id)
    if found is None or found.kind != BUILD:
        return False
    d, r = tables.decisions, tables.runs
    if await conn.scalar(select(exists().where(d.c.run_id == run_id, d.c.state == "open"))):
        return False
    plan = await written_plan(conn, run_id)
    text = f"The Loop ends this author run: plan {plan} is on the hub and the turn left no question open."
    if plan is None:
        from evo_agents.hub.server.loop.covering import covering

        cover = (await covering(conn, found.project_id, [found.id])).get(found.id)
        if cover is None:
            return False
        plan = cover.plan_id
        text = (
            f"The Loop ends this author run: plan {plan} on the hub names every use case of its build, the run wrote "
            "no plan of its own and the turn left no question open; the build goes on with a deliver of that plan."
        )
    asked = update(r).values(finish_requested_at=func.now()).where(r.c.id == run_id, r.c.finish_requested_at.is_(None))
    if (await conn.execute(asked.returning(r.c.id))).first() is not None:
        from evo_agents.hub.server.runs.service.state import (
            write_event,  # it reads runs through the routes that import this
        )

        await write_event(conn, run_id, {"text": text, "loop_item": found.id})
        log.info("loop author run finished", extra={"run_id": run_id, "item_id": found.id, "plan_id": plan})
    return True


__all__ = ["turn_ended", "written_plan"]
