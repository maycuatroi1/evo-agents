"""The admin console routes: the audit trail, every user's tokens, and revoking them."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import AwareDatetime

from evo_agents.hub.server.base.models import LOGIN_NAME, PROJECT_NAME
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.hub_admin.models.admin import TOKEN_EXPIRING_DAYS, TOKEN_UNUSED_DAYS
from evo_agents.hub.server.hub_admin.models.admin_console import (
    ACTION_NAME,
    CURSOR_HELP,
    DEFAULT_LIMIT,
    INVALID,
    MAX_ID,
    MAX_LIMIT,
    AuditPage,
    TokenFilter,
    TokenPage,
)
from evo_agents.hub.server.hub_admin.service import admin_console as service
from evo_agents.hub.server.security import WEB, AdminUser, admin, delete_session_cookie
from evo_agents.hub.server.workers.service import workers

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/v1/admin",
    tags=["admin"],
    dependencies=[Depends(admin)],
    responses={401: {"model": ErrorBody}, 403: {"model": ErrorBody}},
)

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="rows per page")]
CursorParam = Annotated[str | None, Query(min_length=1, max_length=200, description=CURSOR_HELP)]


@router.get("/audit", response_model=AuditPage, responses=INVALID)
async def audit_trail(
    request: Request,
    actor: Annotated[str | None, Query(pattern=LOGIN_NAME, description="a login, any case")] = None,
    action: Annotated[str | None, Query(pattern=ACTION_NAME, description="an action, such as grant.put")] = None,
    project: Annotated[str | None, Query(pattern=PROJECT_NAME)] = None,
    since: Annotated[AwareDatetime | None, Query(description="rows at or after this time")] = None,
    until: Annotated[AwareDatetime | None, Query(description="rows before this time")] = None,
    cursor: CursorParam = None,
    limit: Limit = DEFAULT_LIMIT,
) -> AuditPage:
    """The audit trail, newest first, filtered and paged by cursor."""
    return await service.audit_page(request.app.state.engine, actor, action, project, since, until, cursor, limit)


@router.get("/audit/actions", response_model=list[str])
async def audit_actions(request: Request) -> list[str]:
    """Every action the trail holds at least one row of, in alphabetical order, for the action filter."""
    return await service.audit_actions(request.app.state.engine)


@router.get("/tokens", response_model=TokenPage, responses=INVALID)
async def all_tokens(
    request: Request,
    user: AdminUser,
    login: Annotated[str | None, Query(pattern=LOGIN_NAME, description="one user's tokens, any case")] = None,
    kind: Literal["machine", "web", "worker", "run"] | None = None,
    state: Annotated[
        TokenFilter,
        Query(
            description=f"live tokens unless set; expiring: live ones expiring within {TOKEN_EXPIRING_DAYS} days; "
            f"unused: not revoked and unused for {TOKEN_UNUSED_DAYS} days"
        ),
    ] = "active",
    cursor: CursorParam = None,
    limit: Limit = DEFAULT_LIMIT,
) -> TokenPage:
    """The tokens and web sessions of every user, newest first, paged by cursor."""
    engine = request.app.state.engine
    return await service.token_page(engine, user, login, kind, state, cursor, limit)


@router.delete(
    "/tokens/{token_id}",
    status_code=204,
    response_class=Response,
    responses={404: {"model": ErrorBody}, 409: {"model": ErrorBody}},
)
async def revoke_any_token(
    request: Request, user: AdminUser, token_id: Annotated[int, Path(ge=1, le=MAX_ID)]
) -> Response:
    """Revoke a token or web session of any user; a worker token's worker is revoked with it."""
    worker, released = await service.revoke_any_token(request.app.state.engine, user, token_id)
    if worker:
        log.info("worker revoked", extra={"worker_id": worker[0], "by": user.login, "runs_released": released})
        await workers.revoke_leased_tokens(request.app.state, worker[0])
    response = Response(status_code=204)
    if token_id == user.token_id and user.kind == WEB:
        delete_session_cookie(response)
    return response
