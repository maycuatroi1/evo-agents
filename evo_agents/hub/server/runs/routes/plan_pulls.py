"""The worker route of the pull request of a plan run's own branch, POST /v1/worker/runs/{id}/pull
(``service.plan_pulls``)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import REFUSALS, RunId
from evo_agents.hub.server.runs.models.plan_pulls import PlanPull, PlanPullIn
from evo_agents.hub.server.runs.service import plan_pulls as service
from evo_agents.hub.server.security import CurrentUser

worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})


@worker_router.post(
    "/runs/{run_id}/pull",
    response_model=PlanPull,
    responses={**REFUSALS, 422: {"model": ErrorBody}, 503: {"model": ErrorBody}},
)
async def pull(request: Request, run_id: RunId, body: PlanPullIn, user: CurrentUser) -> PlanPull:
    """A step of a plan run this worker holds needs the run's own branch of a repo merged into its default branch: the
    hub opens the branch's pull request, or finds the one open, and the run waits for its merge (a decision of
    category wait that the merge answers). No pull request, and no wait, when the branch has nothing its base lacks."""
    app = getattr(request.app.state, "github_app", None)
    return await service.open_and_wait(request.app.state.engine, app, user, run_id, body)
