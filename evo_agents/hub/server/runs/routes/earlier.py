"""What earlier review nights of a project found and what became of it, so a Reviewer does not record a closed
finding again without new evidence."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request

from evo_agents.hub.curator import review
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models.earlier import (  # noqa: F401 (proposals.service.record and the tests)
    CLOSED,
    MAX_LIMIT,
    REPEATED,
    STATUSES,
    EarlierView,
)
from evo_agents.hub.server.runs.service import earlier as service
from evo_agents.hub.server.runs.service.earlier import (  # noqa: F401 (collect, history.mcp, proposals, the tests)
    closed_like,
    earlier_view,
    finding_status,
    findings_of,
    for_prompt,
    proposal_status,
    rejected_lately,
    similar,
    texts_of,
    title_words,
)
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["curator"], responses={401: {"model": ErrorBody}})
READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}


@router.get("/{project}/curator/earlier", response_model=EarlierView, responses=READ_REFUSALS)
async def show_earlier(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    lens: Annotated[Literal[tuple(review.LENSES)] | None, Query()] = None,
    status: Annotated[Literal[STATUSES] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 20,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> EarlierView:
    """What earlier review nights found, newest first, with what became of it, and the proposals rejected lately."""
    return await service.show(request.app.state.engine, user, project, sink, lens=lens, status=status, limit=limit)
