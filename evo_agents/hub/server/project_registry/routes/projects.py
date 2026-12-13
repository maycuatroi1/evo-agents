"""Registering a project, the projects a caller sees, and their access to one."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Query, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.paging import PAGED, WHOLE, Paging
from evo_agents.hub.server.project_registry.models.projects import REFUSALS, Project, Registered, Registration
from evo_agents.hub.server.project_registry.service import projects as service
from evo_agents.hub.server.sandbox import ShowSandbox
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/projects", tags=["projects"], responses={401: {"model": ErrorBody}})


@router.get("", response_model=list[Project], responses=PAGED)
async def list_projects(
    request: Request,
    user: CurrentUser,
    page: Paging = WHOLE,
    archived: Annotated[bool, Query(description="list the archived projects too")] = False,
    sandbox: ShowSandbox = None,
) -> list[Project]:
    return await service.list_projects(request.app.state.engine, user, page, archived, sandbox)


@router.get("/{project}", response_model=Project, responses={404: {"model": ErrorBody}})
async def show(request: Request, project: ProjectName, user: CurrentUser) -> Project:
    return await service.show(request.app.state.engine, user, project)


@router.put("/{project}", response_model=Registered, responses=REFUSALS)
async def register(request: Request, body: Registration, project: ProjectName, user: CurrentUser) -> Registered:
    """Register ``project`` from its harness, or bring the hub's copy up to date with it."""
    done = await service.register(request.app.state.engine, user, project, body)
    outcome = "registered" if done.created else "updated" if done.changed else "unchanged"
    log.info("project registration", extra={"project": project, "outcome": outcome, "login": user.login})
    return done
