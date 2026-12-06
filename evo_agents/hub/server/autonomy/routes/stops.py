"""The routes of the autonomy stop S4: stop, lift and preview."""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Query, Request

from evo_agents.hub.server.autonomy.models.page import StopPreview
from evo_agents.hub.server.autonomy.models.stops import StopSet, StopView
from evo_agents.hub.server.autonomy.service import stops
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409, 422)}

router = APIRouter(prefix="/v1/autonomy/stops", tags=["autonomy"], responses={401: {"model": ErrorBody}})


@router.post("", response_model=StopView, status_code=201, responses=REFUSALS)
async def stop_autonomy(request: Request, body: StopSet, user: CurrentUser) -> StopView:
    """Stop the runs of a person, a unit or the hub, and hold new ones until the stop is lifted."""
    view = await stops.write_stop(request.app.state.engine, user, body)
    await stops.revoke(request.app.state, view.runs)
    log.info("autonomy stopped", extra={"stop": view.id, "target": view.target, "runs": len(view.runs)})
    return view


@router.post("/lift", response_model=StopView, responses=REFUSALS)
async def lift_stop(request: Request, body: StopSet, user: CurrentUser) -> StopView:
    """Lift the stop that holds for a person, a unit or the hub."""
    view = await stops.lift_stop(request.app.state.engine, user, body)
    log.info("autonomy stop lifted", extra={"stop": view.id, "target": view.target})
    return view


@router.get("/preview", response_model=StopPreview, responses=REFUSALS)
async def preview_stop(
    request: Request,
    user: CurrentUser,
    scope: Literal["login", "unit", "all"],
    login: str | None = Query(None, max_length=100),
    unit: str | None = Query(None, max_length=63),
) -> StopPreview:
    """How many runs and people a stop of that scope would cover now, and whether one holds already."""
    body = stops.stop_set(scope, login, unit)
    return await stops.read_preview(request.app.state.engine, user, body)
