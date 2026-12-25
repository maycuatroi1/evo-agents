"""Configuring and manually triggering the entities step of a project's graph from the web."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.kg.models.entities_setup import SetupBody, SetupConfigBody, SetupOut
from evo_agents.hub.server.kg.routes.push import REFUSALS
from evo_agents.hub.server.kg.service import entities_setup as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses=REFUSALS)


@router.get("/{project}/entities/setup", response_model=SetupOut)
async def get_setup(request: Request, project: ProjectName, user: CurrentUser) -> SetupOut:
    """Whether the project's builds read entities, which model is configured, and what a click would do."""
    return await service.setup(request.app.state.engine, user, project)


@router.put("/{project}/entities/setup", response_model=SetupOut)
async def put_setup(request: Request, project: ProjectName, body: SetupConfigBody, user: CurrentUser) -> SetupOut:
    """Save entity extraction model, pricing, cost ceiling or manual mode without queueing a build."""
    return await service.configure(request.app.state.engine, user, project, body)


@router.post("/{project}/entities/setup", status_code=202, response_model=SetupOut)
async def post_setup(request: Request, project: ProjectName, body: SetupBody, user: CurrentUser) -> SetupOut:
    """Apply any model settings, turn the entities step on when off, and queue one manual extraction build."""
    state = request.app.state
    return await service.turn_on(state.engine, state.jobs, user, project, body)
