"""Running a plan in an agent system: the plan handed to the system's entry agent."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plan_systems import service
from evo_agents.hub.server.plans.models import PlanId
from evo_agents.hub.server.runs.models import REFUSALS, SystemDispatch, SystemDispatched
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/projects", tags=["runs"], responses={401: {"model": ErrorBody}})


@router.post(
    "/{project}/plans/{plan_id}/system-dispatch",
    status_code=201,
    response_model=SystemDispatched,
    responses={**REFUSALS, 422: {"model": ErrorBody}},
)
async def system_dispatch(
    request: Request, project: ProjectName, plan_id: PlanId, body: SystemDispatch, user: CurrentUser
) -> SystemDispatched:
    """Hand the plan to the system's entry agent: the caller's message in their direct chat with it names the plan and
    how to run it, and the trace it opens runs the plan."""
    public_url = request.app.state.config.public_url
    found = await service.dispatch(request.app.state.engine, user, project, plan_id, body.system, public_url)
    log.info(
        "plan handed to a system",
        extra={"project": project, "plan_id": plan_id, "system": body.system, "trace_id": found.trace_id},
    )
    return found
