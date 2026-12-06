"""The KG optimize loop of a project: measure, review, apply fixes and measure again (docs/kg.md)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.optimize import MAX_LISTED, OptimizeRun, OptimizeRuns
from evo_agents.hub.server.kg.service import optimize as service
from evo_agents.hub.server.kg.service.optimize import (  # noqa: F401 (collect, brief and the tests read them here)
    Measure,
    brief_facts,
    holds_review,
    link_agent_run,
    night_run,
    of_agent_run,
    with_lens,
)
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})


START_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409)}


@router.post(
    "/{project}/optimize",
    response_model=OptimizeRun,
    status_code=201,
    responses={200: {"model": OptimizeRun, "description": "a run is in flight already: that run"}, **START_REFUSALS},
)
async def start_optimize(request: Request, project: ProjectName, user: CurrentUser):
    """Start a KG optimize run of the project now, at any hour, under the charter's review cost cap: 201 with the
    new run, or 200 with the run in flight, as one runs at a time."""
    from fastapi.responses import JSONResponse

    found, started = await service.start_run(request.app.state.engine, user, project)
    if started:
        return found
    return JSONResponse(found.model_dump(mode="json"), status_code=200)


@router.get(
    "/{project}/optimize",
    response_model=OptimizeRuns,
    responses={code: {"model": ErrorBody} for code in (403, 404)},
)
async def list_optimize(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=50, description="the newest runs listed")] = MAX_LISTED,
) -> OptimizeRuns:
    """The project's KG optimize runs, newest first, with the one in flight and each run's report."""
    return await service.list_runs(request.app.state.engine, user, project, limit)


async def mcp_answer(request: Request, project: str, user, arguments: dict, *, sink: str) -> tuple[str, dict]:
    del sink
    action = arguments.get("action") or "start"
    if action not in ("start", "status"):
        raise HTTPException(422, "action is start or status")
    engine = request.app.state.engine
    if action == "status":
        found = await service.list_runs(engine, user, project, 5)
        text = (
            f"KG optimize run #{found.active.id} of project {project} is {found.active.state}"
            if found.active
            else f"no KG optimize run of project {project} is in flight"
        )
        return text, found.model_dump(mode="json")
    run, started = await service.start_run(engine, user, project)
    word = "started" if started else f"in flight already ({run.state})"
    text = f"KG optimize run #{run.id} of project {project} {word}: the hub measures it within a minute"
    return text, {"run": run.model_dump(mode="json"), "started": started}
