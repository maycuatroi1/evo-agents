"""The tool ``tasks__create`` of the hub's /mcp: a task an agent makes for the member it works for."""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from evo_agents.hub.plugin.calls import CoreContext
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.tasks.models.values import TasksError
from evo_agents.hub.server.tasks.service import agents

log = logging.getLogger(__name__)

RACE = "another task of the project took that number at the same moment: nothing was written; try again"


def _text(text: str, *, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "is_error": error}


async def create(params: dict, context: CoreContext) -> dict:
    assert context.engine is not None
    try:
        async with UnitOfWork(context.engine) as conn:
            made = await agents.create(conn, params, context)
            log.info(
                "task created by an agent", extra={"project": made.project, "task": made.ref, "run_id": context.run_id}
            )
            return _text(made.text)
    except TasksError as exc:
        return _text(f"error: {exc.message}", error=True)
    except HTTPException as exc:
        return _text(f"error: {exc.detail}", error=True)
    except IntegrityError:
        return _text(f"error: {RACE}", error=True)


__all__ = ["create"]
