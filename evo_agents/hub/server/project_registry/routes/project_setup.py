"""What a project has set up of its features: the menu hides a feature that is not, and Project settings lists it."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.project_registry.models.project_setup import ProjectSetup
from evo_agents.hub.server.project_registry.service import project_setup as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["projects"], responses={401: {"model": ErrorBody}})


@router.get("/{project}/setup", response_model=ProjectSetup, responses={404: {"model": ErrorBody}})
async def setup(request: Request, project: ProjectName, user: CurrentUser) -> ProjectSetup:
    """Whether each feature of the project is set up or holds data, for any member of the project."""
    return await service.setup(request.app.state.engine, user, project)
