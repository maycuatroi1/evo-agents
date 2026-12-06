"""A hub admin's routes that name the shared KG pool."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.shared_pool_api import KgSharedPool, KgSharedPoolSet
from evo_agents.hub.server.kg.service import shared_pool_api as service
from evo_agents.hub.server.security import AdminUser, admin

REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (404, 422)}

router = APIRouter(
    prefix="/v1/admin/kg-pool",
    tags=["admin"],
    dependencies=[Depends(admin)],
    responses={401: {"model": ErrorBody}, 403: {"model": ErrorBody}},
)


@router.get("", response_model=KgSharedPool)
async def show_kg_pool(request: Request) -> KgSharedPool:
    """The shared KG pool, its owner and the projects it serves."""
    return await service.show(request.app.state.engine)


@router.put("", response_model=KgSharedPool, responses=REFUSALS)
async def set_kg_pool(request: Request, body: KgSharedPoolSet, user: AdminUser) -> KgSharedPool:
    """Name a member's pool the shared KG pool, in place of the one named before."""
    return await service.name(request.app.state.engine, user, body.owner, body.pool)


@router.delete("", response_model=KgSharedPool)
async def clear_kg_pool(request: Request, user: AdminUser) -> KgSharedPool:
    """Name no shared KG pool."""
    return await service.clear(request.app.state.engine, user)
