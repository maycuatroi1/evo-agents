"""A notice from an isolated plugin to the members of a project (``docs/plugins.md``, Notifications from a plugin)."""

from __future__ import annotations

from functools import partial

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plugins.models.notify import (
    PluginNoticeIn,
    PluginNoticeSent,
    PluginNoticeSettle,
    PluginNoticeSettled,
)
from evo_agents.hub.server.plugins.service.notify import check_body, send_as, settle_as
from evo_agents.hub.server.runs.service.task_dispatch import plugin_of_request

REFUSALS = {code: {"model": ErrorBody} for code in (401, 403, 422)}

router = APIRouter(prefix="/v1/plugin-api", tags=["plugin api"], responses={401: {"model": ErrorBody}})


@router.post("/projects/{project}/notifications", status_code=201, response_model=PluginNoticeSent, responses=REFUSALS)  # pyright: ignore[reportArgumentType]
async def send_notice(
    request: Request, response: Response, project: ProjectName, body: PluginNoticeIn
) -> PluginNoticeSent:
    """Send a notice to members of the project, as the plugin whose token the request carries."""
    check_body(body)
    sent = await send_as(request.app.state.engine, partial(plugin_of_request, request), project, body)
    if sent.duplicate:
        response.status_code = 200
    return sent


@router.post(
    "/projects/{project}/notifications/settle",
    response_model=PluginNoticeSettled,
    responses=REFUSALS,  # pyright: ignore[reportArgumentType]
)
async def settle_notice(request: Request, project: ProjectName, body: PluginNoticeSettle) -> PluginNoticeSettled:
    """Settle the open items of a notice that asked (`ask` with `key`): what it asked was decided."""
    return await settle_as(request.app.state.engine, partial(plugin_of_request, request), project, body)
