"""The route of an access check, POST /v1/projects/{project}/access-check (``service.access_check``)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.credentials.models.access_check import AccessAsk, AccessCheck
from evo_agents.hub.server.credentials.service.access_check import access_check
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["accounts"], responses={401: {"model": ErrorBody}})


@router.post(
    "/{project}/access-check",
    response_model=AccessCheck,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}, 409: {"model": ErrorBody}},
)
async def check_access(
    project: ProjectName, ask: AccessAsk, request: Request, user: CurrentUser, response: Response
) -> AccessCheck:
    """The account a run dispatched now in the project would get for one variable, or why it would get none, with
    each step of the resolver: hand pick, the agent's own account, its pool, your Default pool, a share and the
    project's read secret. It needs what dispatching a run needs, the writer role and a seat, and it leases,
    records, audits and rotates nothing."""
    found = await access_check(request.app.state.engine, user, project, ask)
    response.headers.update(NO_STORE)
    return found
