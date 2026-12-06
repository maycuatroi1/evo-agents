"""Archives a writer uploads as sources of a project's graph, as S3 multipart uploads."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi import Path as PathParam

from evo_agents.hub.server.base.models import ProjectName
from evo_agents.hub.server.blob_store.service.store import blob_store
from evo_agents.hub.server.errors import ErrorBody
from evo_agents.hub.server.kg.models.uploads import (
    MAX_LISTED,
    KgPartsAsk,
    KgPartUrls,
    KgUpload,
    KgUploadAsk,
    KgUploadList,
    KgUploadStarted,
)
from evo_agents.hub.server.kg.service import uploads as service
from evo_agents.hub.server.kg.service.uploads import default_source as default_source
from evo_agents.hub.server.kg.service.uploads import part_size as part_size
from evo_agents.hub.server.kg.service.uploads import part_sizes as part_sizes
from evo_agents.hub.server.security import CurrentUser

log = logging.getLogger(__name__)

REFUSALS = {code: {"model": ErrorBody} for code in (403, 404, 409, 413, 422, 503)}

router = APIRouter(prefix="/v1/kg", tags=["kg"], responses={401: {"model": ErrorBody}})

UploadId = Annotated[int, PathParam(ge=1, description="the upload, as `hub kg uploads` lists it")]


@router.post("/{project}/uploads", response_model=KgUploadStarted, responses=REFUSALS)
async def start_upload(request: Request, project: ProjectName, ask: KgUploadAsk, user: CurrentUser) -> KgUploadStarted:
    """Start an archive's upload, or resume the one in flight for the same archive: every check before any byte."""
    store = blob_store(request)
    state = request.app.state
    started = await service.start(state.engine, store, user, project, ask, state.config.kg_upload_max_bytes)
    log.info("kg upload started", extra={"project": project, "login": user.login, "bytes": ask.size})
    return started


@router.post("/{project}/uploads/{upload_id}/parts", response_model=KgPartUrls, responses=REFUSALS)
async def part_urls(
    request: Request, project: ProjectName, upload_id: UploadId, ask: KgPartsAsk, user: CurrentUser
) -> KgPartUrls:
    """A presigned PUT for each part asked for, of exactly its size."""
    store = blob_store(request)
    return await service.part_urls(request.app.state.engine, store, user, project, upload_id, ask.numbers)


@router.post("/{project}/uploads/{upload_id}/complete", response_model=KgUpload, responses=REFUSALS)
async def complete_upload(request: Request, project: ProjectName, upload_id: UploadId, user: CurrentUser) -> KgUpload:
    """Join the parts once the store holds each at its size; the upload is then ``extracting``."""
    store = blob_store(request)
    item = await service.complete(request.app.state.engine, store, user, project, upload_id)
    log.info("kg upload complete", extra={"project": project, "login": user.login, "state": item.state})
    return item


@router.get("/{project}/uploads", response_model=KgUploadList, responses=REFUSALS)
async def list_uploads(
    request: Request,
    project: ProjectName,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=MAX_LISTED)] = 50,
) -> KgUploadList:
    """The project's uploads the caller's grant sees, newest first."""
    return await service.listing(request.app.state.engine, user, project, limit)
