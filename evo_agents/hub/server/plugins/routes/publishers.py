"""The publishers whose signed plugin bundles the hub accepts, for hub admins (``docs/market.md``)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plugins.models.publishers import PluginPublisher, PublisherTrustIn
from evo_agents.hub.server.plugins.service.publishers import all_publishers, remove_and_list, trust_and_list
from evo_agents.hub.server.security import AdminUser, admin

router = APIRouter(
    prefix="/v1/plugin-publishers",
    tags=["plugins"],
    dependencies=[Depends(admin)],
    responses={401: {"model": ErrorBody}, 403: {"model": ErrorBody}},
)


@router.get("", response_model=list[PluginPublisher])
async def publishers(request: Request) -> list[PluginPublisher]:
    """The publishers this hub trusts: the operator's in the order EVO_HUB_PLUGIN_PUBLISHERS names them, then those
    only hub admins trusted."""
    return await all_publishers(request.app.state.engine, request.app.state.config)


@router.post("", response_model=list[PluginPublisher], responses={409: {"model": ErrorBody}, 422: {"model": ErrorBody}})
async def add_publisher(request: Request, body: PublisherTrustIn, user: AdminUser) -> list[PluginPublisher]:
    """Trust ``signer`` to sign the plugins of ``publisher``; nothing changes when the hub trusts it already."""
    state = request.app.state
    return await trust_and_list(state.engine, user, state.config, body.publisher, body.signer, body.note)


@router.delete("/{entry_id}", response_model=list[PluginPublisher], responses={404: {"model": ErrorBody}})
async def remove_publisher(
    request: Request, entry_id: Annotated[int, Path(ge=1)], user: AdminUser
) -> list[PluginPublisher]:
    """Stop trusting a signer hub admins trusted; a plugin it signed stays installed, and installing or upgrading
    it again is refused until something the hub trusts signs it."""
    return await remove_and_list(request.app.state.engine, user, request.app.state.config, entry_id)
