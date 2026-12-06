"""A member's last choice in a project's Run plan dialog."""

from __future__ import annotations

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plan_run_choice import service
from evo_agents.hub.server.plan_run_choice.models import REFUSALS, PlanRunChoice, PlanRunChoiceIn
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["runs"], responses={401: {"model": ErrorBody}})


@router.get("/{project}/plan-run-choice", response_model=PlanRunChoice, responses=REFUSALS)
async def read_plan_run_choice(request: Request, project: ProjectName, user: CurrentUser) -> PlanRunChoice:
    """The caller's last choice in the Run plan dialog of the project, checked against the project now; the defaults
    when they saved none."""
    return await service.read(request.app.state.engine, user, project)


@router.put("/{project}/plan-run-choice", response_model=PlanRunChoice, responses=REFUSALS)
async def put_plan_run_choice(
    request: Request, project: ProjectName, body: PlanRunChoiceIn, user: CurrentUser
) -> PlanRunChoice:
    """Keep the caller's choice in the Run plan dialog of the project, in place of the one before; the answer is the
    choice as GET reads it."""
    return await service.keep(request.app.state.engine, user, project, body)
