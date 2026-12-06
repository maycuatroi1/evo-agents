"""Where the flow after an archive's upload stands, and the notice once it ends."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Request
from fastapi import Path as PathParam

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.pipeline import KgPipeline
from evo_agents.hub.server.kg.service import pipeline as service
from evo_agents.hub.server.kg.service.pipeline import tell  # noqa: F401 (curator.collect and the tests call it here)
from evo_agents.hub.server.security import CurrentUser

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})

UploadId = Annotated[int, PathParam(ge=1, description="the upload, as `hub kg uploads` lists it")]


@router.get(
    "/{project}/uploads/{upload_id}/pipeline",
    response_model=KgPipeline,
    responses={code: {"model": ErrorBody} for code in (403, 404)},
)
async def pipeline(request: Request, project: ProjectName, upload_id: UploadId, user: CurrentUser) -> KgPipeline:
    """Where the flow after upload ``upload_id`` stands."""
    return await service.pipeline(request.app.state.engine, user, project, upload_id)
