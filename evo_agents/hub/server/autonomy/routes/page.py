"""What the web's autonomy pages read."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.autonomy.models.page import AutonomySettings, OrgAutonomy
from evo_agents.hub.server.autonomy.service.page import read_org_autonomy, read_settings
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/autonomy", tags=["autonomy"], responses={401: {"model": ErrorBody}})


@router.get("/settings", response_model=AutonomySettings, responses={403: {"model": ErrorBody}})
async def show_settings(request: Request, user: CurrentUser) -> AutonomySettings:
    """The caller's own autonomy, preference, ceiling, stop and 30-day figures, for the web's settings page."""
    return await read_settings(request.app.state.engine, user)


@router.get("/org", response_model=OrgAutonomy, responses={403: {"model": ErrorBody}})
async def show_org_autonomy(request: Request, user: CurrentUser) -> OrgAutonomy:
    """Every seat's effective mode of each class, and the stops that hold, for the web's org page."""
    return await read_org_autonomy(request.app.state.engine, user)
