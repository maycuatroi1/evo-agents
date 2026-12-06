"""The agent of a plan or chat run waits for a time or an event of the hub instead of asking its owner:
POST /v1/worker/runs/{run}/waits, and the hub's own answer when the wait wakes."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.decisions.models import Decision
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import REFUSALS, RunId
from evo_agents.hub.server.runs.models.run_waits import (  # noqa: F401 (agents.service.asks, merge.service.check)
    MAX_WAIT,
    OPTIONS,
    WaitIn,
)
from evo_agents.hub.server.runs.service import run_waits as service
from evo_agents.hub.server.runs.service.run_waits import (  # noqa: F401 (run_reaper, wait_cycles, ops, orchestrator, agents, merge)
    resume_answered,
    wake,
    wake_waits,
)
from evo_agents.hub.server.security import CurrentUser

worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})


@worker_router.post(
    "/runs/{run_id}/waits",
    status_code=201,
    response_model=Decision,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def wait(request: Request, run_id: RunId, body: WaitIn, user: CurrentUser) -> Decision:
    """Wait, in a plan or chat run this worker holds, for a time or an event of the hub: a decision of category wait the hub
    answers when either comes."""
    return await service.wait(request.app.state.engine, request.app.state.github_app, user, run_id, body)
