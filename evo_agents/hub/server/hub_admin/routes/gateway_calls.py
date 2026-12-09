"""The route of a project's gateway call log: each model call its runs sent through the hub."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime

from evo_agents.hub.server.base.models import LOGIN_NAME, ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.hub_admin.models.dlp_policy import Kind
from evo_agents.hub.server.hub_admin.models.gateway_calls import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    CallAction,
    CallFilter,
    GatewayCalls,
    Surface,
)
from evo_agents.hub.server.hub_admin.service import gateway_calls as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["dlp"], responses={401: {"model": ErrorBody}})

Name = Annotated[str | None, Query(min_length=1, max_length=200)]


@router.get("/{project}/gateway-calls", responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}})
async def gateway_calls(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    login: Annotated[str | None, Query(pattern=LOGIN_NAME, description="the login that dispatched the run")] = None,
    model: Name = None,
    sink: Name = None,
    surface: Surface | None = None,
    action: CallAction | None = None,
    kind: Annotated[Kind | None, Query(description="calls in which the DLP policy found this kind")] = None,
    since: Annotated[AwareDatetime | None, Query(description="calls at or after this time")] = None,
    until: Annotated[AwareDatetime | None, Query(description="calls before this time")] = None,
    before: Annotated[int | None, Query(ge=1, description="calls older than this id: next_before of a page")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> GatewayCalls:
    """The project's model calls through the hub, newest first, for its admin: project, login, model, sink, the DLP
    findings by kind and the time of each, filtered and paged by ``before``."""
    wanted = CallFilter(login, model, sink, surface, action, kind, since, until)
    return await service.page(request.app.state.engine, user, project, wanted, before, limit)
