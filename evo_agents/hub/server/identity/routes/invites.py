"""Invite links that give a grant on a project or the right to register one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.identity.models.invites import (
    InviteAccept,
    InviteCreated,
    InvitePreview,
    InviteRequest,
    InviteRow,
)
from evo_agents.hub.server.identity.service import invites as service
from evo_agents.hub.server.identity.service.invites import register_right as register_right
from evo_agents.hub.server.paging import PAGED, WHOLE, Paging
from evo_agents.hub.server.security import SESSION_COOKIE, WEB, AdminUser, CurrentUser, Principal, admin, authenticate

InviteId = Annotated[int, Path(ge=1, le=2**63 - 1)]

router = APIRouter(
    prefix="/v1/admin/invites",
    tags=["admin"],
    dependencies=[Depends(admin)],
    responses={401: {"model": ErrorBody}, 403: {"model": ErrorBody}},
)
accept_router = APIRouter(prefix="/v1/invites", tags=["invites"], responses={401: {"model": ErrorBody}})


@router.post(
    "",
    status_code=201,
    response_model=InviteCreated,
    responses={404: {"model": ErrorBody}, 422: {"model": ErrorBody}},
)
async def create(request: Request, response: Response, body: InviteRequest, user: AdminUser) -> InviteCreated:
    """Make a one-time invite link; the answer holds its token, which the hub shows this once."""
    made = await service.create(request.app.state.engine, request.app.state.config, user, body)
    response.headers.update(NO_STORE)
    return made


@router.get("", response_model=list[InviteRow], responses=PAGED)
async def list_invites(request: Request, page: Paging = WHOLE) -> list[InviteRow]:
    """Every invite link, newest first, with its status; never a token."""
    return await service.list_invites(request.app.state.engine, page)


@router.post(
    "/{invite_id}/revoke", response_model=InviteRow, responses={404: {"model": ErrorBody}, 409: {"model": ErrorBody}}
)
async def revoke(request: Request, invite_id: InviteId, user: AdminUser) -> InviteRow:
    """Revoke an open link, or the unused right an accepted register link gave."""
    return await service.revoke(request.app.state.engine, user, invite_id)


async def _viewer(request: Request) -> Principal | None:
    session = request.cookies.get(SESSION_COOKIE)
    if not session:
        return None
    return await authenticate(request.app.state.engine, session, WEB, request.app.state.config)


@accept_router.post("/preview", response_model=InvitePreview, responses={404: {"model": ErrorBody}})
async def preview(request: Request, response: Response, body: InviteAccept) -> InvitePreview:
    """What an invite link gives, for its page: public, the token being the credential; never the login it is bound
    to, and its project and role only to someone it is for."""
    viewer = await _viewer(request)
    shown = await service.preview(request.app.state.engine, viewer, body.token)
    response.headers.update(NO_STORE)
    return shown


@accept_router.post(
    "/accept",
    response_model=InviteRow,
    responses={
        403: {"model": ErrorBody},
        404: {"model": ErrorBody},
        409: {"model": ErrorBody},
        410: {"model": ErrorBody, "description": "the link was accepted, revoked or has expired"},
    },
)
async def accept(request: Request, body: InviteAccept, user: CurrentUser) -> InviteRow:
    """Accept an invite link: a join link gives its grant, a register link the right to register one project."""
    return await service.accept(request.app.state.engine, user, body.token)
