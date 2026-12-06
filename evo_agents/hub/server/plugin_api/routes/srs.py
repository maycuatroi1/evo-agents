"""The use cases of an SRS document an isolated plugin lists with its token, granted ``srs:read``."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Request

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody, error_response
from evo_agents.hub.server.plugin_api.models.srs import ApprovedUseCases
from evo_agents.hub.server.plugin_api.service import srs
from evo_agents.hub.server.srs.models.doc import SrsError
from evo_agents.hub.tables.areas.srs import SLUG

Slug = Annotated[str, Path(pattern=SLUG, description="the document's slug")]
REFUSALS: dict[int | str, dict[str, Any]] = {code: {"model": ErrorBody} for code in (401, 403, 404)}

router = APIRouter(prefix="/v1/plugin-api", tags=["plugin api"], responses={401: {"model": ErrorBody}})


@router.get("/projects/{project}/srs/{slug}/use-cases", response_model=ApprovedUseCases, responses=REFUSALS)
async def approved_use_cases(request: Request, project: ProjectName, slug: Slug):
    """The use cases of the version of document ``slug`` approved last: code and key of each."""
    try:
        return await srs.approved_use_cases(request.app.state.engine, request, project, slug)
    except SrsError as exc:
        return error_response(request, exc.status, exc.message)


__all__ = ["router"]
