"""The route GET /v1/me/capacity, which reads through ``evo_agents.hub.server.accounts.service.capacity``; that module
says what it gives."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evo_agents.hub.server.accounts.models.capacity import REFUSALS, Capacity
from evo_agents.hub.server.accounts.service import capacity as service
from evo_agents.hub.server.identity.models.auth import NO_STORE
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/me", tags=["accounts"], responses=REFUSALS)


@router.get("/capacity", response_model=Capacity)
async def my_capacity(request: Request, user: CurrentUser, response: Response) -> Capacity:
    """The room the caller's model accounts have left, by pool, from the usage the hub stored; the accounts the caller
    owns and those shared with them, never a name."""
    found = await service.read(request.app.state.engine, user)
    response.headers.update(NO_STORE)
    return found
