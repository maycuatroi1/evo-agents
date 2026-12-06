"""How often confirmed answers are loaded into prompts: the daily signal and the weekly figures."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from evo_agents.hub.server.base.models import PROJECT_NAME
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.answer_reuse import DEFAULT_WEEKS, MAX_WEEKS, ContextAnswerWeeks
from evo_agents.hub.server.kg.service import answer_reuse as service
from evo_agents.hub.server.kg.service.answer_reuse import push as push
from evo_agents.hub.server.security import principal

router = APIRouter(prefix="/v1/projects", tags=["context"], responses={401: {"model": ErrorBody}})


@router.get(
    "/{project}/context-answers",
    response_model=ContextAnswerWeeks,
    responses={403: {"model": ErrorBody}, 404: {"model": ErrorBody}},
)
async def read_weeks(
    request: Request,
    project: Annotated[str, PROJECT_NAME],
    weeks: Annotated[
        int, Query(ge=1, le=MAX_WEEKS, description="how many weeks, the current one included")
    ] = DEFAULT_WEEKS,
) -> ContextAnswerWeeks:
    """By week (UTC): the runs of the project, those that loaded at least one confirmed answer, and the answers loaded."""
    return await service.read_weeks(request.app.state.engine, principal(request), project, weeks)
