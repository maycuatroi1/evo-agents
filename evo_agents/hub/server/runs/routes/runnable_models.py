"""The models of provider accounts a member may run in a project: GET /v1/projects/{project}/runnable-models
(docs/credentials.md, section Provider accounts)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.runs.models.runnable_models import RunnableModel
from evo_agents.hub.server.runs.service import runnable_models as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(
    prefix="/v1/projects",
    tags=["provider-accounts"],
    dependencies=[route_autonomy.K8],
    responses={401: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)


@router.get("/{project}/runnable-models", response_model=list[RunnableModel])
async def list_runnable_models(
    request: Request, project: ProjectName, user: CurrentUser, response: Response
) -> list[RunnableModel]:
    """The models of provider accounts the caller may run in ``project``, through the model gateway."""
    found = await service.list_runnable(request.app.state.engine, user, project)
    response.headers.update(NO_STORE)
    return found
