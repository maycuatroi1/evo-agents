"""An accepted proposal of the Curator made into its plan and change."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.changes.models.views import Change
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.proposal_plans import service
from evo_agents.hub.server.proposals.models import ItemId
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["curator"], responses={401: {"model": ErrorBody}})
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (403, 404, 409)}


@router.post(
    "/{project}/curator/proposals/{proposal_id}/plan", status_code=201, response_model=Change, responses=REFUSALS
)
async def plan_proposal(request: Request, project: ProjectName, proposal_id: ItemId, user: CurrentUser) -> Change:
    """Make an accepted proposal of tier 0 to 2 that has no change yet, or a stuck one, the Curator's plan, as
    accepting it does now; the project's admins alone may. The change: planned, or left open with why its draft
    cannot become a plan."""
    return await service.plan_proposal(request.app.state.engine, user, project, proposal_id)
