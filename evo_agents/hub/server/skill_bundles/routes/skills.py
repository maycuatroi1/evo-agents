"""The routes of global and project skills, for ``hub skills sync`` and worker pool nodes."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request

from evo_agents.hub.server.base.models import PROJECT_NAME, ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.paging import PAGED, WHOLE, Paging
from evo_agents.hub.server.security import AdminUser, CurrentUser, Principal
from evo_agents.hub.server.skill_bundles.models.skills import (
    SCOPES,
    SKILL_NAME,
    AudienceChange,
    BundleTicket,
    Published,
    PublishRequest,
    Skill,
    SkillAudience,
    SkillHistory,
)
from evo_agents.hub.server.skill_bundles.service import skills as service

log = logging.getLogger(__name__)

SkillName = Annotated[str, Path(pattern=SKILL_NAME, description="the skill's name, its directory in every runtime")]
VersionNumber = Annotated[int | None, Query(ge=1, le=2**31 - 1, description="default: the latest")]
READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}
PUBLISH_REFUSALS = {code: {"model": ErrorBody} for code in (403, 422, 503)}
BUNDLE_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 503)}
AUDIENCE_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}

router = APIRouter(prefix="/v1/skills", tags=["skills"], responses={401: {"model": ErrorBody}})
worker_router = APIRouter(prefix="/v1/worker/skills", tags=["worker protocol"], responses={401: {"model": ErrorBody}})


_writable = service.writable


def audiences(request: Request, user: Principal) -> tuple[str, ...]:
    return service.audiences(request.app.state.config, user)


@router.get("", response_model=list[Skill], responses={403: {"model": ErrorBody}, **PAGED})
async def list_skills(
    request: Request,
    user: CurrentUser,
    scope: Annotated[Literal[SCOPES] | None, Query(description="default: both")] = None,  # pyright: ignore[reportInvalidTypeForm]
    project: Annotated[str | None, Query(pattern=PROJECT_NAME, description="only this project's skills")] = None,
    page: Paging = WHOLE,
) -> list[Skill]:
    """The skills the caller sees, each with its latest version: the global ones of an audience the caller is in and
    those of every project the caller has a grant on."""
    state = request.app.state
    return await service.list_skills(state.engine, state.config, user, scope, project, page)


async def _history(request: Request, user: Principal, project: str | None, name: str) -> SkillHistory:
    return await service.history(request.app.state.engine, request.app.state.config, user, project, name)


@router.get("/global/{name}", response_model=SkillHistory, responses=READ_REFUSALS)
async def global_skill(request: Request, name: SkillName, user: CurrentUser) -> SkillHistory:
    """A global skill and every version of it."""
    return await _history(request, user, None, name)


@router.get("/projects/{project}/{name}", response_model=SkillHistory, responses=READ_REFUSALS)
async def project_skill(request: Request, project: ProjectName, name: SkillName, user: CurrentUser) -> SkillHistory:
    """A skill of a project and every version of it."""
    return await _history(request, user, project, name)


async def _publish(request: Request, user: Principal, project: str | None, name: str, body: PublishRequest):
    state = request.app.state
    return await service.publish(state.engine, state.blobs, state.config, user, project, name, body)


@router.post("/global/{name}/versions", response_model=Published, responses=PUBLISH_REFUSALS)
async def publish_global(request: Request, name: SkillName, body: PublishRequest, user: CurrentUser) -> Published:
    """A new version of a global skill from a committed bundle (a hub admin only)."""
    return await _publish(request, user, None, name, body)


@router.post("/projects/{project}/{name}/versions", response_model=Published, responses=PUBLISH_REFUSALS)
async def publish_project(
    request: Request, project: ProjectName, name: SkillName, body: PublishRequest, user: CurrentUser
) -> Published:
    """A new version of a skill of a project from a bundle the project committed."""
    return await _publish(request, user, project, name, body)


@router.put("/global/{name}/audience", response_model=SkillAudience, responses=AUDIENCE_REFUSALS)
async def set_audience(request: Request, name: SkillName, body: AudienceChange, user: AdminUser) -> SkillAudience:
    """Who reads a global skill: every signed-in member, or hub admins alone (a hub admin only). A change adds one
    audit row; the audience it has already changes nothing."""
    return await service.set_audience(request.app.state.engine, user, name, body.audience)


async def _bundle(request: Request, user: Principal, project: str | None, name: str, version: int | None):
    state = request.app.state
    return await service.bundle(state.engine, state.blobs, state.config, user, project, name, version)


@router.get("/global/{name}/bundle", response_model=BundleTicket, responses=BUNDLE_REFUSALS)
async def global_bundle(request: Request, name: SkillName, user: CurrentUser, version: VersionNumber = None):
    """A short-lived presigned GET of a global skill's bundle, with the SHA-256 to check it against."""
    return await _bundle(request, user, None, name, version)


@router.get("/projects/{project}/{name}/bundle", response_model=BundleTicket, responses=BUNDLE_REFUSALS)
async def project_bundle(
    request: Request, project: ProjectName, name: SkillName, user: CurrentUser, version: VersionNumber = None
):
    """A short-lived presigned GET of a project skill's bundle, for its members only (403 for anyone else)."""
    return await _bundle(request, user, project, name, version)


@worker_router.get("", response_model=list[Skill], responses={403: {"model": ErrorBody}, **PAGED})
async def worker_skills(request: Request, user: CurrentUser, page: Paging = WHOLE) -> list[Skill]:
    """The global skills the owner of the pool node whose token made the request reads, each with its latest
    version: what ``hub skills sync`` writes on a machine without a project."""
    return await service.worker_skills(request.app.state.engine, request.app.state.config, user, page)


@worker_router.get("/global/{name}/bundle", response_model=BundleTicket, responses=BUNDLE_REFUSALS)
async def worker_bundle(request: Request, name: SkillName, user: CurrentUser, version: VersionNumber = None):
    """A short-lived presigned GET of a global skill's bundle for a pool node, as GET /v1/skills/global/{name}/bundle
    answers its owner."""
    state = request.app.state
    return await service.worker_bundle(state.engine, state.blobs, state.config, user, name, version)
