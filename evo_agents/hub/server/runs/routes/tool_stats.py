"""What the tool calls of a run came to, per tool: calls, failures and time. Written when the run ends, so they
outlive the run's events."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Request

from evo_agents.hub.plans.core import PLAN_ID
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.runs.models import RunId
from evo_agents.hub.server.runs.models.tool_stats import MAX_STATS_DAYS, STATS_DAYS, ProjectToolStats, RunToolStats
from evo_agents.hub.server.runs.service import tool_stats as service
from evo_agents.hub.server.runs.service.tool_stats import (  # noqa: F401 (run_state, run_events, run_reaper, tests)
    record,
    summarize,
    tool_name,
)
from evo_agents.hub.server.security import CurrentUser

READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}

router = APIRouter(prefix="/v1/projects", tags=["runs"], responses={401: {"model": ErrorBody}})


@router.get("/{project}/runs/{run_id}/tool-stats", response_model=RunToolStats, responses=READ_REFUSALS)
async def run_tool_stats(
    request: Request,
    project: ProjectName,
    run_id: RunId,
    user: CurrentUser,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> RunToolStats:
    """What the tool calls of run ``run_id`` came to, per tool."""
    return await service.run_tool_stats(request.app.state.engine, user, project, run_id, sink)


@router.get("/{project}/tool-stats", response_model=ProjectToolStats, responses=READ_REFUSALS)
async def project_tool_stats(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    days: Annotated[
        int, Query(ge=1, le=MAX_STATS_DAYS, description="the last days in UTC to count, today included")
    ] = STATS_DAYS,
    plan_id: Annotated[str | None, Query(pattern=PLAN_ID, description="the runs of this plan")] = None,
    runtime: Annotated[
        str | None, Query(pattern=runs.RUNTIME_NAME, description="the runs of this runtime, of the core or a plugin's")
    ] = None,
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> ProjectToolStats:
    """The tool figures of the runs the caller may read that ended in the last ``days`` days, per tool and runtime: runs
    of a plan and runs of none (chats, asks, schedules) alike."""
    return await service.project_tool_stats(request.app.state.engine, user, project, days, plan_id, runtime, sink)
