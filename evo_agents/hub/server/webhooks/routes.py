"""The admin routes of a project's outbound webhooks."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.autonomy.service import guards as route_autonomy
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser
from evo_agents.hub.server.webhooks.models import (
    NO_STORE,
    DeliveryState,
    Webhook,
    WebhookCreate,
    WebhookCreated,
    WebhookDelivery,
    WebhookSecret,
    WebhookUpdate,
)
from evo_agents.hub.server.webhooks.service import hooks

router = APIRouter(prefix="/v1/projects", tags=["webhooks"], responses={401: {"model": ErrorBody}})


@router.get("/{project}/webhooks", responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}})
async def list_webhooks(request: Request, project: ProjectName, user: CurrentUser) -> list[Webhook]:
    """The project's outbound webhooks, with how many deliveries of each wait and failed."""
    return await hooks.list_webhooks(request.app.state.engine, user, project)


@router.post(
    "/{project}/webhooks",
    status_code=201,
    responses={
        403: {"model": ErrorBody},
        404: {"model": ErrorBody},
        409: {"model": ErrorBody},
        503: {"model": ErrorBody},
    },
    dependencies=[route_autonomy.K8],
)
async def create_webhook(
    request: Request, response: Response, project: ProjectName, body: WebhookCreate, user: CurrentUser
) -> WebhookCreated:
    """Add an outbound webhook; its signing secret is in this answer alone."""
    state = request.app.state
    made = await hooks.create_webhook(state.engine, state.sealer, state.config, user, project, body)
    response.headers.update(NO_STORE)
    return made


@router.patch(
    "/{project}/webhooks/{webhook_id}",
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
    dependencies=[route_autonomy.K8],
)
async def update_webhook(
    request: Request, project: ProjectName, webhook_id: int, body: WebhookUpdate, user: CurrentUser
) -> Webhook:
    """Change a webhook's URL, events or switch; a webhook turned off fails what it left pending."""
    return await hooks.update_webhook(request.app.state.engine, user, project, webhook_id, body)


@router.post(
    "/{project}/webhooks/{webhook_id}/rotate-secret",
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}, 503: {"model": ErrorBody}},
    dependencies=[route_autonomy.K8],
)
async def rotate_secret(
    request: Request, response: Response, project: ProjectName, webhook_id: int, user: CurrentUser
) -> WebhookSecret:
    """Give a webhook a new signing secret, in this answer alone; the old one signs nothing from now on."""
    state = request.app.state
    made = await hooks.rotate_secret(state.engine, state.sealer, state.config, user, project, webhook_id)
    response.headers.update(NO_STORE)
    return made


@router.delete(
    "/{project}/webhooks/{webhook_id}",
    status_code=204,
    response_class=Response,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
    dependencies=[route_autonomy.K8],
)
async def delete_webhook(request: Request, project: ProjectName, webhook_id: int, user: CurrentUser) -> Response:
    """Delete a webhook with its outbox."""
    await hooks.delete_webhook(request.app.state.engine, user, project, webhook_id)
    return Response(status_code=204)


@router.get(
    "/{project}/webhooks/{webhook_id}/deliveries", responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}}
)
async def list_deliveries(
    request: Request, project: ProjectName, webhook_id: int, user: CurrentUser, state: DeliveryState | None = None
) -> list[WebhookDelivery]:
    """A webhook's latest deliveries, newest first: their state, tries, last HTTP status and kind of error.

    `state` keeps only the deliveries in that state, e.g. `failed`.
    """
    return await hooks.list_deliveries(request.app.state.engine, user, project, webhook_id, state)


@router.post(
    "/{project}/webhooks/{webhook_id}/deliveries/{delivery_id}/redeliver",
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}, 409: {"model": ErrorBody}},
    dependencies=[route_autonomy.K8],
)
async def redeliver(
    request: Request, project: ProjectName, webhook_id: int, delivery_id: int, user: CurrentUser
) -> WebhookDelivery:
    """Send a failed delivery again: it is pending once more, with its id, event and body, and a fresh set of tries."""
    return await hooks.redeliver(request.app.state.engine, user, project, webhook_id, delivery_id)
