"""The routes of the effective autonomy, a person's preference and run reach (``docs/autonomy.md``)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from evo_agents.hub.server.autonomy.models.levels import (
    AutonomyView,
    PrefSet,
    PrefWritten,
    RunReach,
    RunReachSet,
    RunReachWritten,
)
from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.autonomy.service import levels as autonomy_store
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.orgs.models.chart import HANDLE_PATTERN, LOGIN_PATTERN
from evo_agents.hub.server.security import CurrentUser

Name = Annotated[str | None, Query(min_length=1, max_length=100)]
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 422)}

router = APIRouter(
    prefix="/v1/autonomy", tags=["autonomy"], dependencies=[route_autonomy.K12], responses={401: {"model": ErrorBody}}
)


@router.get("", response_model=AutonomyView, responses=REFUSALS)
async def show_autonomy(
    request: Request,
    user: CurrentUser,
    login: Annotated[str | None, Query(pattern=LOGIN_PATTERN)] = None,
    project: Name = None,
    agent: Annotated[str | None, Query(pattern=HANDLE_PATTERN)] = None,
    repo: Name = None,
) -> AutonomyView:
    """The effective autonomy of a person, alone or running an agent profile on a repo, with the source of each mode."""
    engine = request.app.state.engine
    return await autonomy_store.read_view(engine, user, login, project=project, agent=agent, repo=repo)


@router.put("/prefs", response_model=PrefWritten, responses=REFUSALS)
async def set_pref(request: Request, body: PrefSet, user: CurrentUser) -> PrefWritten:
    """The next revision of the caller's own preference; one above their ceilings is stored, the ceilings still
    decide."""
    return await autonomy_store.set_pref(request.app.state.engine, user, body)


@router.get("/run-reach", response_model=RunReach, responses=REFUSALS)
async def show_run_reach(request: Request, user: CurrentUser) -> RunReach:
    """The groups the caller's runs that run as them reach besides what every run's token reaches."""
    return await autonomy_store.read_run_reach(request.app.state.engine, user)


@router.put("/run-reach", response_model=RunReachWritten, responses=REFUSALS)
async def set_run_reach(request: Request, body: RunReachSet, user: CurrentUser) -> RunReachWritten:
    """Replace the caller's own run reach; an empty list clears it. The next request of each of their runs reads it."""
    return await autonomy_store.set_run_reach(request.app.state.engine, user, body)
