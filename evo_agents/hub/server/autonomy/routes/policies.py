"""The routes of a project's autonomy policy and its revisions."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request

from evo_agents.hub.server.autonomy.models.policies import (
    MAX_REVISION,
    AutonomyPolicy,
    PolicyComparison,
    PolicyRevision,
    PolicyWrite,
    PolicyWritten,
)
from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.autonomy.service import policies
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser

REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404)}
WRITE_REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}
RevisionNumber = Annotated[int, Path(ge=1, le=MAX_REVISION)]

router = APIRouter(
    prefix="/v1/projects", tags=["policy"], dependencies=[route_autonomy.K12], responses={401: {"model": ErrorBody}}
)


@router.get("/{project}/policy", response_model=AutonomyPolicy, responses=REFUSALS)
async def show_policy(request: Request, project: ProjectName, user: CurrentUser) -> AutonomyPolicy:
    """The project's policy now: what its newest revision sets, and every key as it reads."""
    return await policies.read_policy(request.app.state.engine, user, project)


@router.put("/{project}/policy", response_model=PolicyWritten, responses=WRITE_REFUSALS)
async def write_policy(request: Request, project: ProjectName, body: PolicyWrite, user: CurrentUser) -> PolicyWritten:
    """Write the project's policy whole as its next revision; an admin of the project alone may."""
    return await policies.write_policy(request.app.state.engine, user, project, body)


@router.get("/{project}/policy/revisions", response_model=list[PolicyRevision], responses=REFUSALS)
async def policy_revisions(request: Request, project: ProjectName, user: CurrentUser) -> list[PolicyRevision]:
    """Every revision of the project's policy, the newest first, each with the keys whose value it changed."""
    return await policies.read_revisions(request.app.state.engine, user, project)


@router.get("/{project}/policy/revisions/{revision}", response_model=AutonomyPolicy, responses=REFUSALS)
async def show_policy_revision(
    request: Request, project: ProjectName, revision: RevisionNumber, user: CurrentUser
) -> AutonomyPolicy:
    """One revision of the project's policy whole."""
    return await policies.read_policy(request.app.state.engine, user, project, revision)


@router.get("/{project}/policy/compare", response_model=PolicyComparison, responses=REFUSALS)
async def compare_policy(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    from_revision: Annotated[
        int, Query(alias="from", ge=0, le=MAX_REVISION, description="the older revision; 0 for no policy")
    ],
    to_revision: Annotated[
        int | None, Query(alias="to", ge=0, le=MAX_REVISION, description="the newer revision; the newest when left out")
    ] = None,
) -> PolicyComparison:
    """The keys whose value differs between two revisions of the project's policy, each as it reads now."""
    engine = request.app.state.engine
    return await policies.read_comparison(engine, user, project, from_revision, to_revision)
