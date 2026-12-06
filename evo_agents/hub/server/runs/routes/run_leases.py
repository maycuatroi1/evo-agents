"""The owner's view of a run's leases: GET /v1/projects/{p}/runs/{id}/credentials, never a value (docs/credentials.md,
section What a run got)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.runs.models.run_leases import RunLease
from evo_agents.hub.server.runs.service import run_leases as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["runs"], responses={401: {"model": ErrorBody}})
REFUSALS = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}


@router.get("/{project}/runs/{run_id}/credentials", response_model=list[RunLease], responses=REFUSALS)
async def run_credentials(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> list[RunLease]:
    """Every lease the run got, given back or not, without a value; for the member who dispatched it."""
    return await service.run_credentials(request.app.state.engine, user, project, run_id, sink)
