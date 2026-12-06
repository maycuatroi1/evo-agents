"""The caller's overview for the web's Home, GET /v1/me/overview: what waits for the caller, what runs and what ended
lately, over every project the caller holds a grant on."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models.overview import Overview
from evo_agents.hub.server.runs.service import overview as service
from evo_agents.hub.server.runs.service.overview import running_by_member  # noqa: F401 (org)
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/me", tags=["overview"], responses={401: {"model": ErrorBody}})


@router.get("/overview", response_model=Overview)
async def overview(request: Request, user: CurrentUser) -> Overview:
    """What waits for you, what runs and what ended lately, over the projects you hold a grant on."""
    wait = timedelta(seconds=request.app.state.config.decision_wait_seconds)
    return await service.overview(request.app.state.engine, user, wait)
