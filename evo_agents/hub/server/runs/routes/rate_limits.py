"""What a worker says when a run's agent hits its account's usage limit, and what the hub answers:
POST /v1/worker/runs/{run_id}/rate-limit (docs/credentials.md, section Accounts)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.runs.models.rate_limits import RateLimitAnswer, RateLimitReport
from evo_agents.hub.server.runs.service import rate_limits as service
from evo_agents.hub.server.security import CurrentUser

worker_router = APIRouter(prefix="/v1/worker", tags=["worker protocol"], responses={401: {"model": ErrorBody}})
REFUSALS = {403: {"model": ErrorBody}, 404: {"model": ErrorBody}}


@worker_router.post("/runs/{run_id}/rate-limit", response_model=RateLimitAnswer, responses=REFUSALS)
async def report_rate_limit(
    request: Request, run_id: RunId, report: RateLimitReport, user: CurrentUser
) -> RateLimitAnswer:
    """Keep the usage the CLI gave for the account of one of the run's leases; on a usage limit or a failed
    authentication, cool the account down and move the run to the next one when its owner's policy lets it, as the
    module says."""
    return await service.report_rate_limit(request.app.state.engine, user, run_id, report)
