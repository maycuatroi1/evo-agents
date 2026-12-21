"""The agent of a run with a browser asks a person to sign in."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.browser.models.asks import BrowserLoginAsked, BrowserLoginBody
from evo_agents.hub.server.browser.models.leases import REFUSALS, BrowserLoginUnsaved
from evo_agents.hub.server.browser.service import asks as service
from evo_agents.hub.server.browser.service import leases
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.security import CurrentUser

worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})


@worker_router.post(
    "/runs/{run_id}/browser-login",
    status_code=201,
    response_model=BrowserLoginAsked,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def ask_login(request: Request, run_id: RunId, body: BrowserLoginBody, user: CurrentUser) -> BrowserLoginAsked:
    """Ask the dispatcher of a run with a browser to sign in on one of its identities, or, for a run that cannot wait,
    set the identity needs_login and fail the run."""
    service.check_url(body)
    return await service.ask_login(request.app.state.engine, user, run_id, body)


@worker_router.post(
    "/runs/{run_id}/browser-login/unsaved", status_code=204, responses={**REFUSALS, 422: {"model": ErrorBody}}
)
async def login_unsaved(request: Request, run_id: RunId, body: BrowserLoginUnsaved, user: CurrentUser) -> None:
    """Tell the hub a login session refused its Save (no signed-in cookie of its decision's host): the Save request is
    cleared so the person can press it again, and the reason goes to the run's events."""
    await leases.unsaved(request.app.state.engine, user, run_id, body)
