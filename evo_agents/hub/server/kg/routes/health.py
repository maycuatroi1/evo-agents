"""The model-free health measure of each project's graph, its signals and the night's figures."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.health import (  # noqa: F401 (the tests and the migration's note read them here)
    ERROR_CHARS,
    GRAPHS_TRIED,
    HISTORY,
    NIGHT_SHIFT,
    NO_APP,
    NO_REPO,
    OFF_GITHUB,
    KgHealthView,
)
from evo_agents.hub.server.kg.service import health as service
from evo_agents.hub.server.kg.service.health import (  # noqa: F401 (collect, kg_init, the services and the tests read them here)
    audience_digest,
    figures,
    measure,
    measure_review,
    owner_access,
    push_eval_signals,
    snapshot_of,
)
from evo_agents.hub.server.kg.service.health import evaluate as _evaluate  # noqa: F401 (the tests call it here)
from evo_agents.hub.server.kg.service.health import owner_reads as _owner_reads  # noqa: F401 (kg_init, kg_questions)
from evo_agents.hub.server.kg.service.health import review as _review  # noqa: F401 (the tests call it here)
from evo_agents.hub.server.plans import models as plan_models
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/projects", tags=["curator"], responses={401: {"model": ErrorBody}})
READ_REFUSALS = {code: {"model": ErrorBody} for code in (403, 404)}


@router.get("/{project}/curator/kg-health", response_model=KgHealthView, responses=READ_REFUSALS)
async def show_kg_health(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=HISTORY[0], le=HISTORY[1], description="measures and builds to list")] = HISTORY[2],
    sink: Annotated[str | None, Header(alias=plan_models.SINK_HEADER)] = None,
) -> KgHealthView:
    """The health of the project's knowledge graph over time: its latest measures and its successful builds with what
    each covers, for a reader whose grant reaches the project's default label through the sink (the hub sink by
    default), as the night's figures are."""
    return await service.history(request.app.state.engine, user, project, limit, sink)
