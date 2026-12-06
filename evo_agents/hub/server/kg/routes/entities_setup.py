"""Turning on the entities step of a project's graph from the web."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.kg.models.entities_setup import SetupOut
from evo_agents.hub.server.kg.models.settings import MAX_REASON_CHARS
from evo_agents.hub.server.kg.routes.push import REFUSALS
from evo_agents.hub.server.kg.service import entities_setup as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses=REFUSALS)


class SetupBody(BaseModel):
    reason: str | None = Field(None, max_length=MAX_REASON_CHARS)


@router.get("/{project}/entities/setup", response_model=SetupOut)
async def get_setup(request: Request, project: ProjectName, user: CurrentUser) -> SetupOut:
    """Whether the project's builds read entities, and what a click would do."""
    return await service.setup(request.app.state.engine, user, project)


@router.post("/{project}/entities/setup", status_code=202, response_model=SetupOut)
async def post_setup(request: Request, project: ProjectName, body: SetupBody, user: CurrentUser) -> SetupOut:
    """Turn the entities step on when it is off, then queue a build that reads the entities."""
    state = request.app.state
    return await service.turn_on(state.engine, state.jobs, user, project, body.reason)
