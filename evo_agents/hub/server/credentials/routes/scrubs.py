"""The routes of the scrubs of a leaked value, POST and GET under /v1/projects/{project}/secret-scrubs
(``service.scrubs``)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.credentials.models.scrubs import ScrubId, SecretScrub, SecretScrubRequest
from evo_agents.hub.server.credentials.service import scrubs, secrets
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(
    prefix="/v1/projects", tags=["secrets"], dependencies=[route_autonomy.K8], responses={401: {"model": ErrorBody}}
)

REFUSALS = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}


@router.post(
    "/{project}/secret-scrubs",
    status_code=201,
    response_model=SecretScrub,
    responses={**REFUSALS, 422: {"model": ErrorBody}, 503: {"model": ErrorBody}},
)
async def scrub_value(
    request: Request, project: ProjectName, body: SecretScrubRequest, user: CurrentUser, response: Response
) -> SecretScrub:
    """Replace a leaked value with *** in what the hub keeps of the project, and scan its transcripts for it."""
    sealer = secrets.sealer_of(request)
    value = body.value.get_secret_value()
    found = await scrubs.start(request.app.state.engine, request.app.state.jobs, sealer, user, project, value)
    response.headers.update(NO_STORE)
    return found


@router.get("/{project}/secret-scrubs/{scrub_id}", response_model=SecretScrub, responses=REFUSALS)
async def show_scrub(
    request: Request, project: ProjectName, scrub_id: ScrubId, user: CurrentUser, response: Response
) -> SecretScrub:
    """A scrub of the project: the rows it masked and, once its scan is done, the sessions that hold the value."""
    found = await scrubs.show(request.app.state.engine, user, project, scrub_id)
    response.headers.update(NO_STORE)
    return found
