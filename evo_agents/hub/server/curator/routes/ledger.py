"""The Curator's ledger on the hub: its one writer, the lines a proposal's moves add, and its read route."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Header, Path, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.curator.models.ledger import Ledger
from evo_agents.hub.server.curator.service import ledger as service
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models import MAX_ID
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/projects", tags=["curator"], responses={401: {"model": ErrorBody}})
READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}
ItemId = Annotated[int, Path(ge=1, le=MAX_ID)]


@router.get("/{project}/curator/proposals/{proposal_id}/ledger", response_model=Ledger, responses=READ_REFUSALS)
async def show_ledger(
    request: Request,
    project: ProjectName,
    proposal_id: ItemId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> Ledger:
    """The ledger of a proposal: what happened to it, line by line, oldest first."""
    return await service.show_ledger(request.app.state.engine, user, project, proposal_id, sink)
