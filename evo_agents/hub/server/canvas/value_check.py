"""The canvas's job ``value_check``: test cards against signals, and judging runs for what is no number."""

from __future__ import annotations

import importlib
import logging
from collections import Counter

from sqlalchemy.ext.asyncio import AsyncEngine

from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.canvas import VALUE_CHECK_CRON, VALUE_CHECK_JOB
from evo_agents.hub.server.canvas.models.content import CanvasError
from evo_agents.hub.server.canvas.repository import people, store
from evo_agents.hub.server.canvas.service import checks

log = logging.getLogger(__name__)

JOB = VALUE_CHECK_JOB
CRON = VALUE_CHECK_CRON


def _judging():
    # The server modules import in a cycle that resolves only with runs first; the job worker may not have loaded it.
    importlib.import_module("evo_agents.hub.server.runs")
    return importlib.import_module("evo_agents.hub.server.canvas.service.judging")


async def check_project(engine: AsyncEngine, config, project: str) -> dict:
    judging = _judging()
    async with UnitOfWork(engine) as conn:
        project_id = await people.project_id_of(conn, project)
        canvases = await store.project_canvases(conn, project_id) if project_id is not None else []
    done = Counter()
    for found in canvases:
        try:
            async with UnitOfWork(engine) as conn:
                canvas = await store.lock_canvas(conn, found.id)
                if canvas is None:
                    continue
                hub = await checks.hub_context(conn, project_id, config)
                done += await checks.check_canvas(conn, hub, canvas)
                done["judging_runs"] += await judging.dispatch(conn, hub, canvas, config)
        except CanvasError as exc:
            log.warning(
                "value check of a canvas failed", extra={"project": project, "canvas": found.slug, "why": exc.message}
            )
    done = +done
    if done:
        log.info("value check", extra={"project": project, **done})
    return dict(done)


async def run(params: dict, context: CoreContext) -> dict:
    return {
        "projects": {
            project: await check_project(context.engine, context.config, project)
            for project in params.get("projects") or []
        }
    }


__all__ = ["CRON", "JOB", "check_project", "run"]
