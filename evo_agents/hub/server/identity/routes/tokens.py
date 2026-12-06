"""The caller's own tokens: list them, revoke one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.tokens import MAX_ID, TokenRow
from evo_agents.hub.server.identity.service import tokens as service
from evo_agents.hub.server.security import WEB, CurrentUser, delete_session_cookie

router = APIRouter(prefix="/v1/tokens", tags=["tokens"], responses={401: {"model": ErrorBody}})


@router.get("", response_model=list[TokenRow])
async def list_tokens(
    request: Request,
    user: CurrentUser,
    include_inactive: Annotated[bool, Query(alias="all", description="also list revoked and expired tokens")] = False,
) -> list[TokenRow]:
    return await service.list_tokens(request.app.state.engine, user, include_inactive)


@router.delete("/{token_id}", status_code=204, response_class=Response, responses={404: {"model": ErrorBody}})
async def revoke(request: Request, user: CurrentUser, token_id: Annotated[int, Path(ge=1, le=MAX_ID)]) -> Response:
    """Revoke one of the caller's tokens; a worker token's worker is revoked with it."""
    await service.revoke(request.app.state.engine, request.app.state, user, token_id)
    response = Response(status_code=204)
    if token_id == user.token_id and user.kind == WEB:
        delete_session_cookie(response)
    return response
