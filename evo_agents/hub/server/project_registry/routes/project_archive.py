"""Archiving and unarchiving a project (``docs/hub.md``, An archived project)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.project_registry.models.projects import Project
from evo_agents.hub.server.project_registry.service import project_archive as service
from evo_agents.hub.server.project_registry.service.project_archive import Archived as Archived
from evo_agents.hub.server.sandbox import SandboxSet
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409)}

router = APIRouter(prefix="/v1/projects", tags=["projects"], responses={401: {"model": ErrorBody}})


@router.post("/{project}/archive", response_model=Project, responses=REFUSALS)
async def archive(request: Request, project: ProjectName, user: CurrentUser) -> Project:
    """Archive the project: it takes no new run, kg push or build, and nothing the hub schedules runs for it."""
    changed, found = await service.archive(request.app.state.engine, user, project, archive=True)
    log.info("project archived", extra={"project": project, "login": user.login, "changed": changed})
    return found


@router.post("/{project}/unarchive", response_model=Project, responses=REFUSALS)
async def unarchive(request: Request, project: ProjectName, user: CurrentUser) -> Project:
    """Make the archived project live again: its night shift, Loop and plugins' jobs run again as they are set."""
    changed, found = await service.archive(request.app.state.engine, user, project, archive=False)
    log.info("project unarchived", extra={"project": project, "login": user.login, "changed": changed})
    return found


@router.put("/{project}/sandbox", response_model=Project, responses=REFUSALS)
async def set_sandbox(request: Request, body: SandboxSet, project: ProjectName, user: CurrentUser) -> Project:
    """Flag the project as sandbox, or clear the flag: a sandboxed project leaves the lists people see and keeps running."""
    changed, found = await service.set_sandboxed(request.app.state.engine, user, project, body.sandboxed)
    log.info(
        "project sandbox",
        extra={"project": project, "login": user.login, "sandboxed": body.sandboxed, "changed": changed},
    )
    return found
