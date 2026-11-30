"""The crew of a run: GET /v1/projects/{p}/runs/{id}/crew; ``evo_agents.hub.server.agents.service.crew`` says the
rules."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request

from evo_agents.hub.server.agents.models.crew import RunCrew
from evo_agents.hub.server.agents.service import crew as service
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["agents"], responses={401: {"model": ErrorBody}})


@router.get(
    "/{project}/runs/{run_id}/crew",
    response_model=RunCrew,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def show_crew(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> RunCrew:
    """Who asked this run, the runs it asked with their outcome, its trace and the Orchestrator's open threads about
    it. Read lazily by the run page, apart from the run itself."""
    return await service.crew(request.app.state.engine, user, project, run_id, sink)
