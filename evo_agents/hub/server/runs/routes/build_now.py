"""Run plan on a Curator's plan: queues the Builder of its change now instead of after the night shift's other runs."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans.models import PlanId
from evo_agents.hub.server.runs.models import Run
from evo_agents.hub.server.runs.service import build_now as service
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["curator"], responses={401: {"model": ErrorBody}})


@router.post(
    "/{project}/curator/plans/{plan_id}/build",
    status_code=201,
    response_model=Run,
    responses={code: {"model": ErrorBody} for code in (403, 404, 409)},
)
async def build(request: Request, project: ProjectName, plan_id: PlanId, user: CurrentUser) -> Run:
    """Queue the Builder of the Curator's plan ``plan_id`` now, beside the night shift's other runs."""
    curator_app = request.app.state.curator_app is not None
    return await service.build(request.app.state.engine, user, project, plan_id, curator_app=curator_app)
