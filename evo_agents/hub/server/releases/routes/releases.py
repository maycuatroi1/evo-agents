"""The routes of a project's daily release (``docs/releases.md``)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.releases.models.releases import (
    MAX_CYCLES,
    MAX_CYCLES_OFFSET,
    SHOWN_CYCLES,
    ReleaseCheck,
    ReleaseCycleList,
    ReleaseScheduleWrite,
    ReleaseStatus,
)
from evo_agents.hub.server.releases.service import releases as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["releases"], responses={401: {"model": ErrorBody}})

WRITES = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}, 409: {"model": ErrorBody}}
READS = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}


@router.get("/{project}/releases", response_model=ReleaseStatus, responses=READS)  # pyright: ignore[reportArgumentType]
async def status(request: Request, project: ProjectName, user: CurrentUser) -> ReleaseStatus:
    """Where the project's daily release stands: its schedule, its latest checks and the cycle open now."""
    return await service.status(request.app.state.engine, user, project)


@router.get("/{project}/releases/cycles", response_model=ReleaseCycleList, responses=READS)  # pyright: ignore[reportArgumentType]
async def ended_cycles(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=MAX_CYCLES, description="the cycles of one page")] = SHOWN_CYCLES,
    offset: Annotated[int, Query(ge=0, le=MAX_CYCLES_OFFSET, description="the cycles before the page")] = 0,
) -> ReleaseCycleList:
    """The project's release cycles that ended, published or closed, newest first, each with its runs and tags."""
    return await service.ended(request.app.state.engine, user, project, limit, offset)


@router.put(
    "/{project}/releases/schedule", response_model=ReleaseStatus, responses={**WRITES, 422: {"model": ErrorBody}}
)
async def set_schedule(
    request: Request, project: ProjectName, body: ReleaseScheduleWrite, user: CurrentUser
) -> ReleaseStatus:
    """Set the project's release schedule; the caller becomes its owner."""
    return await service.set_schedule(request.app.state.engine, user, project, body)


@router.post("/{project}/releases/pause", response_model=ReleaseStatus, responses=WRITES)  # pyright: ignore[reportArgumentType]
async def pause(request: Request, project: ProjectName, user: CurrentUser) -> ReleaseStatus:
    """Pause the release schedule, cancel the release runs still queued and close an open cycle left idle."""
    return await service.pause(request.app.state.engine, user, project)


@router.post("/{project}/releases/resume", response_model=ReleaseStatus, responses=WRITES)  # pyright: ignore[reportArgumentType]
async def resume(request: Request, project: ProjectName, user: CurrentUser) -> ReleaseStatus:
    """Let the release schedule check again."""
    return await service.resume(request.app.state.engine, user, project)


@router.post("/{project}/releases/run", response_model=ReleaseCheck, responses=WRITES)  # pyright: ignore[reportArgumentType]
async def run_now(request: Request, project: ProjectName, user: CurrentUser) -> ReleaseCheck:
    """Check now, through the gates of the daily check, and answer the check."""
    return await service.run_now(request.app.state.engine, request.app.state.github_app, user, project)
