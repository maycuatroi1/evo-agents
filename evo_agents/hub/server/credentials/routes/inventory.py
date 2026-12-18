"""The route of every member's credentials for a hub admin, GET /v1/admin/credentials (``service.inventory``)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from evo_agents.hub.server.base.models import LOGIN_NAME, PROJECT_NAME
from evo_agents.hub.server.credentials.models.inventory import INVENTORY_KINDS, INVENTORY_STATES, AdminCredential
from evo_agents.hub.server.credentials.service import inventory
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.security import AdminUser, admin

router = APIRouter(
    prefix="/v1/admin",
    tags=["admin"],
    dependencies=[Depends(admin)],
    responses={401: {"model": ErrorBody}, 403: {"model": ErrorBody}},
)


@router.get("/credentials", response_model=list[AdminCredential])
async def admin_credentials(
    request: Request,
    user: AdminUser,
    response: Response,
    owner: Annotated[str | None, Query(pattern=LOGIN_NAME, description="one member's credentials, any case")] = None,
    project: Annotated[
        str | None, Query(pattern=PROJECT_NAME, description="those bound to the project, or of its agents")
    ] = None,
    kind: Literal[INVENTORY_KINDS] | None = None,  # pyright: ignore[reportInvalidTypeForm]
    state: Literal[INVENTORY_STATES] | None = None,  # pyright: ignore[reportInvalidTypeForm]
) -> list[AdminCredential]:
    """The credentials of every member and agent, by owner then name, without their values; each read is audited as
    credential.admin_list. A hub admin reads, changes or deletes another member's secret through no route."""
    found = await inventory.credentials(request.app.state.engine, user, owner, project, kind, state)
    response.headers.update(NO_STORE)
    return found
