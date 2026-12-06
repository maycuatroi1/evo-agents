"""The commands plugins add to the CLI (extension point ``cli``): GET /v1/cli/plugins."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, Response

from evo_agents.hub.server.plugins.service.commands import etag_of, plugin_commands
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/cli", tags=["plugins"])


@router.get(
    "/plugins",
    summary="The commands plugins add to the CLI",
    responses={
        200: {"description": "{version, plugins: [{id, version, commands}]}"},
        304: {"description": "unchanged"},
    },
)
async def cli_plugins(
    request: Request,
    user: CurrentUser,
    if_none_match: Annotated[str | None, Header(description="the ETag of the answer the CLI holds")] = None,
) -> Response:
    body = await plugin_commands(request.app.state.engine)
    etag = etag_of(body)
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if if_none_match is not None and etag in {tag.strip() for tag in if_none_match.split(",")}:
        return Response(status_code=304, headers=headers)
    return JSONResponse(body, headers=headers)
