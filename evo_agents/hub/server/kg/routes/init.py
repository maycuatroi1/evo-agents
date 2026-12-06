"""The kg_init run, in which the Curator configures a project's graph from its data profile (docs/kg.md)."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.init import (
    MAX_LISTED,
    DecisionBody,
    DecisionOut,
    InitAll,
    InitRun,
    InitRuns,
)
from evo_agents.hub.server.kg.service import init as service
from evo_agents.hub.server.security import CurrentUser, admin

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})
admin_router = APIRouter(
    prefix="/v1/admin", tags=["admin"], dependencies=[Depends(admin)], responses={401: {"model": ErrorBody}}
)


REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}


@router.post(
    "/{project}/init",
    response_model=InitRun,
    status_code=201,
    responses={200: {"model": InitRun, "description": "a run is in flight already: that run"}, **REFUSALS},
)
async def start_init(request: Request, project: ProjectName, user: CurrentUser):
    """Ask for a kg_init run of the project now: 201 with the new run, or 200 with the run in flight."""
    from fastapi.responses import JSONResponse

    found, started = await service.start(request.app.state.engine, user, project)
    if started:
        return found
    return JSONResponse(found.model_dump(mode="json"), status_code=200)


@router.get("/{project}/init", response_model=InitRuns, responses={code: {"model": ErrorBody} for code in (403, 404)})
async def list_init(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=50, description="the newest runs listed")] = MAX_LISTED,
) -> InitRuns:
    """The project's kg_init runs, newest first, with the one in flight, its decisions and its report."""
    return await service.listing(request.app.state.engine, user, project, limit)


@router.post("/{project}/init/{run_id}/decision", response_model=DecisionOut, responses=REFUSALS)
async def decide_init(request: Request, project: ProjectName, run_id: int, body: DecisionBody, user: CurrentUser):
    """Record the Curator's decision of a kg_init run: validated, then applied (the strategy and settings, with the
    reasons and figures kept in the settings' history, a rebuild queued when needed)."""
    return DecisionOut(**await service.record_decision(request.app.state.engine, user, project, run_id, body.decision))


@admin_router.post("/kg-init", response_model=InitAll, status_code=201)
async def start_init_all(request: Request, user: CurrentUser) -> InitAll:
    """Queue a kg_init run for every project with a knowledge config (an admin's)."""
    return await service.start_all(request.app.state.engine, user)
